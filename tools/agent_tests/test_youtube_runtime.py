"""只在已核验的随包依赖上运行自制离线样本。不会访问外部网站或真实登录。"""
import hashlib
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import TestCase, mock

from link_agent.entry import parse_timeout
from link_agent.inspect import Inspector
from link_agent.runtime import NO_WINDOW, ROOT, Problem, Runtime
from link_agent.site_reader import Reader
from link_agent.sites import candidates, checked_formats
from link_agent.youtube_runtime import checked, local_js


class LocalJS(TestCase):
    def test_damaged_runtime_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'runtime.sample'
            data = b'original'
            p.write_bytes(data)
            expected = hashlib.sha256(data).hexdigest()
            self.assertEqual(checked(p, expected), p)
            p.write_bytes(b'abnormal state')
            with self.assertRaises(Problem) as cm:
                checked(p, expected)
            self.assertEqual(cm.exception.code, 'youtube_runtime')

    def test_explicit_local_only_and_deno_permissions(self):
        from yt_dlp.extractor.youtube.jsc._builtin.deno import DenoJCP
        from .clients import isolated_env

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ):
            home = Path(d)
            rt = Runtime(home / 'state', home / 'out', ())
            isolated = isolated_env(home)
            os.environ.clear()
            os.environ.update(isolated)
            rt.prepare()
            with Reader(Inspector(rt), 'X') as reader:
                self.assertFalse(reader.params['js_runtimes'])
            options = local_js(rt)
            if not options:
                self.skipTest('须先运行 tools/prepare_agent_js.py 并安装独立依赖')
            with Reader(Inspector(rt), 'YouTube') as reader:
                self.assertFalse(reader.params['remote_components'])
                self.assertEqual(reader.params['js_runtimes'], options)
            flags = DenoJCP._DENO_BASE_OPTIONS
            self.assertTrue({'--no-prompt', '--no-remote', '--no-config'} <= set(flags))
            self.assertFalse(any('allow-' in flag for flag in flags))
            script = b"""
            for (const name of ["env", "read", "write", "net", "run", "ffi"]) {
                if ((await Deno.permissions.query({name})).state === "granted") Deno.exit(5);
            }
            console.log(7 * 9);
            """
            exe = Path(options['deno']['path'])
            self.assertEqual(exe.parent, ROOT / 'build' / 'agent-deno')
            result = subprocess.run([exe, 'run', *flags, '--no-npm', '--cached-only', '-'], cwd=home,
                                    input=script, capture_output=True, timeout=12, creationflags=NO_WINDOW)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout.strip(), b'63')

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
