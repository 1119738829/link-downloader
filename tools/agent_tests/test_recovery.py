"""验收传输、转码、原子交付与用户移走文件之间的边界。"""
import asyncio
from pathlib import Path

from .fixture import streams
from .test_mcp import Harness


class Recovery(Harness):
    async def test_disk_space_before_or_after_transfer(self):
        for kind, height, path in [('disk-before', 720, '/low.mp4'), ('disk-after', 1080, '/high.mp4')]:
            with self.subTest(kind=kind):
                marker = self.root/'test-fault'
                marker.write_text(kind, encoding='ascii')
                async with self.client() as client:
                    doc = await self.inspect(client)
                    first = await self.call(client, 'start_download', **self.choice(doc, height=height))
                    job = await self.wait_job(client, first)
                    self.assertEqual(job['status'], 'failed')
                    self.assertEqual(job['code'], 'space')
                    self.assertTrue(job['can_retry'])
                    self.assertEqual(self.site.requests[path, False], int(kind == 'disk-after'))
                    self.assertFalse(list((self.root/'files').glob('.work-*')))
                    marker.unlink()
                    retry = await self.call(client, 'retry_download', job_id=job['job_id'], attempt=1, confirmed=True)
                    saved, = await self.finished(client, retry)
                    self.assertEqual(streams(saved)['streams'][0]['height'], height)

    async def test_damaged_publication_does_not_block_other_jobs(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            first = await self.call(client, 'start_download', **self.choice(doc, height=720))
            saved, = await self.finished(client, first)
            backup = saved.read_bytes()
            async with asyncio.timeout(6):
                while self.execute('SELECT id FROM runner'):
                    await asyncio.sleep(.2)
            self.execute("UPDATE jobs SET status='publishing', pending=?,result=NULL,plan=? WHERE id=?",
                         (b'invalid-test-data', b'invalid-plan', first['job_id']))
            outcome = await self.call(client, 'get_status', job_id=first['job_id'])
            self.assertEqual(outcome['status'], 'interrupted', outcome)
            self.assertEqual(outcome['code'], 'missing_output')
            self.assertFalse(outcome['can_retry'])
            no = await self.call(client, 'retry_download', job_id=first['job_id'], attempt=1, confirmed=True)
            self.assertEqual(no.get('code'), 'retry')
            next_job = await self.call(client, 'start_download', **self.choice(doc, 'mp3'))
            await self.finished(client, next_job)
            recent = await self.call(client, 'recent_downloads')
            self.assertEqual([j['status'] for j in recent['jobs']], ['completed', 'interrupted'])
            self.assertEqual(saved.read_bytes(), backup)

    async def test_damaged_completed_receipt_does_not_cause_a_new_download(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            args = self.choice(doc, height=1080)
            first = await self.call(client, 'start_download', **args)
            saved, = await self.finished(client, first)
            self.execute('UPDATE jobs SET result=? WHERE id=?', (b'invalid-receipt', first['job_id']))
            repeated = await self.call(client, 'start_download', **args)
            self.assertTrue(repeated.get('duplicate'), repeated)
            self.assertEqual(repeated['job_id'], first['job_id'])
            self.assertEqual(repeated['status'], 'completed')
            self.assertEqual(repeated['files'], [])
            self.assertIn('notice', repeated)
            self.assertTrue(saved.is_file())
            self.assertEqual(self.site.requests['/high.mp4', False], 1)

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
