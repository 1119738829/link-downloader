"""借用软件的下载位置、YouTube 组件和系统通知。只读，自制的假数据目录。"""
import hashlib
import json
import os
import subprocess
import tempfile
import _winapi
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import TestCase, mock, skipUnless

from app.single_instance import SingleInstance, name_for
from link_agent import desktop
from link_agent.entry import parse_timeout
from link_agent.inspect import Inspector
from link_agent.runtime import NO_WINDOW, Runtime, default_runtime
from link_agent.site_reader import Reader
from link_agent.sites import candidates, checked_formats



class Bridge(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='共用 设置 ')))
        self.folder = self.root / 'roaming' / 'VideoDownloader'
        self.folder.mkdir(parents=True)
        self.runtime = Runtime(self.root / 'home', self.root / 'fallback', (), desktop=self.folder)

    def config(self, **fields):
        (self.folder / 'config.json').write_text(json.dumps(fields, ensure_ascii=False), 'utf-8')

    def test_downloads_follow_the_app(self):
        self.assertEqual(desktop.downloads(self.runtime), self.root / 'fallback')
        self.assertEqual(desktop.downloads(Runtime(self.root, self.root / 'fallback', ())), self.root / 'fallback')
        chosen = self.root / '我的 下载'
        self.config(download_dir=str(chosen))
        self.assertEqual(desktop.downloads(self.runtime), chosen.resolve() / 'AI 下载')
        for bad in (r'\\\\server\\share', '相对目录', '', 7, None, 'x' + chr(0)):
            with self.subTest(bad=bad):
                self.config(download_dir=bad)
                self.assertEqual(desktop.downloads(self.runtime), self.root / 'fallback')
        # 不少人把下载文件夹搬到别的盘，原地留一个链接
        moved = self.root / '另一个盘'
        moved.mkdir()
        _winapi.CreateJunction(str(moved), str(chosen))
        try:
            self.config(download_dir=str(chosen))
            self.assertEqual(desktop.downloads(self.runtime), moved.resolve() / 'AI 下载')
        finally:
            chosen.rmdir()

    def test_damaged_settings_mean_defaults(self):
        for raw in (b'', b'[]', b'{"ai_login": true', b'{"ai_login": 1}', b'{"ai_login": "true"}', b'\\xff' * 9):
            with self.subTest(raw=raw):
                (self.folder / 'config.json').write_bytes(raw)
                self.assertFalse(desktop.shares_login(self.folder))
                self.assertEqual(desktop.saved_proxy(self.folder), '')
        self.config(ai_login=True)
        self.assertTrue(desktop.shares_login(self.folder))

    def test_places_do_not_depend_on_appdata_redirection(self):
        with mock.patch.dict(os.environ, APPDATA=str(self.folder.parent)):
            isolated = default_runtime()
        self.assertEqual((isolated.home, isolated.desktop), (self.folder / 'ai', self.folder))
        real = os.path.join(os.environ['USERPROFILE'], 'AppData', 'Roaming')
        with mock.patch.dict(os.environ, APPDATA=real), mock.patch('app.single_instance.is_standard', return_value=True):
            normal = default_runtime()
        self.assertNotIn('AppData', str(normal.home))
        self.assertNotIn('AppData', str(normal.chat))
        self.assertNotIn(normal.home, normal.chat.parents)

    def test_youtube_component_must_match_the_apps_record(self):
        self.assertEqual(desktop.js_runtimes(self.runtime), {})
        exe = self.folder / 'runtime' / 'deno.exe'
        exe.parent.mkdir()
        exe.write_bytes(b'sample')
        meta = exe.with_name('runtime.json')
        self.assertIsNone(desktop.deno(self.folder))
        meta.write_text(json.dumps({'deno': {'sha256': hashlib.sha256(b'sample').hexdigest()}}), 'utf-8')
        self.assertEqual(desktop.deno(self.folder), exe)
        exe.write_bytes(b'changed')
        self.assertIsNone(desktop.deno(self.folder))
        self.assertEqual(exe.read_bytes(), b'changed')          # 只是不用，不替软件删
        inspector = Inspector(self.runtime)
        with Reader(inspector, 'YouTube') as reader:
            self.assertFalse(reader.params['js_runtimes'] or reader.params['remote_components'])
        self.assertEqual(inspector.warnings, [desktop.NO_DENO])
        with Reader(Inspector(self.runtime), 'X') as reader:
            self.assertFalse(reader.params['js_runtimes'])

    def test_open_app_is_noticed_and_asked(self):
        self.assertFalse(desktop.app_open(None))
        self.assertFalse(desktop.app_open(self.folder, ask=True))
        instance = SingleInstance(name_for(str(self.folder)))
        try:
            self.assertTrue(desktop.app_open(self.folder))
            self.assertFalse(instance.ai_requested())
            self.assertTrue(desktop.app_open(self.folder, ask=True))
            self.assertTrue(instance.ai_requested())
            self.assertFalse(instance.ai_requested())
            other = self.root / 'roaming2' / 'VideoDownloader'
            self.assertFalse(desktop.app_open(other))
            with ThreadPoolExecutor(1) as again:         # 又点了一次软件图标：不能把请求抢走
                second = again.submit(SingleInstance, name_for(str(self.folder))).result(5)
                self.assertFalse(second.primary)
                self.assertTrue(desktop.app_open(self.folder, ask=True))
                self.assertFalse(second.ai_requested())
                self.assertTrue(instance.ai_requested())
                again.submit(second.close).result(5)
        finally:
            instance.close()
        self.assertFalse(desktop.app_open(self.folder))


@skipUnless(os.environ.get('LD_DENO'), '没有给出 LD_DENO（deno.exe 的位置）')
class RealDeno(TestCase):
    def test_component_runs_without_permissions(self):
        from yt_dlp.extractor.youtube.jsc._builtin.deno import DenoJCP
        flags = DenoJCP._DENO_BASE_OPTIONS
        self.assertTrue({'--no-prompt', '--no-remote', '--no-config'} <= set(flags))
        self.assertFalse(any('allow-' in flag for flag in flags))
        script = b"""
        for (const name of ["env", "read", "write", "net", "run", "ffi"]) {
            if ((await Deno.permissions.query({name})).state === "granted") Deno.exit(5);
        }
        console.log(7 * 9);
        """
        with tempfile.TemporaryDirectory() as d:
            result = subprocess.run([os.environ['LD_DENO'], 'run', *flags, '--no-npm', '--cached-only', '-'], cwd=d,
                                    env=dict(os.environ, DENO_DIR=d, DENO_NO_UPDATE_CHECK='1'),
                                    input=script, capture_output=True, timeout=20, creationflags=NO_WINDOW)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, b'63'))


class Formats(TestCase):
    def test_storyboards_and_protected_media_never_become_options(self):
        entry = dict(fragments=[{}], url='https://example.org/photo')
        self.assertEqual(candidates(dict(entry, protocol='mhtml')), [])
        self.assertEqual(candidates(dict(entry, has_drm=True)), [])
        self.assertEqual(parse_timeout('https://example.org/file'), 42)
        self.assertEqual(parse_timeout('https://youtu.be/AAAAAAAAAAA'), 90)
        self.assertEqual(parse_timeout('https://b23.tv/1 https://v.douyin.com/2'), 135)

    def test_ordered_probes_use_fixed_request_budget(self):
        inspector = Inspector(Runtime(Path.cwd(), Path.cwd(), ()))
        inspector.read = mock.Mock(side_effect=lambda url, ref: [{'height': int(url.split('/')[-1])}])
        formats = [dict(height=i, url=f'https://media.googlevideo.com/{i}', protocol='https')
                   for i in range(1, 29)]
        values = checked_formats(inspector, {'formats': formats}, 'https://www.youtube.com/')
        self.assertEqual(inspector.read.call_count, 18)
        self.assertEqual([s['height'] for s in values], list(range(28, 10, -1)))
        self.assertTrue(inspector.warnings)
