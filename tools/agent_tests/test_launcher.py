"""直接启动无界面控制入口，不调用桌面客户端，验证同一用户下的接入和生命周期。"""
import asyncio
import json
import subprocess
import sys
from unittest.mock import patch

from link_agent import launcher
from link_agent.runtime import Problem, Runtime
from link_agent.store import Store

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

    async def test_start_during_transient_execution_lock(self):
        # 让真实子进程第一次恰好遇到另一个查询占用文件锁。查询结束后应能自己完成启动。
        self.database.parent.mkdir()
        store = Store(Runtime(self.database.parent, self.root/'files', (sys.executable, *self.args)))
        launch = launcher.launch
        workers = []

        def collide_once(current, *, independent):
            if not workers:
                with current.execution_lock() as acquired:
                    self.assertTrue(acquired)
                    workers.append(launch(current, independent=independent))
                    self.assertEqual(workers[0].wait(timeout=8), launcher.EXECUTOR_BUSY)
                    self.assertFalse(self.execute('SELECT id FROM runner'))
            else:
                workers.append(launch(current, independent=independent))
            return workers[-1]

        try:
            with patch.object(launcher, 'launch', collide_once):
                self.assertEqual(await asyncio.to_thread(launcher.begin, store), 'independent')
                self.assertEqual(await asyncio.to_thread(launcher.begin, store), 'independent')
            self.assertEqual(len(workers), 2)
            self.assertEqual(self.execute('SELECT independent FROM runner'), [(1,)])
            self.assertFalse(self.execute('SELECT id FROM jobs'))
        finally:
            await self.stop_if_needed()
            for child in workers:
                await asyncio.to_thread(child.wait, 8)

    def test_start_wait_only_reads_while_child_is_running(self):
        self.database.parent.mkdir()
        store = Store(Runtime(self.database.parent, self.root/'files', ()))
        with patch.object(launcher, 'time') as clock, patch.object(launcher, 'launch') as spawn, \
                patch.object(store, 'reconcile', wraps=store.reconcile) as recover:
            clock.monotonic.side_effect = [0, 0, 1, 2, 16]
            spawn.return_value.poll.return_value = None
            with self.assertRaises(Problem) as exc:
                launcher.begin(store)
            self.assertEqual(exc.exception.code, 'startup')
            self.assertEqual(recover.call_count, 1)
            spawn.assert_called_once_with(store, independent=True)

    def test_start_does_not_retry_unrelated_exit_or_spawn_while_locked(self):
        self.database.parent.mkdir()
        store = Store(Runtime(self.database.parent, self.root/'files', ()))
        with patch.object(launcher, 'time') as clock, patch.object(launcher, 'launch') as spawn:
            clock.monotonic.side_effect = [0, 0, 1, 2, 16]
            with store.execution_lock() as acquired:
                self.assertTrue(acquired)
                with self.assertRaises(Problem) as exc:
                    launcher.begin(store)
            self.assertEqual(exc.exception.code, 'startup')
            spawn.assert_not_called()
            clock.monotonic.side_effect = [0, 0, 1, 2, 16]
            spawn.return_value.poll.return_value = spawn.return_value.returncode = 2
            with self.assertRaises(Problem) as exc:
                launcher.begin(store)
            self.assertEqual(exc.exception.code, 'startup')
            spawn.assert_called_once_with(store, independent=True)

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
            self.assertTrue((self.root/'程序'/launcher.PROJECT/'.mcp.json').is_file())

    async def test_prepare_then_independent_and_stop(self):
        self.addAsyncCleanup(self.stop_if_needed)
        folder = self.root / '程序' / launcher.PROJECT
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
