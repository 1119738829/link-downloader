"""下载任务、文件归属、谷歌云盘和打包。"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
from testkit import PROGRAMS, needs, needs_program, ROOT
from app import core, gdrive, task_store
from .support import core_settings
from . import _TMP


@unittest.skipUnless(os.name == 'nt', 'Windows 文件权限')
class OutputPermissionsTest(unittest.TestCase):
    @staticmethod
    def permissions(path):
        import ctypes as c
        api = c.windll.advapi32
        data = c.create_string_buffer(65536)
        if not api.GetFileSecurityW(str(path), 4, data, len(data), c.byref(c.c_ulong())):
            raise c.WinError()
        control = c.c_ushort()
        if not api.GetSecurityDescriptorControl(data, c.byref(control), c.byref(c.c_ulong())):
            raise c.WinError()
        return control.value & 0x1000, data.raw   # SE_DACL_PROTECTED、完整的访问控制表

    @needs_program('ffmpeg')
    def test_rendered_files_inherit(self):
        from pathlib import Path
        from uuid import uuid4
        from app import danmaku, gif
        # 测试沙盒本身就是 mkdtemp，不能拿它当普通的下载目录。
        folder = Path(tempfile.gettempdir()) / uuid4().hex
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder)
        ff = PROGRAMS['ffmpeg']
        src, ass = folder / 'src.mp4', folder / 'test.ass'
        ass.write_text(danmaku.to_ass([], 160, 120), encoding='utf-8')
        subprocess.run([ff, '-v', 'error', '-f', 'lavfi', '-i', 'color=size=160x120:duration=0.3', src], check=True)
        original = src.read_bytes()
        protected, expected = self.permissions(ass)
        self.assertFalse(protected)
        mkdir = os.makedirs

        def deny(path, *args, **kwargs):
            if Path(path).parent == folder:
                raise PermissionError()
            return mkdir(path, *args, **kwargs)

        for fallback in (False, True):
            for ext in ('gif', 'mp4'):
                with self.subTest(ext=ext, fallback=fallback), mock.patch('os.makedirs', deny if fallback else mkdir):
                    dst = folder / f'成品{fallback}.{ext}'
                    if ext == 'gif':
                        gif.make(ff, src, dst)
                    else:
                        danmaku.burn(ff, src, ass, dst)
                    self.assertEqual(src.read_bytes(), original)
                    self.assertGreater(dst.stat().st_size, 0)
                    protected, acl = self.permissions(dst)
                    self.assertFalse(protected)
                    self.assertTrue(acl == expected, '成品的权限与旁边的新文件不同')


class SidecarTest(unittest.TestCase):
    def test_only_generated_attachments(self):
        d = tempfile.mkdtemp(dir=_TMP)
        names = ['Ep.1.mp4', 'Ep.1.jpg', 'Ep.1.zh-Hans.srt', 'Ep.1.danmaku.ass', 'Ep.1.danmaku.xml',
                 'Ep.1.5 特别篇.mp4', 'Ep.1.5 特别篇.jpg', 'Ep.1.笔记.txt', 'Ep.1.notes.txt', 'Ep.1.mp4.part']
        for n in names:
            open(os.path.join(d, n), 'wb').close()
        got = [os.path.basename(p) for p in gdrive.sidecars(os.path.join(d, 'Ep.1.mp4'))]
        self.assertEqual(got, ['Ep.1.danmaku.ass', 'Ep.1.danmaku.xml', 'Ep.1.jpg', 'Ep.1.zh-Hans.srt'])


class _FakeDrive:
    def __init__(self, remote):
        self.auth = types.SimpleNamespace(email="a@example.invalid", logged_in=True)
        self.remote = remote          # [{'id', 'size', 'md5Checksum'}]
        self.uploads = 0

    def ensure_folder(self, parts):
        return 'folder'

    def _list(self, name, parent, folder=False):
        return self.remote

    def find_same(self, *a, **k):
        return gdrive.Drive.find_same(self, *a, **k)

    def start_upload(self, path, parent, name):
        return 'session'

    def upload(self, path, session, progress, cancelled):
        self.uploads += 1
        return 'new-id'


class TaskEventsTest(unittest.TestCase):
    def test_once_and_only_for_the_selected_account(self):
        from app import task_events
        h = mock.Mock(history=None, _batch_done=0)
        h.settings.notify_done = False
        h.cloud_account.return_value = 'A'
        t = types.SimpleNamespace(id=1, status=core.RUNNING, cloud=True, cloud_account='A', filepath='x')
        previous = {}

        def changed(task, prev):
            task_events.on_status_changed(h, task, prev, None)

        def update(status):
            t.status = status
            task_events.advance(previous, t, changed)
        update(core.RUNNING)
        update(core.DONE)
        update(core.DONE)
        update(core.EXISTS)
        h.cloud_upload_task.assert_called_once_with(t)
        self.assertEqual(h._batch_done, 1)
        h.cloud_account.return_value = 'B'
        update(core.PAUSED)
        update(core.DONE)
        h.cloud_upload_task.assert_called_once_with(t)
        self.assertEqual(h._batch_done, 2)
        self.assertEqual(h._tasks_save_timer.start.call_count, 5)


class UploaderDedupTest(unittest.TestCase):
    def _run(self, remote_md5):
        d = tempfile.mkdtemp(dir=_TMP)
        path = os.path.join(d, 'v.mp4')
        with open(path, 'wb') as f:
            f.write(b'new!')
        drive = _FakeDrive([{'id': 'old-id', 'size': '4', 'md5Checksum': remote_md5}])
        up = gdrive.Uploader(drive, workers=0)
        up._persist = lambda: None
        recycled = []
        orig = gdrive.to_recycle_bin
        gdrive.to_recycle_bin = lambda p: recycled.append(p) or True
        try:
            j = {'path': path, 'account': gdrive.account_key(drive.auth), 'identity': gdrive._identity(path),
                 'folder': ['a'], 'size': 4, 'session': '', 'keep_local': False, 'state': 'running',
                 'done': 0}
            up._run(j)
        finally:
            gdrive.to_recycle_bin = orig
        return drive, j, recycled, up, path

    def test_same_name_size_but_different_content_is_uploaded(self):
        drive, j, recycled, _, _ = self._run(hashlib.md5(b'old!').hexdigest())
        self.assertEqual(drive.uploads, 1)
        self.assertEqual(j['file_id'], 'new-id')
        self.assertEqual(len(recycled), 1)          # 真传上去了，才按设置回收本地文件

    def test_identical_content_skips_upload(self):
        drive, j, recycled, _, _ = self._run(hashlib.md5(b'new!').hexdigest())
        self.assertEqual(drive.uploads, 0)
        self.assertEqual(j['file_id'], 'old-id')

    def test_replaced_file_is_not_considered_uploaded(self):
        _, _, _, up, path = self._run(hashlib.md5(b'new!').hexdigest())
        self.assertIsNotNone(up.uploaded_info(path))
        with open(path, 'wb') as f:
            f.write(b'a newer, longer version')
        self.assertIsNone(up.uploaded_info(path))


class TaskStoreTest(unittest.TestCase):
    def test_skipped_segments_survive_a_restart(self):
        """跳过了两片以后关掉软件，再打开接着下完：还是要告诉用户缺了多少。旧版本存的文件里没有这一项，也能读"""
        opt = core.QualityOption('1080p', '1080p', 'v', 'video', streams=[('v', 1)])
        info = {'id': 'v1', 'title': '测试', 'webpage_url': 'http://x/v', 'formats': [{'format_id': 'v', 'url': 'http://x/v'}]}
        t = core.DownloadTask(core.ParsedVideo(url='http://x/v', info=info, title='测试', platform='网页', duration=60, uploader='',
                                               options=[opt]), opt, _TMP)
        t.status = core.PAUSED
        t._frag.seen('v.mp4', 30)
        t._frag.missing.update({('v.mp4', 12): 'gone', ('v.mp4', 20): 'gone'})
        items = json.loads(json.dumps(task_store._snapshot([t])))
        path = os.path.join(tempfile.mkdtemp(dir=_TMP), 'tasks.json')
        for old in (False, True):
            if old:
                items[0].pop('skipped')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(items, f)
            with mock.patch.object(task_store, 'PATH', path):
                back, = task_store.load()
            self.assertEqual(back._frag.note(60), '' if old else '服务器上缺了 2 小段视频（约 4 秒），已跳过')

    def test_canceled_never_comes_back(self):
        """点了取消、下载线程还没停下来就关软件：下次打开不再出现，半成品也清掉。原来会以「已暂停」回来"""
        from pathlib import Path
        d = Path(tempfile.mkdtemp(dir=_TMP))
        with mock.patch.object(task_store, 'PATH', str(d / 'tasks.json')):
            tasks = []
            for i in range(3):
                info = {'id': str(i), 'title': 't', 'formats': [{'format_id': 'v', 'url': 'https://example.invalid/v.mp4'}]}
                opt = core.QualityOption('1080P', '1080P', 'v', 'video')
                t = core.DownloadTask(core.ParsedVideo('https://example.invalid/', info, 't', '网页', 0, '', [opt]), opt, str(d))
                t._expected_name = str(d / f'{i}.mp4')
                part = Path(t.files.temp(t._expected_name) + '.part')
                part.write_bytes(b'half')
                t.status = core.RUNNING
                t._settled.clear()
                tasks.append((t, part))
            (gone, half), (kept, mine), (late, other) = tasks
            gone._stop, kept._stop, late._stop = 'cancel', 'pause', 'cancel'
            late.status = core.FAILED           # 还没来得及取消就失败了的，列表里还在，下次打开也要在
            for t, _ in tasks:
                t.files.collect()
            task_store.save([gone, kept, late])
            self.assertEqual([t.video.info['id'] for t in task_store.load()], ['1', '2'])
            self.assertEqual((half.exists(), half.parent.exists(), mine.exists(), other.exists()), (False, False, True, True))

            def stopped():                      # 来得及停下来的：等它自己收拾完，不写进去
                time.sleep(0.1)
                gone.status = core.CANCELED
                gone._settled.set()
            threading.Thread(target=stopped).start()
            self.assertEqual(task_store.save([gone]), 0)

    def test_older_snapshot_cannot_overwrite_newer(self):
        old_path = task_store.PATH
        task_store.PATH = os.path.join(tempfile.mkdtemp(dir=_TMP), 'tasks.json')
        try:
            old_seq = task_store._next_seq()        # 后台线程先拿到旧快照……
            new_seq = task_store._next_seq()
            task_store._write([{'id': 'new'}], new_seq)     # ……退出时的同步保存先写完
            task_store._write([{'id': 'old'}], old_seq)     # 旧快照这时才拿到文件锁
            with open(task_store.PATH, encoding='utf-8') as f:
                self.assertEqual(json.load(f), [{'id': 'new'}])
        finally:
            task_store.PATH = old_path


@needs('yt_dlp')
class GalleryCancelTest(unittest.TestCase):
    """图文的图直接存进用户的文件夹：取消时只能删这个任务自己新下的"""

    def setUp(self):
        from pathlib import Path
        self.dest = Path(tempfile.mkdtemp(dir=_TMP))
        self.text, self.bad, self.stop_at = b'old', (), 0
        self.manager = core.DownloadManager(core_settings, lambda t: None, lambda *_: None)
        self.enterContext(mock.patch.object(core, 'fetch_file', self.fetch))

    def fetch(self, _ydl, urls, _headers, path, on_bytes, _stopped):
        i = int(re.search(r'(\d+)\.jpg', urls[0])[1])
        if i in self.bad:
            raise OSError('HTTP Error 404: Not Found')
        if self.stop_at and i >= self.stop_at:              # 前面几张都下好了，用户这时候点了取消
            until = time.monotonic() + 5
            while time.monotonic() < until and sum(b'new' in p.read_bytes() for p in self.dest.rglob('*.jpg')) < self.stop_at - 1:
                time.sleep(0.01)
            self.task._stop = 'cancel'
            raise core._Stopped()
        with open(path + '.part', 'wb') as f:
            f.write(self.text)
        os.replace(path + '.part', path)
        on_bytes(3)
        return 3, path

    def make(self, post='g1', count=8, **k):
        info = {'id': post, 'title': '旅行', 'vd_gallery': [{'url': f'https://example.invalid/{i}.jpg', 'ext': 'jpg'} for i in range(1, count + 1)]}
        opt = core.gallery_options(info)[0]
        self.task = core.DownloadTask(core.ParsedVideo(f'https://example.invalid/{post}', info, '旅行', '网页', 0, '', [opt]), opt, str(self.dest))
        for name, value in k.items():
            setattr(self.task, name, value)
        self.manager.tasks.append(self.task)
        self.manager._download(self.task)
        return self.task

    def left(self):
        return {int(p.stem[-2:]): p.read_bytes().decode() for p in self.dest.rglob('*.jpg')}

    def test_redownload_then_cancel(self):
        """「重新下载」下到一半取消：以前就有的图一张都不能少。原来 8 张只剩 3 张"""
        self.assertEqual(self.make().status, core.DONE)
        next(self.dest.rglob('*_02.jpg')).unlink()          # 这张用户自己删掉了：这次新下的，取消时删
        self.text, self.stop_at = b'new', 6
        self.assertEqual(self.make(overwrite=True).status, core.CANCELED)
        self.assertEqual(self.left(), {1: 'new', 3: 'new', 4: 'new', 5: 'new', 6: 'old', 7: 'old', 8: 'old'})

    def test_pictures_another_task_finished_with(self):
        """两个任务存进同一个文件夹，后一个用了前一个下好的图：它下完了，这几张就归它，前一个再取消也不能删"""
        self.bad = (5,)
        first = self.make()
        self.assertEqual((first.status, len(self.left())), (core.FAILED, 7))
        self.bad = ()
        self.assertEqual(self.make(pick=(4, 5, 6)).status, core.DONE)
        self.manager.cancel(first)
        self.assertEqual(set(self.left()), {4, 5, 6})

    def test_picture_both_tasks_were_writing(self):
        """两个任务同时下同一张：前一个先存好、下完了，后一个写完再取消，不能把前一个的删掉"""
        self.text = b'new'
        first, slow = self.make(), core.DownloadTask(self.task.video, self.task.option, str(self.dest))
        slow.files.release(p for p in map(str, self.dest.rglob('*.jpg')))
        for p in self.dest.rglob('*.jpg'):
            slow.files.remember(str(p))
        slow.files.cleanup()
        self.assertEqual((first.status, len(self.left())), (core.DONE, 8))

    def names(self):
        return sorted((str(p.relative_to(self.dest)).replace('\\', '/').replace(' [图文]', ''), p.read_bytes().decode()) for p in self.dest.rglob('*.jpg'))

    def test_same_title(self):
        """标题一样的几篇（日常打卡之类）：各存各的文件夹。原来都存进一个，后面几篇的图被当成下过了，还说「已完成」"""
        self.text = b'one'
        self.assertEqual(self.make('a', 3).status, core.DONE)
        self.text = b'two'
        self.assertEqual(self.make('b', 5).status, core.DONE)
        self.assertEqual(self.names(), [(f'旅行 (2)/旅行_0{i}.jpg', 'two') for i in range(1, 6)] + [(f'旅行/旅行_0{i}.jpg', 'one') for i in range(1, 4)])
        self.manager.tasks.clear()                              # 从列表里移除了，文件夹还在
        self.text = b'six'
        self.make('c', 2)
        self.assertEqual(self.names()[-5:-3], [('旅行 (3)/旅行_01.jpg', 'six'), ('旅行 (3)/旅行_02.jpg', 'six')])

    def test_same_title_one_picture(self):
        self.text = b'one'
        self.assertEqual(self.make('a', 1).status, core.DONE)
        self.text = b'two'
        self.assertEqual(self.make('b', 1).status, core.DONE)
        self.assertEqual(self.names(), [('旅行 (2).jpg', 'two'), ('旅行.jpg', 'one')])
        self.assertEqual([(t.status, os.path.basename(t.filepath)) for t in (self.make(p, 1) for p in 'ab')],       # 再点一次：还是自己那张
                         [(core.EXISTS, '旅行 [图文].jpg'), (core.EXISTS, '旅行 [图文] (2).jpg')])

    def test_same_title_picked_later(self):
        """同一篇接着补下别的几张、重新下载：还用它自己的文件夹，不管排在第几个；历史里的也认"""
        from app.history import History
        history = History(os.path.join(tempfile.mkdtemp(dir=_TMP), 'h.db'))
        self.addCleanup(history.conn.close)
        self.enterContext(mock.patch.object(self.manager, 'places', history.places))

        def got(*a, **k):
            task = self.make(*a, **k)
            history.add(task)
            return os.path.relpath(task.filepath, self.dest).replace(' [图文]', '').replace('\\', '/')
        self.assertEqual([got('a', 3), got('b', 5, pick=(4,)), got('b', 5, pick=(1, 2)), got('b', 5, overwrite=True)],
                         ['旅行', '旅行 (2)/旅行_04.jpg', '旅行 (2)', '旅行 (2)'])
        self.assertEqual(len(self.names()), 3 + 5)
        self.manager.tasks.clear()
        shutil.rmtree(self.dest / '旅行 [图文]')                   # 前一篇的文件夹删掉了：也不搬到它那儿去，那个名字留给下一篇
        self.assertEqual([got('b', 5, pick=(3,)), got('c', 2), got('a', 3)], ['旅行 (2)', '旅行', '旅行 (3)'])

    def test_folders_made_for_nothing(self):
        """暂停过、重开过软件再取消：新建的几层空文件夹收回，保存位置和里面有别的东西的不动"""
        for keep in (False, True):
            with self.subTest(keep=keep), mock.patch.object(self.manager, '_outtmpl', lambda t, s: os.path.join(t.out_dir, '抖音', '某人', '%(title)s.%(ext)s')):
                self.text, self.stop_at, home = b'new', 3, self.dest / '抖音'
                with mock.patch.object(core.DownloadManager, '_stopped', lambda m, t: m._transition(t, core.PAUSED)):
                    task = self.make()
                self.assertTrue((home / '某人').is_dir())
                if keep:
                    (home / '用户自己放的.txt').write_text('x', 'utf-8')
                task.files.restore(json.loads(json.dumps(task.files.dump())))
                self.manager.cancel(task)
                self.assertEqual([str(p.relative_to(self.dest)) for p in self.dest.rglob('*')], ['抖音', os.path.join('抖音', '用户自己放的.txt')] if keep else [])

    def test_drive_not_plugged_in(self):
        """移动硬盘没插的时候打开过软件：登记的东西原样留着，插上以后接着下、取消时照样清掉"""
        from app.task_files import TaskFiles
        home, away = self.dest / 'disk', self.dest / 'away'
        home.mkdir()
        files = TaskFiles(str(home))
        part = files.temp(str(home / '片子.mp4')) + '.part'
        with open(part, 'wb') as f:
            f.write(b'half')
        files.remember(part)
        saved = json.loads(json.dumps(files.dump()))
        home.rename(away)
        later = TaskFiles(str(home))
        later.restore(saved)
        self.assertEqual((later.dump(), later.has_temp()), (saved, True))
        self.assertEqual(later.cleanup(), 0)
        away.rename(home)
        for what in ('接着下', '取消'):
            again = TaskFiles(str(home))
            again.restore(later.dump())
            if what == '接着下':
                self.assertEqual(again.temp(str(home / '片子.mp4')) + '.part', part)
            else:
                later.cleanup()
                self.assertEqual(os.listdir(home), [])


@needs('yt_dlp')
class PictureInUseTest(unittest.TestCase):
    """图片下完改成正式文件名时，被杀毒软件或者同一篇的另一个任务占着：等一会儿再试。真存不进去的，不换着地址白下"""

    def fetch(self, blocked, stop=None):
        import io
        dest, asked, real = os.path.join(tempfile.mkdtemp(dir=_TMP), '图_01.jpg'), [], os.replace

        def urlopen(req):
            asked.append(req.url)
            r = io.BytesIO(b'\xff\xd8\xff' + b'x' * 99)
            r.headers = {'Content-Type': 'image/jpeg'}
            return r

        def replace(a, b):
            nonlocal blocked
            blocked -= 1
            if blocked >= 0:
                raise PermissionError(13, 'WinError 5', b)
            return real(a, b)
        try:
            with mock.patch.object(os, 'replace', replace), mock.patch.object(core, '_FILE_RETRY_WAIT', (0, 0, 0, 0, 5 if stop else 0)):
                core.fetch_file(types.SimpleNamespace(urlopen=urlopen), ['https://example.invalid/1', 'https://example.invalid/2'], {}, dest, None, stop)
            return len(asked), os.listdir(os.path.dirname(dest))
        except (PermissionError, core._Stopped) as e:
            return len(asked), type(e).__name__

    @unittest.skipUnless(os.name == 'nt', '只有 Windows 会这样')
    def test_wait_and_try_again(self):
        self.assertEqual(self.fetch(5), (1, ['图_01.jpg']))
        self.assertEqual(self.fetch(99), (1, 'PermissionError'))
        t0 = time.monotonic()
        self.assertEqual(self.fetch(99, lambda: True), (1, '_Stopped'))         # 等的时候点了取消，马上停
        self.assertLess(time.monotonic() - t0, 2)


class DriveTokenTest(unittest.TestCase):
    """谷歌云盘令牌：手机上以前是明文 JSON，现在和 B站登录一样加密；旧文件读出来就换成新格式"""

    def setUp(self):
        from app import secure_store
        self.ss = secure_store
        self.saved = (gdrive.TOKEN_PATH, gdrive.DIR, secure_store._backend)
        d = tempfile.mkdtemp(dir=_TMP)
        gdrive.DIR, gdrive.TOKEN_PATH = d, os.path.join(d, 'token.bin')
        # 假的 Keystore：按位取反，能看出来确实不是明文
        secure_store.set_backend(lambda b: bytes(x ^ 0xFF for x in b), lambda b: bytes(x ^ 0xFF for x in b))

    def tearDown(self):
        gdrive.TOKEN_PATH, gdrive.DIR, self.ss._backend = self.saved

    def _raw(self):
        with open(gdrive.TOKEN_PATH, 'rb') as f:
            return f.read()

    def test_old_plaintext_token_is_migrated(self):
        with open(gdrive.TOKEN_PATH, 'w', encoding='utf-8') as f:
            json.dump({'refresh_token': 'r-secret', 'email': 'a@b.c'}, f)
        self.assertEqual(gdrive.Auth._load_token(), ('r-secret', 'a@b.c'))
        raw = self._raw()
        self.assertTrue(raw.startswith(self.ss.MAGIC))
        self.assertNotIn(b'r-secret', raw)
        self.assertEqual(gdrive.Auth._load_token(), ('r-secret', 'a@b.c'))      # 新格式能读回来

    def test_new_token_is_encrypted_and_logout_removes_it(self):
        auth = gdrive.Auth.__new__(gdrive.Auth)
        auth._lock, auth._session = threading.Lock(), (lambda: None)
        auth.refresh_token, auth.email, auth._access, auth._expires = 'tok-2', 'x@y.z', None, 0
        auth._save_token()
        self.assertNotIn(b'tok-2', self._raw())
        self.assertEqual(gdrive.Auth._load_token(), ('tok-2', 'x@y.z'))
        auth.refresh_token = None                 # 不去谷歌那边撤销（离线）
        auth.logout()
        self.assertFalse(os.path.exists(gdrive.TOKEN_PATH))

    @unittest.skipUnless(os.name == 'nt', '旧的 Windows 令牌是 DPAPI 密文')
    def test_old_windows_dpapi_token_is_migrated(self):
        self.ss._backend = None
        with open(gdrive.TOKEN_PATH, 'wb') as f:
            f.write(self.ss.dpapi(json.dumps({'refresh_token': 'w-tok', 'email': ''}).encode(), True))
        self.assertEqual(gdrive.Auth._load_token(), ('w-tok', ''))
        self.assertTrue(self._raw().startswith(self.ss.MAGIC))
        self.assertEqual(gdrive.Auth._load_token(), ('w-tok', ''))


class PortableZipTest(unittest.TestCase):
    """免安装版 zip：程序文件夹里有个人数据（设置、登录、历史、日志……）就不生成"""

    def test_personal_files_are_found(self):
        sys.path.insert(0, os.path.join(ROOT, 'tools'))
        import make_portable_zip as mpz
        d = tempfile.mkdtemp(dir=_TMP)
        for rel in ('LinkDownloader.exe', '_internal/app/fonts/OFL.txt', '_internal/certifi/cacert.pem', 'ffmpeg/ffmpeg.exe'):
            os.makedirs(os.path.dirname(os.path.join(d, rel)) or d, exist_ok=True)
            open(os.path.join(d, rel), 'wb').close()
        self.assertEqual(mpz.find_personal(d), [])
        for rel in ('config.json', 'history.db', 'cookies/x.txt', 'logs/app.log'):
            os.makedirs(os.path.dirname(os.path.join(d, rel)) or d, exist_ok=True)
            open(os.path.join(d, rel), 'wb').close()
        found = {h.rstrip('\\/') for h in mpz.find_personal(d)}
        self.assertEqual(found, {'config.json', 'history.db', 'cookies', 'logs'})


@unittest.skipUnless(os.name == 'nt', '只有 Windows 电脑版用')
class BackgroundPriorityTest(unittest.TestCase):
    """干重活的子进程用「低于正常」优先级（1-11）"""

    def test_flags(self):
        from app import proc_job
        self.assertEqual(proc_job._program([r'C:\a b\FFmpeg.EXE', '-i', 'x']), 'ffmpeg')
        self.assertEqual(proc_job._program('"C:/a b/ffprobe.exe" -v error'), 'ffprobe')
        self.assertEqual(proc_job._program(['D:/x/pan-engine.exe', '-data']), 'pan-engine')
        self.assertEqual(proc_job._program(None), '')
        no_window = 0x08000000
        self.assertEqual(proc_job.background_flags(['ffmpeg', '-i'], no_window), no_window | 0x4000)
        self.assertEqual(proc_job.background_flags(['ffmpeg'], 0x20), 0x20)          # 调用方自己指定了优先级：不动
        self.assertEqual(proc_job.background_flags(['msedge.exe', '--x'], 0), 0)      # 内置浏览器、Deno 等不改
        self.assertEqual(proc_job.background_flags(['deno', 'run'], 0), 0)
