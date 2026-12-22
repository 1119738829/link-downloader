"""接入仅作用于明确指定的专用下载文件夹。"""
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ai_assistant import Assistant
from link_agent import workspace
from link_agent.runtime import Problem, Runtime
from link_agent.workspace import MANIFEST, configure


class Workspace(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='本地 助手 ')))
        self.project = self.root / '下载对话'
        self.command = (str(self.root / '示例 程序' / 'link_agent.exe'),)

    def test_app_prepares_refreshes_and_removes_the_folder(self):
        assistant = Assistant(Runtime(self.root / 'home', self.root / 'out', self.command, chat=self.project))
        self.assertFalse(assistant.ready())
        assistant.refresh()                         # 没用过 AI 助手的人，不替他建文件夹
        self.assertFalse(self.project.exists())
        assistant.prepare()
        self.assertTrue(assistant.ready())
        # 软件换了位置（免安装版换文件夹）：下次打开软件时，记着的程序位置跟着变
        moved = Assistant(Runtime(self.root / 'home', self.root / 'out', (r'D:\新位置\LinkDownloaderMCP.exe',), chat=self.project))
        moved.refresh()
        self.assertIn('新位置', (self.project / '.mcp.json').read_text('utf-8'))
        (self.project / 'AGENTS.md').write_bytes(b'mine')
        assistant.refresh()                         # 用户改过说明：不覆盖，也不报错打扰
        self.assertEqual((self.project / 'AGENTS.md').read_bytes(), b'mine')
        with self.assertRaises(Problem):
            assistant.prepare()
        moved.runtime.chat.joinpath('AGENTS.md').write_bytes((self.project / 'CLAUDE.md').read_bytes())
        (self.project / '我的笔记.txt').write_bytes(b'note')
        moved.remove()
        self.assertEqual([f.name for f in self.project.rglob('*')], ['我的笔记.txt'])
        (self.project / '我的笔记.txt').unlink()
        moved.prepare()
        moved.remove()
        self.assertFalse(self.project.exists())

    def test_snippets_survive_spaces_and_chinese_in_the_path(self):
        assistant = Assistant(Runtime(self.root, self.root, self.command, chat=self.project))
        for kind, start in (('claude', 'claude mcp add --scope user link_downloader -- "'),
                            ('codex', 'codex mcp add link_downloader -- "')):
            text = assistant.snippet(kind)
            self.assertTrue(text.startswith(start), text)
            self.assertTrue(text.endswith(self.command[0] + '"'), text)
        server = json.loads(assistant.snippet('json'))['mcpServers']['link_downloader']
        self.assertEqual((server['command'], server['args']), (self.command[0], []))

    def test_rollback_when_a_file_is_busy(self):
        configure(self.project, ('old.exe',), rules='old')
        orig = workspace.replace

        def fail(path, before, after):
            if path == self.project/'CLAUDE.md':
                raise OSError('busy')
            orig(path, before, after)
        with patch.object(workspace, 'replace', side_effect=fail), self.assertRaises(OSError):
            configure(self.project, self.command)
        self.assertIn('old.exe', (self.project/'.mcp.json').read_text())
        self.assertEqual((self.project/'AGENTS.md').read_text(), 'old')

    def test_both_clients_direct_paths_and_skills(self):
        command = (*self.command, '-I', '-B', str(self.root / 'agent main.py'))
        configure(self.project, command)
        codex = tomllib.loads((self.project/'.codex/config.toml').read_text('utf-8'))
        claude = json.loads((self.project/'.mcp.json').read_bytes())
        self.assertEqual(list(codex), ['mcp_servers'])
        self.assertEqual(list(claude), ['mcpServers'])
        for client in [codex['mcp_servers'], claude['mcpServers']]:
            server = client['link_downloader']
            self.assertEqual([server['command'], *server['args']], [*command])
            self.assertNotIn('env', server)
        a = self.project / '.agents/skills/link-downloader'
        b = self.project / '.claude/skills/link-downloader'
        self.assertEqual((a / 'SKILL.md').read_bytes(), (b / 'SKILL.md').read_bytes())
        self.assertIn('choose_download', (a / 'SKILL.md').read_text('utf-8'))
        self.assertIn('link-downloader', (a / 'agents/openai.yaml').read_text('utf-8'))
        for name in ['AGENTS.md', 'CLAUDE.md']:
            rules = (self.project/name).read_text('utf-8')
            for term in ('链接', 'inspect_media', 'choose_download', 'menu_number', 'with_cover_number',
                         'not_submitted', 'get_status'):
                self.assertIn(term, rules)
            self.assertNotIn('sample.invalid', rules)

    def test_idempotent_moved_folder_and_disconnect(self):
        configure(self.project, self.command)
        config = self.project / '.mcp.json'
        stamp = config.stat().st_mtime_ns
        configure(self.project, self.command)
        self.assertEqual(stamp, config.stat().st_mtime_ns)
        moved = (str(self.root / '新路径' / 'agent.exe'),)
        configure(self.project, moved)
        self.assertIn('新路径', config.read_text('utf-8'))
        added = self.project / '.codex' / '我的文件.md'
        added.write_bytes(b'mine')
        configure(self.project, moved, disconnect=True)
        configure(self.project, moved, disconnect=True)
        self.assertEqual(added.read_bytes(), b'mine')
        self.assertFalse(config.exists())
        self.assertFalse((self.project/MANIFEST).exists())
        self.assertEqual([p for p in self.project.rglob('*') if p.is_file()], [added])

    def test_unknown_or_changed_file_is_never_overwritten(self):
        self.project.mkdir()
        config = self.project / '.mcp.json'
        config.write_bytes(b'other')
        with self.assertRaises(Problem):
            configure(self.project, self.command)
        self.assertEqual(list(self.project.iterdir()), [config])
        self.assertEqual(config.read_bytes(), b'other')
        config.unlink()
        configure(self.project, self.command)
        config.write_bytes(b'changed')
        for remove in [False, True]:
            with self.assertRaises(Problem):
                configure(self.project, self.command, disconnect=remove)
            self.assertEqual(config.read_bytes(), b'changed')
            self.assertTrue((self.project / 'CLAUDE.md').exists())

    def test_untrusted_manifest_cannot_select_target(self):
        configure(self.project, self.command)
        outside = self.root/'outside'
        outside.write_bytes(b'test')
        marker = self.project/MANIFEST
        data = json.loads(marker.read_bytes())
        data['../outside'] = 'irrelevant'
        marker.write_text(json.dumps(data))
        with self.assertRaises(Problem):
            configure(self.project, self.command, disconnect=True)
        self.assertEqual(outside.read_bytes(), b'test')
