"""验收传输、转码、原子交付与用户移走文件之间的边界。"""
from pathlib import Path

from .fixture import streams
from .test_mcp import Harness


class Recovery(Harness):
    async def render_issue(self, fault, status):
        (self.root/'test-fault').write_text(fault, encoding='ascii')
        async with self.client() as client:
            offer = await self.inspect(client)
            job = await self.call(client, 'start_download', **self.choice(offer, height=720))
            outcome = await self.wait_job(client, job)
            self.assertEqual(outcome['status'], status)
            self.assertFalse(list((self.root/'files').glob('**/*')))
            self.assertFalse(self.execute('SELECT id FROM staging'))

    async def test_render_failure(self):
        await self.render_issue('render-fail', 'failed')

    async def test_crash_while_rendering(self):
        await self.render_issue('render-crash', 'interrupted')

    async def test_crash_after_delivery_before_database_write(self):
        (self.root/'test-fault').write_text('published', encoding='ascii')
        async with self.client() as client:
            offer = await self.inspect(client)
            arg = self.choice(offer, height=720, cover=True)
            job = await self.call(client, 'start_download', **arg)
            video, cover = await self.finished(client, job)
            self.assertEqual(streams(video)['streams'][0]['height'], 720)
            self.assertEqual(cover.read_bytes(), self.site.media['/1.png'])
            again = await self.call(client, 'start_download', **arg)
            self.assertEqual(again['job_id'], job['job_id'])
            self.assertTrue(again['duplicate'])
            self.assertEqual(self.site.requests['/low.mp4', False], 1)
            self.assertFalse(list((self.root/'files').glob('.work-*')))

    async def test_changed_and_missing_receipt(self):
        async with self.client() as client:
            offer = await self.inspect(client)
            args = self.choice(offer, height=720, cover=True)
            job = await self.call(client, 'start_download', **args)
            video, cover = await self.finished(client, job)
            status = await self.call(client, 'get_status', job_id=job['job_id'])
            self.assertTrue(all(item['availability'] == 'available' for item in status['files']))
            self.assertFalse(any('_stamp' in item for item in status['files']))
            recent = await self.call(client, 'recent_downloads')
            summary = recent['jobs'][0]
            self.assertEqual(summary['selection']['kind'], 'video')
            self.assertEqual(summary['selection']['height'], 720)
            self.assertTrue(summary['selection']['cover'])
            self.assertNotIn('files', summary)
            self.assertNotIn('title', summary['selection'])
            saved = video.with_name('用户移动的文件.mp4')
            video.rename(saved)
            cover.write_bytes(b'the user changed this')
            out = await self.call(client, 'start_download', **args)
            self.assertEqual([f['availability'] for f in out['files']], ['missing', 'changed'])
            self.assertTrue(out['duplicate'])
            self.assertIn('notice', out)
            self.assertEqual(cover.read_bytes(), b'the user changed this')
            self.assertTrue(Path(saved).is_file())
            self.assertEqual(self.site.requests['/low.mp4', False], 1)
