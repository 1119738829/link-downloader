"""只使用测试目录创建连接点或硬链接。检查不会沿它们读写别处。"""
import _winapi
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from link_agent.output import identity, verify_files
from link_agent.runtime import Problem, Runtime, check_local
from link_agent.store import Store
from link_agent.workspace import configure

from .test_mcp import Harness


class Filesystem(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='ld check ')))
        self.data = self.root/'db'
        self.data.mkdir()
        self.other = self.root/'other'
        self.other.mkdir()
        self.runtime = Runtime(self.data, self.root/'out', ())

    def test_config_does_not_follow_junction(self):
        project = self.root/'workspace'
        project.mkdir()
        link = project/'.codex'
        _winapi.CreateJunction(str(self.other), str(link))
        try:
            with self.assertRaises(Problem):
                configure(project, (str(self.root/'app.exe'),))
            self.assertEqual(list(self.other.iterdir()), [])
            self.assertEqual(list(project.iterdir()), [link])
        finally:
            link.rmdir()

    def test_hardlinked_database_and_sidecars(self):
        for name in ('agent.db', 'agent.db-wal', 'agent.db-shm', 'agent.db-journal', 'executor.lock'):
            with self.subTest(name=name):
                target = self.other/name
                target.touch()
                link = self.data/name
                os.link(target, link)
                try:
                    with self.assertRaises(Problem) as exc:
                        Store(self.runtime)
                    self.assertEqual(exc.exception.code, 'unsafe_path')
                    self.assertEqual(target.stat().st_size, 0)
                finally:
                    link.unlink(missing_ok=True)

    def test_refuse_remote_or_relative(self):
        for path in ('../user', 'ordinary/file', r'\\example.invalid\share\x', r'\\?\C:\temp\file'):
            with self.assertRaises(Problem):
                check_local(Path(path))

    def test_default_receipt_does_not_disclose_windows_account(self):
        profile = self.root / 'synthetic-profile'
        output = profile / 'Downloads' / '链接解析下载器 AI'
        path = output / '下载 - 测试' / '视频.mp4'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'local')
        private = {'path': str(path), '_stamp': identity(path)}
        with patch.object(Path, 'home', return_value=profile):
            report, = verify_files(Runtime(self.data, output, ()), [dict(private)])
            self.assertEqual(report['availability'], 'available')
            self.assertEqual(report['path'], r'%USERPROFILE%\Downloads\链接解析下载器 AI\下载 - 测试\视频.mp4')
            self.assertNotIn('synthetic-profile', str(report))
            other, = verify_files(self.runtime, [dict(private)])
            self.assertEqual(other['availability'], 'unverified')
            self.assertNotIn('path', other)


class Integrity(Harness):
    async def test_reconnect_does_not_follow_redirected_output(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            job = await self.call(client, 'start_download', **self.choice(doc, height=1080))
            await self.finished(client, job)
        link, other = self.root/'files', self.root/'archived'
        link.rename(other)
        _winapi.CreateJunction(str(other), str(link))
        try:
            async with self.client() as client:
                result = await self.call(client, 'get_status', job_id=job['job_id'])
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(result['files'][0]['availability'], 'unverified')
                self.assertIn('notice', result)
                retry = await self.call(client, 'start_download', **self.choice(doc, height=1080))
                self.assertTrue(retry['duplicate'])
                second = await self.call(client, 'start_download', **self.choice(doc, kind='mp3'))
                self.assertEqual(second['code'], 'unsafe_path')
                self.assertEqual(len(list(other.iterdir())), 1)
        finally:
            link.rmdir()

    async def test_junction_cannot_redirect_download(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            link = self.root/'files'
            elsewhere = self.root/'foreign'
            elsewhere.mkdir()
            _winapi.CreateJunction(str(elsewhere), str(link))
            try:
                job = await self.call(client, 'start_download', **self.choice(doc))
                self.assertEqual(job.get('code'), 'unsafe_path', job)
                self.assertFalse(self.execute('SELECT id FROM jobs'))
                self.assertFalse(list(elsewhere.iterdir()))
                self.assertEqual(self.site.requests['/high.mp4', False], 0)
            finally:
                link.rmdir()

    async def test_cover_receipt_and_execution_notice(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            self.assertFalse(doc['independent'])
            self.assertIn('notice', doc)
            await self.independent(client)
            doc = await self.inspect(client)
            self.assertTrue(doc['independent'])
            self.assertNotIn('notice', doc)
            opts = self.choice(doc, height=1080, cover=True)
            job = await self.wait_job(client, await self.call(client, 'start_download', **opts))
            self.assertEqual(job['status'], 'completed')
            total = len(self.site.media['/high.mp4']) + len(self.site.media['/1.png'])
            self.assertEqual(job['bytes_received'], total)
            self.assertEqual(job['total_bytes'], total)

    async def test_encrypted_catalog_does_not_contain_routing_data(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            catalog, = self.execute('SELECT data FROM offers')
            blob, = catalog
            self.assertNotIn(b'sample-secret', blob)
            self.assertNotIn(self.site.origin.encode(), blob)
            self.assertNotIn(doc['items'][0]['item_id'].encode(), blob)
            self.assertNotIn(b'sample-secret', self.database.read_bytes())
