"""直接启动无界面控制入口，不调用桌面客户端，验证同一用户下的接入和生命周期。"""
import asyncio
import json
import subprocess
import sys

from .fixture import NO_WINDOW
from .test_mcp import Harness


class Launcher(Harness):
    async def control(self, action):
        result = await asyncio.to_thread(subprocess.run, [sys.executable, *self.args, action],
                                         cwd=self.root, input=b'', capture_output=True, timeout=25,
                                         creationflags=NO_WINDOW)
        reply = json.loads(result.stdout or b'{}')
        self.assertEqual(result.returncode, 0, (action, result.returncode, reply.get('code')))
        return reply

    async def stop_if_needed(self):
        if self.database.exists():
            self.execute("UPDATE runner SET stop=1 WHERE independent=1")
            async with asyncio.timeout(8):
                while self.execute('SELECT id FROM runner WHERE independent=1'):
                    await asyncio.sleep(.2)

    async def test_simulated_idle_exit_then_on_demand_download(self):
        # 仅测试执行器的单调时钟前进 12 小时，MCP 会话和系统时间不变。
        self.addAsyncCleanup(self.stop_if_needed)
        (self.root/'test-fault').write_text('advance-idle', encoding='ascii')
        async with self.client() as client:
            self.assertEqual((await self.control('start'))['status'], 'independent')
            async with asyncio.timeout(8):
                while self.execute('SELECT stop FROM runner') != [(0,)]:
                    await asyncio.sleep(.15)
            self.assertTrue((await self.call(client, 'recent_downloads'))['independent'])
            (self.root/'advance-idle').touch()
            async with asyncio.timeout(8):
                while (await self.call(client, 'recent_downloads'))['independent']:
                    await asyncio.sleep(.2)
            doc = await self.inspect(client, '/silent.mp4')
            self.assertFalse(doc['independent'])
            job = await self.call(client, 'start_download', **self.choice(doc))
            await self.finished(client, job)
            self.assertTrue((self.root/'程序/下载对话/.mcp.json').is_file())

    async def test_prepare_then_independent_and_stop(self):
        self.addAsyncCleanup(self.stop_if_needed)
        folder = self.root / '程序' / '下载对话'
        self.assertEqual((await self.control('prepare'))['status'], 'prepared')
        self.assertTrue((folder/'.mcp.json').is_file())
        async with self.client() as client:
            self.assertFalse((await self.call(client, 'recent_downloads'))['independent'])
            for _ in range(2):
                self.assertEqual((await self.control('start'))['status'], 'independent')
            self.assertTrue((await self.call(client, 'recent_downloads'))['independent'])
            job = await self.call(client, 'start_download', **self.choice(await self.inspect(client, '/delay')))
            job = await self.wait_some_bytes(client, job)
            self.assertEqual(job['execution'], 'independent')
            self.assertEqual((await self.control('stop'))['status'], 'stopping')
        async with self.client() as client:
            await self.finished(client, job)
            async with asyncio.timeout(5):
                while (await self.call(client, 'recent_downloads'))['independent']:
                    await asyncio.sleep(.2)
        self.assertTrue((folder / 'AGENTS.md').is_file())
        self.assertEqual((await self.control('disconnect'))['status'], 'disconnected')
        self.assertFalse((folder / '.mcp.json').exists())
        self.assertEqual(len(list((self.root/'files').glob('**/*.mp4'))), 1)
        self.assertEqual(self.site.requests['/slow.mp4', False], 1)
