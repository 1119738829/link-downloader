"""用 FFmpeg 自制完整分片、音画分离和字节区间素材。"""
from .fixture import streams
from .test_mcp import Harness


class Manifests(Harness):
    async def test_hls_dash_and_ranges(self):
        async with self.client() as client:
            for url in ('/mix', '/master.m3u8', '/ranged.m3u8', '/video.mpd', '/separate.m3u8'):
                with self.subTest(url=url):
                    offer = await self.inspect(client, url)
                    choice = self.choice(offer, height=720)
                    job = await self.call(client, 'start_download', **choice)
                    video, = await self.finished(client, job)
                    info = streams(video)
                    self.assertEqual([s['codec_name'] for s in info['streams']], ['h264', 'aac'])
                    self.assertGreaterEqual(float(info['format']['duration']), 1.9)
                    self.assertLess(float(info['format']['duration']), 2.25)
            self.assertEqual(self.site.requests['/ranged.ts', False], 0)

    async def test_manifest_boundaries(self):
        async with self.client() as client:
            for url, code in [('/live.m3u8', 'live'), ('/encrypted.m3u8', 'protected'),
                              ('/internal.m3u8', 'blocked_url'), ('/unknown-group.m3u8', 'manifest')]:
                with self.subTest(url=url):
                    doc = await self.call(client, 'inspect_media', text=self.site.origin + url)
                    self.assertEqual(doc.get('code'), code, doc)
            self.assertEqual(self.site.requests['/unused.key', False], 0)
            self.assertFalse((self.root / 'files').exists())

    async def test_separate_audio(self):
        async with self.client() as client:
            for route in ('/video.mpd', '/separate.m3u8'):
                with self.subTest(route=route):
                    offer = await self.inspect(client, route)
                    job = await self.call(client, 'start_download', **self.choice(offer, 'audio'))
                    sound, = await self.finished(client, job)
                    self.assertEqual([s['codec_name'] for s in streams(sound)['streams']], ['aac'])

    async def test_missing_segment_is_not_success(self):
        async with self.client() as client:
            doc = await self.inspect(client, '/mix')
            segment = self.site.media.pop('/stream1.ts')
            try:
                job = await self.call(client, 'start_download', **self.choice(doc))
                status = await self.wait_job(client, job)
                self.assertEqual(status['status'], 'failed')
                self.assertFalse(any((self.root / 'files').glob('**/*.mp4')))
            finally:
                self.site.media['/stream1.ts'] = segment
