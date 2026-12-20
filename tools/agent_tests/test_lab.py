"""独立人工验收目录可通过真正 MCP 客户端试用，无外部请求。"""
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import Client, StdioServerParameters
from mcp_types import ElicitResult

from . import lab
from link_agent.runtime import Problem
from .clients import TOOLS, isolated_env
from .fixture import NO_WINDOW, streams


class Lab(unittest.IsolatedAsyncioTestCase):
    def test_refresh_does_not_change_commands_or_foreign_content(self):
        with tempfile.TemporaryDirectory(prefix='ld 离线刷新 ') as tmp:
            root = Path(tmp)
            project = root/lab.PROJECT
            with self.assertRaises(Problem):
                lab.refresh(root)
            lab.workspace.configure(project, lab.command(root), rules='旧版说明')
            paths = [project/n for n in ('.mcp.json', '.codex/config.toml')]
            before = [(p.stat().st_mtime_ns, p.read_bytes()) for p in paths]
            mine = project/'手工记录.txt'
            mine.write_bytes(b'keep')
            lab.refresh(root)
            self.assertEqual(before, [(p.stat().st_mtime_ns, p.read_bytes()) for p in paths])
            self.assertEqual(mine.read_bytes(), b'keep')
            for name in ('AGENTS.md', 'CLAUDE.md'):
                text = (project/name).read_text('utf-8')
                self.assertIn('choose_download', text)
                self.assertIn('sample.invalid', text)
            with patch.object(lab, 'command', return_value=('other.exe',)):
                with self.assertRaises(Problem):
                    lab.refresh(root)
            (project/'CLAUDE.md').write_bytes(b'mine')
            with self.assertRaises(Problem):
                lab.refresh(root)
            self.assertEqual((project/'CLAUDE.md').read_bytes(), b'mine')

    async def test_no_console_local_workspace(self):
        with tempfile.TemporaryDirectory(prefix='ld 仅测试 ') as tmp:
            base = Path(tmp)
            root = base/'验收'
            project = root / lab.PROJECT
            env = isolated_env(base)

            async def control(mode):
                args = [sys.executable, '-I', '-B', '-X', 'utf8', lab.__file__, root, mode]
                p = await asyncio.to_thread(subprocess.run, args, cwd=base, env=env, capture_output=True,
                                            input=b'', creationflags=NO_WINDOW, timeout=45)
                self.assertEqual(p.returncode, 0, (mode, p.stderr[-500:]))

            await control('prepare')
            self.assertTrue((root/'验收步骤.txt').exists())
            self.assertFalse(any(p.suffix == '.py' for p in project.rglob('*')))
            server = json.loads((project/'.mcp.json').read_bytes())['mcpServers']['link_downloader']
            self.assertEqual(Path(server['command']).name, 'pythonw.exe')
            params = StdioServerParameters(command=server['command'], args=server['args'], env=env, cwd=project)
            answers = ['cancel', '1080', 'gallery']

            async def choose(ctx, params):
                schema = params.requested_schema['properties']['choice']
                action = answers.pop(0)
                if action == 'cancel':
                    return ElicitResult(action='cancel')
                if action == 'gallery':
                    self.assertEqual(schema['type'], 'array')
                    return ElicitResult(action='accept', content={'choice': ['第 1 张', '第 3 张']})
                label = next(v for v in schema['enum'] if '1080p' in v and '另存封面' in v)
                return ElicitResult(action='accept', content={'choice': label})

            async with Client(params, elicitation_callback=choose, read_timeout_seconds=45) as client:
                async def call(name, **kw):
                    result = await client.call_tool(name, kw)
                    self.assertNotIn('sample-secret', result.model_dump_json())
                    return result.structured_content

                self.assertEqual({t.name for t in (await client.list_tools()).tools}, TOOLS)
                other = await call('inspect_media', text='https://example.org/test.mp4')
                self.assertEqual(other.get('code'), 'lab')
                two = await call('inspect_media', text=lab.ORIGIN + '/two')
                self.assertEqual(len(two['items']), 2)
                self.assertEqual([o['kind'] for o in two['items'][1]['options']], ['video'])
                for route in ('video', 'pictures'):
                    offer = await call('inspect_media', text=lab.ORIGIN + '/' + route)
                    item, = offer['items']
                    args = dict(inspection_id=offer['inspection_id'], item_id=item['item_id'])
                    if route == 'video':
                        abort = await call('choose_download', **args)
                        self.assertEqual(abort['status'], 'not_submitted')
                        self.assertFalse((root/'验收结果').exists())
                    job = await call('choose_download', **args)
                    async with asyncio.timeout(30):
                        while job['status'] in ('queued', 'running', 'processing', 'publishing'):
                            job = await call('get_status', job_id=job['job_id'], wait_seconds=2)
                    self.assertEqual(job['status'], 'completed', job)
                    files = [Path(f['path']) for f in job['files']]
                    self.assertTrue(all(root/'验收结果' in p.resolve().parents for p in files))
                    if route == 'video':
                        self.assertEqual(streams(files[0])['streams'][0]['height'], 1080)
                        self.assertEqual(files[1].name, '封面.png')
                    else:
                        self.assertEqual([p.name for p in files], ['图片_01.png', '图片_03.png'])
                self.assertFalse(answers)
            await control('disconnect')
            self.assertFalse((project/'.mcp.json').exists())
            self.assertEqual(len(list((root/'验收结果').rglob('*.mp4'))), 1)
