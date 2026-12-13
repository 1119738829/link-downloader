"""app_update 的单元测试：用伪造的 GitHub 发布信息检查版本比较、安装包选择和发布说明的分组。

运行：.venv\\Scripts\\python.exe tools\\test_app_update.py
"""
import hashlib
import http.server
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app_update  # noqa: E402

NOTES = '''一段开头的话。

## 更新内容

### 修复
- 修了 **一个** 问题
- [安卓版] 只有手机上才有的修复
### 新功能
- 自动准备 YouTube 组件（`deno.exe`）
- [电脑版] 内置浏览器登录
  这是上一条的续行
- 【安卓版】网页登录
### 改进
* 滚动更顺了

## 下载
- LinkDownloader-9.9.9-windows-setup.exe
'''


def release(body=NOTES, version='9.9.9', digest='sha256:' + 'ab' * 32):
    def asset(name, size):
        return {'name': name, 'size': size, 'browser_download_url': f'https://example.invalid/{name}', 'digest': digest}
    return {'html_url': 'https://example.invalid/release', 'published_at': '2026-11-10T08:00:00Z', 'body': body,
            'assets': [asset(f'LinkDownloader-{version}-windows.zip', 200), asset(f'LinkDownloader-{version}-windows-setup.exe', 100),
                       asset('LinkDownloader-2.1.1-android.apk', 50), asset('notes.txt', 1)]}


class ParseRelease(unittest.TestCase):
    def test_newer_windows_prefers_setup(self):
        rel = app_update.parse_release(release(), 'windows', '2.4.1')
        self.assertEqual(rel['version'], '9.9.9')
        self.assertTrue(rel['download'].endswith('-windows-setup.exe'))
        self.assertEqual((rel['size'], rel['digest'], rel['published']), (100, 'ab' * 32, '2026-11-10T08:00:00Z'))

    def test_not_newer(self):
        self.assertIsNone(app_update.parse_release(release(), 'windows', '9.9.9'))
        self.assertIsNone(app_update.parse_release(release(), 'windows', '10.0'))
        self.assertIsNone(app_update.parse_release(release(), 'android', '2.1.1'))     # 这次发布里安卓版没变

    def test_each_platform_has_own_version(self):
        self.assertEqual(app_update.parse_release(release(), 'android', '2.0.0')['version'], '2.1.1')

    def test_version_compare_is_numeric(self):
        self.assertIsNotNone(app_update.parse_release(release(version='2.10.0'), 'windows', '2.9.0'))
        self.assertIsNone(app_update.parse_release(release(version='2.5.0'), 'windows', '2.5.0'))

    def test_no_digest(self):
        self.assertEqual(app_update.parse_release(release(digest=None), 'windows', '1.0')['digest'], '')

    def test_mirror(self):
        """镜像的地址 = 根地址 + 附件的文件名（镜像上的文件和 GitHub 上的同名）"""
        rel = app_update.parse_release(release(), 'windows', '2.4.1')
        self.assertEqual(rel['mirror'], 'https://dl.moyerzhang.com/LinkDownloader-9.9.9-windows-setup.exe')
        self.assertEqual(rel['mirror_zip'], 'https://dl.moyerzhang.com/LinkDownloader-9.9.9-windows.zip')
        rel = app_update.parse_release(release(), 'android', '2.0.0')
        self.assertEqual((rel['mirror'], rel['mirror_zip']), ('https://dl.moyerzhang.com/LinkDownloader-2.1.1-android.apk', ''))

    def test_mirror_without_zip(self):
        """这次发布没有免安装版：不编一个打不开的地址"""
        data = release()
        data['assets'] = [a for a in data['assets'] if not a['name'].endswith('.zip')]
        self.assertEqual(app_update.parse_release(data, 'windows', '2.4.1')['mirror_zip'], '')


class ParseNotes(unittest.TestCase):
    def test_groups_in_fixed_order_and_platform_filter(self):
        got = app_update.parse_notes(NOTES, 'windows')
        self.assertEqual([g['title'] for g in got], ['新功能', '改进', '修复'])
        self.assertEqual(got[0]['items'], ['自动准备 YouTube 组件（`deno.exe`）', '内置浏览器登录 这是上一条的续行'])
        self.assertEqual(got[1]['items'], ['滚动更顺了'])
        self.assertEqual(got[2]['items'], ['修了 **一个** 问题'])

    def test_android_sees_its_own(self):
        got = app_update.parse_notes(NOTES, 'android')
        self.assertEqual(got[0]['items'], ['自动准备 YouTube 组件（`deno.exe`）', '网页登录'])
        self.assertEqual(got[2]['items'], ['修了 **一个** 问题', '只有手机上才有的修复'])

    def test_download_section_is_not_included(self):
        text = str(app_update.parse_notes(NOTES, 'windows'))
        self.assertNotIn('setup.exe', text)
        self.assertNotIn('开头的话', text)

    def test_fallback_plain_list(self):
        got = app_update.parse_notes('## 更新内容\n- 第一条\n- 第二条\n\n## 别的\n- 不要', 'windows')
        self.assertEqual(got, [{'title': '', 'items': ['第一条', '第二条']}])

    def test_fallback_without_heading(self):
        got = app_update.parse_notes('修了几个问题\n- 甲\n- 乙', 'android')
        self.assertEqual(got, [{'title': '', 'items': ['修了几个问题', '甲', '乙']}])

    def test_empty(self):
        self.assertEqual(app_update.parse_notes('', 'windows'), [])
        self.assertEqual(app_update.parse_notes(None, 'windows'), [])

    def test_group_only_for_other_platform_is_dropped(self):
        got = app_update.parse_notes('## 更新内容\n### 新功能\n- [安卓版] 手机的\n### 修复\n- 通用的', 'windows')
        self.assertEqual(got, [{'title': '修复', 'items': ['通用的']}])


class DownloadInstaller(unittest.TestCase):
    """应用内更新：校验通过才留下文件；校验不通过、没有校验值都不留文件（也就不会被运行）。"""

    @classmethod
    def setUpClass(cls):
        cls.payload = os.urandom(1 << 20)
        cls.connect = threading.Event()         # /stuck：放行之前一直不回答
        cls.rest = threading.Event()            # /half：放行之前只给一半；/slow：每秒 20 KB，直到放行

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith('/stuck'):
                    cls.connect.wait(20)
                self.send_response(200)
                self.send_header('Content-Length', str(len(cls.payload)))
                self.end_headers()
                n = len(cls.payload) // 2 if self.path.startswith('/half') else 0
                try:
                    while self.path.startswith('/slow') and not cls.rest.wait(0.05):
                        self.wfile.write(cls.payload[n:n + 1024])
                        n += 1024
                    self.wfile.write(cls.payload[:n] if self.path.startswith('/half') else b'')
                    if self.path.startswith('/half'):
                        cls.rest.wait(20)
                    self.wfile.write(cls.payload[n:])
                except OSError:                 # 那边取消了
                    pass

            def log_message(self, *a):
                pass
        cls.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f'http://127.0.0.1:{cls.srv.server_port}/LinkDownloader-9.9.9-windows-setup.exe'

    @classmethod
    def tearDownClass(cls):
        cls.connect.set()
        cls.rest.set()
        cls.srv.shutdown()

    def start(self, path, folder, cancelled=None):
        """在后台下载；返回 (线程, 结果列表)"""
        rel = dict(self.rel(hashlib.sha256(self.payload).hexdigest()), download=f'http://127.0.0.1:{self.srv.server_port}{path}')
        got = []

        def work():
            try:
                got.append(app_update.download_installer(rel, folder, cancelled=cancelled))
            except BaseException as e:  # noqa: BLE001
                got.append(e)
        t = threading.Thread(target=work, daemon=True)
        t.start()
        return t, got

    def rel(self, digest):
        return {'download': self.url, 'name': 'LinkDownloader-9.9.9-windows-setup.exe', 'digest': digest, 'size': len(self.payload)}

    def test_good_digest(self):
        with tempfile.TemporaryDirectory() as d:
            seen = []
            path = app_update.download_installer(self.rel(hashlib.sha256(self.payload).hexdigest()), d, seen.append)
            with open(path, 'rb') as f:
                self.assertEqual(f.read(), self.payload)
            self.assertEqual(seen[-1], 1.0)

    def test_bad_digest_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):
                app_update.download_installer(self.rel('00' * 32), d)
            self.assertEqual(os.listdir(d), [])

    def test_missing_digest_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):
                app_update.download_installer(self.rel(''), d)
            self.assertEqual(os.listdir(d), [])

    def test_reuses_verified_file(self):
        """下载完选了「稍后安装」：下次点「下载并安装」直接用已经下好、校验对得上的文件。"""
        with tempfile.TemporaryDirectory() as d:
            rel = self.rel(hashlib.sha256(self.payload).hexdigest())
            path = app_update.download_installer(rel, d)
            again = app_update.download_installer(dict(rel, download='http://127.0.0.1:9/unreachable'), d)
            self.assertEqual(again, path)

    def test_stale_file_is_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            rel = self.rel(hashlib.sha256(self.payload).hexdigest())
            with open(os.path.join(d, rel['name']), 'wb') as f:
                f.write(b'half downloaded or tampered')
            path = app_update.download_installer(rel, d)
            with open(path, 'rb') as f:
                self.assertEqual(f.read(), self.payload)

    def test_cancel_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(InterruptedError):
                app_update.download_installer(self.rel(hashlib.sha256(self.payload).hexdigest()), d, cancelled=lambda: True)
            self.assertEqual(os.listdir(d), [])

    def test_cancel_while_slow(self):
        """网速很慢（几 KB 几 KB 地来）时取消：马上停，不用等攒够一大块。"""
        with tempfile.TemporaryDirectory() as d:
            self.rest.clear()
            stop = threading.Event()
            t, got = self.start('/slow', d, stop.is_set)
            for _ in range(200):
                if os.listdir(d):
                    break
                time.sleep(0.01)
            stop.set()
            t.join(3)
            self.rest.set()
            self.assertTrue(got, '取消以后 3 秒还没停')
            self.assertIsInstance(got[0], InterruptedError)
            self.assertEqual(os.listdir(d), [])

    def test_two_downloads_at_once(self):
        """GitHub 卡在连接上，取消后换成镜像：旧的那次这时才连上，不能弄坏、也不能删掉新下的那一份。"""
        with tempfile.TemporaryDirectory() as d:
            self.connect.clear()
            self.rest.clear()
            old, old_got = self.start('/stuck', d, lambda: True)        # 已经点了取消，线程还卡着
            new, new_got = self.start('/half', d)
            for _ in range(200):
                if os.listdir(d):
                    break
                time.sleep(0.01)
            time.sleep(0.2)
            self.connect.set()
            old.join(5)
            self.rest.set()
            new.join(5)
            self.assertIsInstance(old_got[0], InterruptedError)
            self.assertIsInstance(new_got[0], str, new_got)
            with open(new_got[0], 'rb') as f:
                self.assertEqual(f.read(), self.payload)
            self.assertEqual(os.listdir(d), [os.path.basename(new_got[0])])

    def test_late_failure_keeps_finished_file(self):
        """镜像已经下好了，旧的那次这时才失败：不能把好的那份删掉。"""
        with tempfile.TemporaryDirectory() as d:
            path = app_update.download_installer(self.rel(hashlib.sha256(self.payload).hexdigest()), d)
            with self.assertRaises(Exception):
                app_update.download_installer(dict(self.rel('00' * 32), download='http://127.0.0.1:9/unreachable'), d)
            self.assertTrue(os.path.isfile(path))

    def test_only_setup_exe(self):
        with tempfile.TemporaryDirectory() as d:
            rel = dict(self.rel(hashlib.sha256(self.payload).hexdigest()), name='LinkDownloader-9.9.9-windows.zip')
            with self.assertRaises(RuntimeError):
                app_update.download_installer(rel, d)


if __name__ == '__main__':
    unittest.main(verbosity=1)
