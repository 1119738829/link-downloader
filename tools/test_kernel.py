"""内核更新和补丁。不联网，单独进程验证第一次导入和自动退回。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from testkit import ROOT, sandbox

_BOX = sandbox()
from app import core_update as cu


class UpdateTest(unittest.TestCase):
    def test_broken_update(self):
        """文件哈希全对也可能不能用。不能把坏包的一部分和内置版混起来。"""
        for problem in ('raise RuntimeError("broken module")', 'class YoutubeDL: pass'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory(dir=_BOX) as appdata:
                root = Path(appdata, 'VideoDownloader')
                root.mkdir()
                (root / 'config.json').write_bytes(b'{}')
                neighbor = root / 'core_update.mine'
                neighbor.write_bytes(b'mine')
                for folder in ('core_update', 'core_update.next'):
                    pkg = root / folder / 'yt_dlp'
                    pkg.mkdir(parents=True)
                    (pkg / '__init__.py').write_text(problem, encoding='utf-8')
                    (pkg / 'version.py').write_text("__version__ = '2099.01.01'\n", encoding='utf-8')
                    cu._write_manifest(str(pkg.parent))
                original = (root / 'core_update' / 'versions.json').read_bytes()
                code = """
from app import core_update as cu, core
cu.install_override()
core.preload()
with core.new_ydl({'quiet': True}) as y:
    assert y.get_info_extractor('Generic')
assert not cu.override_active()
assert cu.current_version() != '2099.01.01'
"""
                p = subprocess.run([sys.executable, '-c', code], cwd=ROOT, timeout=40,
                                   env=dict(os.environ, APPDATA=appdata), capture_output=True)
                self.assertEqual(p.returncode, 0, p.stderr[-600:])
                self.assertEqual(neighbor.read_bytes(), b'mine')
                self.assertEqual((root / 'core_update.prev' / 'versions.json').read_bytes(), original)

    def test_usable_update(self):
        import importlib.util
        with tempfile.TemporaryDirectory(dir=_BOX) as appdata:
            root = Path(appdata, 'VideoDownloader')
            root.mkdir()
            (root / 'config.json').write_bytes(b'{}')
            folder = root / 'core_update.next'
            source = Path(importlib.util.find_spec('yt_dlp').origin).parent
            shutil.copytree(source, folder / 'yt_dlp', ignore=shutil.ignore_patterns('__pycache__'))
            (folder / 'yt_dlp' / 'version.py').write_text(
                (folder / 'yt_dlp' / 'version.py').read_text(encoding='utf-8') + "\n__version__ = '2099.01.01'\n", encoding='utf-8')
            cu._write_manifest(str(folder))
            code = """
from app import core_update as cu, core
assert cu.install_override()
core.preload()
assert cu.override_active(), core.startup_log
assert cu.current_version() == '2099.01.01'
with core.new_ydl({'quiet': True}) as y:
    assert y.get_info_extractor('Generic')
"""
            p = subprocess.run([sys.executable, '-c', code], cwd=ROOT, timeout=60,
                               env=dict(os.environ, APPDATA=appdata), capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr[-600:])

    def test_bad_manifest(self):
        with tempfile.TemporaryDirectory(dir=_BOX) as folder, mock.patch.object(cu, 'OVERRIDE_DIR', folder), \
                mock.patch.object(cu, '_verify_result', None), mock.patch.object(cu, 'override_active', return_value=True):
            Path(folder, 'versions.json').write_text(json.dumps(['not an object']), encoding='utf-8')
            self.assertFalse(cu.verify_override())

    def test_optional_patch(self):
        code = """
import logging
from unittest.mock import patch
from app import core, extractors
from yt_dlp.extractor.bilibili import BilibiliBaseIE
from yt_dlp.downloader.fragment import FragmentFD
from yt_dlp.downloader.hls import HlsFD
from yt_dlp.downloader.external import FFmpegFD
from app import ffdl
logging.basicConfig(level=logging.WARNING)
old = HlsFD.can_download
del BilibiliBaseIE.extract_formats
del FragmentFD._write_ytdl_file
del FFmpegFD._call_downloader
with patch.object(extractors, '_patch_instagram', side_effect=RuntimeError('broken patch')) as f:
    for i in range(2):
        with core.new_ydl({'quiet':True}) as y:
            assert y.get_info_extractor('Generic')
    assert f.call_count == 1
assert HlsFD.can_download is not old
ffdl.install()
"""
        p = subprocess.run([sys.executable, '-c', code], cwd=ROOT, timeout=40, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr[-600:])
        for name in (b'extract_formats', b'_write_ytdl_file', b'_call_downloader', b'broken patch'):
            self.assertIn(name, p.stderr)


if __name__ == '__main__':
    unittest.main()
