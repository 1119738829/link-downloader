"""所有凭据均为临时合成样本，测试不使用开发者的浏览器、桌面文件或原软件用户目录。"""
import os
import tempfile
import time
from pathlib import Path
from unittest import TestCase, mock

from yt_dlp.networking import Request

from app import secure_store
from link_agent.inspect import Inspector
from link_agent.local_login import change, parse_rows, site_login, state_path
from link_agent.runtime import Problem, Runtime
from link_agent.site_reader import Reader
from link_agent.site_session import direct_site, login_route

from .test_site_session import Transport, WATCH, X_POST

TOKEN = 'artificial_login_sample'
YOUTUBE = f'#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\t{TOKEN}\r\n'.encode()
BILI = YOUTUBE.replace(b'youtube', b'bilibili').replace(b'SAPISID', b'SESSDATA')
X = YOUTUBE.replace(b'youtube', b'x').replace(b'SAPISID', b'auth_token')


class LocalLogin(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rt = Runtime(self.root / 'state', self.root / 'out', ())
        self.desktop = self.root / 'roaming' / 'VideoDownloader'
        (self.desktop / 'cookies').mkdir(parents=True)
        self.export = self.root / 'my-site.txt'
        self.export.write_bytes(YOUTUBE)
        env = mock.patch.dict(os.environ, APPDATA=str(self.desktop.parent))
        env.start()
        self.addCleanup(env.stop)

    def test_read_only_and_per_request_refresh(self):
        app_file = self.desktop / 'cookies' / 'site_youtube.com.bin'
        app_file.write_bytes(secure_store.protect(YOUTUBE))
        (self.desktop / 'bilibili.bin').write_bytes(secure_store.protect(BILI))
        (self.desktop / 'bilibili_meta.bin').write_bytes(b'never read')
        (self.desktop / 'cookies' / 'sample.txt').write_bytes(b'untouched')
        with mock.patch('link_agent.local_login.read_regular') as read:
            self.assertEqual(site_login(self.rt, 'YouTube'), [])
            change(self.rt, 'login-share')
            read.assert_not_called()
        self.rt.prepare()
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.desktop.rglob('*') if p.is_file()}
        self.assertEqual([c.value for c in site_login(self.rt, 'YouTube')], [TOKEN])
        self.assertEqual([c.name for c in site_login(self.rt, '哔哩哔哩')], ['SESSDATA'])
        self.assertEqual(site_login(self.rt, 'X'), [])
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns)
                                 for p in self.desktop.rglob('*') if p.is_file()})
        app_file.write_bytes(secure_store.protect(YOUTUBE.replace(TOKEN.encode(), b'changed')))
        self.assertEqual(site_login(self.rt, 'YouTube')[0].value, 'changed')
        app_file.unlink()
        self.assertEqual(site_login(self.rt, 'YouTube'), [])
        app_file.write_bytes(secure_store.MAGIC_PLAIN + YOUTUBE)
        with self.assertRaises(Problem):
            site_login(self.rt, 'YouTube')

    def test_import_is_encrypted_atomic_and_separate(self):
        change(self.rt, 'login-share')
        app_file = self.desktop / 'cookies' / 'site_youtube.com.bin'
        app_file.write_bytes(secure_store.protect(YOUTUBE.replace(TOKEN.encode(), b'other')))
        change(self.rt, 'login-import', source=self.export)
        self.assertEqual(self.export.read_bytes(), YOUTUBE)
        self.assertTrue(site_login(self.rt, 'YouTube')[0].has_nonstandard_attr('HttpOnly'))
        self.export.write_bytes(X)
        change(self.rt, 'login-import', source=self.export)
        original = state_path(self.rt).read_bytes()
        self.assertNotIn(TOKEN.encode(), original)
        self.assertNotIn(b'YouTube', original)
        self.assertEqual(site_login(self.rt, 'YouTube')[0].value, TOKEN)
        self.assertEqual(site_login(self.rt, 'X')[0].value, TOKEN)
        self.assertNotIn(TOKEN, change(self.rt, 'login-status'))
        self.export.write_bytes(b'bad file')
        with self.assertRaises(Problem):
            change(self.rt, 'login-import', source=self.export)
        self.assertEqual(state_path(self.rt).read_bytes(), original)
        self.export.write_bytes(YOUTUBE)
        with mock.patch('link_agent.local_login.crypt', side_effect=OSError), self.assertRaises(Problem):
            change(self.rt, 'login-import', source=self.export)
        self.assertEqual(state_path(self.rt).read_bytes(), original)
        change(self.rt, 'login-off')
        self.assertFalse(state_path(self.rt).exists())
        self.assertTrue(app_file.is_file())
        self.assertEqual(self.export.read_bytes(), YOUTUBE)
        self.assertEqual(site_login(self.rt, 'YouTube'), [])

    def test_reject_broad_expired_invalid_and_ambiguous_files(self):
        for bad in [b'', YOUTUBE + X, YOUTUBE * 2, YOUTUBE.replace(b'youtube', b'google'),
                    YOUTUBE.replace(b'.youtube.com', b'.youtube.com.evil.invalid'),
                    YOUTUBE.replace(b'0\t', b'invalid\t'), YOUTUBE.replace(b'0\t', b'123\t'),
                    YOUTUBE.replace(b'SAPISID', b'visitor'), YOUTUBE.replace(b'TRUE', b'FALSE'),
                    YOUTUBE.replace(b'login', b'login;inject'), YOUTUBE.replace(b'/', b'x'),
                    YOUTUBE.replace(b'0\t', f'{int(time.time())-1}\t'.encode())]:
            with self.assertRaises(Problem):
                parse_rows(bad)
        self.assertEqual(parse_rows(b'\xef\xbb\xbf' + YOUTUBE)[0], 'YouTube')
        self.assertEqual(len(parse_rows(YOUTUBE + X, 'YouTube')[1]), 1)
        nameless = b'.youtube.com\tTRUE\t/\tTRUE\t0\t\tunused\n'
        self.assertEqual(len(parse_rows(nameless + YOUTUBE)[1]), 1)
        with self.assertRaises(Problem):
            parse_rows(nameless)
        (self.root / '.mcp.json').touch()
        with self.assertRaises(Problem):
            change(self.rt, 'login-import', source=self.export)
        (self.root / '.mcp.json').unlink()
        (self.root / 'linked.txt').hardlink_to(self.export)
        with self.assertRaises(Problem):
            change(self.rt, 'login-import', source=self.export)

    def test_scope_and_redirects(self):
        insp = Inspector(self.rt)
        wire = Transport()
        insp.net.connection = wire.connection
        wire.queue(302, ['Location: https://www.youtube.com/account'])
        for _ in range(6):
            wire.queue()
        with Reader(insp, 'YouTube') as reader:
            reader.session.authorize(insp.net, parse_rows(YOUTUBE)[1])
            reader.urlopen(WATCH)
            reader.urlopen('https://www.youtube.com/account')
            reader.urlopen(WATCH.replace('https:', 'http:'))
            reader.urlopen(WATCH.replace('www.', 'other.'))
            reader.urlopen('https://www.google.com/watch?v=AAAAAAAAAAA')
            reader.urlopen('https://video.googlevideo.com/playback')
        self.assertIn(TOKEN, wire.sent[0]['Cookie'])
        self.assertFalse(any('Cookie' in h for h in wire.sent[1:]))
        self.assertFalse(direct_site('YouTube', 'https://other.youtube.com/watch?v=AAAAAAAAAAA'))
        self.assertFalse(login_route('YouTube', insp.net.valid(WATCH), 'POST'))
        self.assertFalse(login_route('X', insp.net.valid(X_POST), 'POST'))

    def test_x_read_only_and_no_echo_on_redirect(self):
        insp = Inspector(self.rt)
        wire = Transport()
        insp.net.connection = wire.connection
        wire.queue(302, [f'Location: https://files.example.org/media?value={TOKEN}'])
        with Reader(insp, 'X') as reader:
            reader.session.authorize(insp.net, parse_rows(X)[1])
            with self.assertRaises(Problem) as caught:
                reader.urlopen(Request(X_POST, headers={'Cookie': 'ignored'}))
        self.assertEqual(caught.exception.code, 'privacy')
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertEqual(len(wire.sent), 1)
        self.assertEqual(wire.sent[0]['Cookie'], 'auth_token=' + TOKEN)
