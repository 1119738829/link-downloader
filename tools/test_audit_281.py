"""2.8.1 的代码审计（2026-12-13）找到的毛病，每条一个用例：只用编出来的数据、假的请求，不联网、不碰真实账号。

运行：.venv\\Scripts\\python.exe -X utf8 tools\\test_audit_281.py
      … --memory     连着解析 300 个视频，手机版的内存里还留着多少（A2，9B-13）
      … --volume     一次往云盘队列加很多文件，一共写了多少条（9F-12）

名字里的 D1、C1 是审计报告的编号，@known_bug 里的 9F-01 是任务书的编号：写着它的就是还没修的，修好一条去掉一条。
引擎的那一条（G1）在 pan/internal/queue/audit_test.go。一共 16 条，2.9.0 发布前要全部去掉标记。"""
import contextlib
import gc
import io
import json
import os
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from testkit import BRIDGE, known_bug, needs, sandbox

_TMP = sandbox()
from app import bili_lists, config, core, fastdl, gdrive, logsafe, secure_store, task_store  # noqa: E402

sys.path.insert(0, BRIDGE)
import android_bridge as bridge  # noqa: E402

bridge._core = core


# ---------------------------------------------------------------- 编出来的数据

def phone_card(video_id, height, size=0):
    """手机版解析一个视频的结果（只有一种清晰度）。size：简介有多少字"""
    info = {'extractor_key': 'demo', 'id': str(video_id), 'title': 't', 'description': 'a' * size,
            'formats': [{'url': 'https://example.invalid/demo', 'vcodec': 'avc1', 'acodec': 'mp4a', 'width': height * 16 // 9,
                         'height': height, 'format_id': str(height), 'ext': 'mp4', 'protocol': 'https'}]}
    return bridge._video_result(info, 'https://example.invalid/demo', None, core._Logger(), False)


def pc_task(folder):
    """电脑版的一个下载任务：「Ep」，清晰度「HD」"""
    opt = core.QualityOption('HD', 'HD', '137', 'video', streams=[('137', 8)])
    video = core.ParsedVideo('https://example.invalid/1', {}, 'Ep', 'demo', 1, 'demo', [opt])
    return core.DownloadTask(video, opt, str(folder))


def manager(on_update=lambda task: None):
    return core.DownloadManager(config.Settings, on_update, lambda *a: None)


class Case(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=_TMP))

    def put(self, name, data=b'demo'):
        p = self.d / name
        p.write_bytes(data)
        return p

    def swap(self, target, **new):
        """换掉 target 里的几个名字，测完自动换回来"""
        p = mock.patch.multiple(target, **new)
        p.start()
        self.addCleanup(p.stop)

    def own_store(self):
        """任务文件写到这条测试自己的文件夹里"""
        self.swap(task_store, PATH=str(self.d / 'tasks.json'))


# ---------------------------------------------------------------- 文件和数据是谁的

class OwnershipTest(Case):
    @known_bug('9F-01', r'^Lists differ: \[\] != ')
    def test_D1_cancel(self):
        """取消一个任务：只删它自己的临时文件，名字开头一样的别的任务、已经下好的成品都留着"""
        t = pc_task(self.d)
        t._expected_name = str(self.d / 'Ep [HD].mp4')
        t.status = core.PAUSED
        keep = sorted(['Ep [HD] 2.mp4.part', 'Ep [HD].final.mp4', 'Ep [HD] 2.mp4.part.vdstate'])
        for name in keep:
            self.put(name, b'other')
        manager().cancel(t)
        self.assertEqual(sorted(p.name for p in self.d.iterdir()), keep)

    @known_bug('9F-03', r"^b'AAAABBBB' != b'BBBBBBBB'")
    def test_D2_resume_identity(self):
        """接着下的时候，服务器上已经换成了另一份一样长的内容：不能把两份拼在一起"""
        p = self.put('demo.part', b'AAAA....')
        state = self.d / 'demo.part.vdstate'
        state.write_text(json.dumps({'total': 8, 'segments': [[0, 8, 4]]}))
        body = b'BBBBBBBB'

        def serve(url, headers):
            a, b = headers['Range'].split('=')[1].split('-')
            a, b = int(a), int(b or len(body) - 1)
            r = io.BytesIO(body[a:b + 1])
            r.status = 206
            r.headers = {'Content-Range': f'bytes {a}-{b}/8', 'Content-Type': 'video/mp4', 'Content-Length': str(b + 1 - a), 'ETag': '"new"'}
            return r

        dl = fastdl.FastDownloader(['https://example.invalid/new'], {}, str(p), serve, connections=1, state_path=str(state))
        dl.run()
        self.assertEqual(p.read_bytes(), body, f'done={dl.done} fetched={dl.fetched}')

    @needs('PySide6')
    @known_bug('9F-04', r"^Lists differ: \[\('personal\.txt', False\), \('photo_01\.jpg', False\), \('unselected_02\.jpg', False\)\] != ")
    def test_C1_gallery(self):
        """图文帖只选了一张：云盘只收到这一张，同一个文件夹里没选的图、用户自己放的文件都不传"""
        from app.cloud_ui import CloudMixin
        for name in ('photo_01.jpg', 'personal.txt', 'unselected_02.jpg'):
            self.put(name)
        queued = []
        win = SimpleNamespace(cloud_ready=True, _cloud_announced=set(), settings=SimpleNamespace(cloud_keep_local=False),
                              cloud=SimpleNamespace(add=lambda p, *a: queued.append((Path(p).name, a[-1])) or True))
        CloudMixin._cloud_add(win, CloudMixin._with_sidecars(str(self.d)), lambda p: [], 'demo', 'task:1')
        self.assertEqual(queued, [('photo_01.jpg', False)])

    def own_queue(self):
        """上传队列、「已上传」的记录写到这条测试自己的文件夹里"""
        self.swap(gdrive, QUEUE_PATH=str(self.d / 'jobs.json'), UPLOADED_PATH=str(self.d / 'done.json'))

    @known_bug('9F-05', r"^Lists differ: \['B'\] != \[\]")
    def test_C2_account(self):
        """账号 A 排队的文件，换成账号 B 以后不能传进 B 的云盘"""
        p = self.put('upload.bin', b'AAAA')
        sent = []
        drive = SimpleNamespace(auth=SimpleNamespace(email='A', logged_in=True), ensure_folder=lambda f: 'folder',
                                find_same=lambda *a, **k: None, start_upload=lambda *a: 'session',
                                upload=lambda *a, **k: sent.append(drive.auth.email) or 'id')
        self.own_queue()
        job = gdrive.Uploader(drive, workers=0).add(str(p), ['demo'])
        drive.auth.email = 'B'
        up = gdrive.Uploader(drive, workers=0)          # 重开软件：从文件里读回排队的
        if job['id'] in up.jobs:
            up._run(up.jobs[job['id']])
        self.assertEqual(sent, [])

    @known_bug('9F-06', r"^Tuples differ: \(\[b'BBBB'\], True\) != ")
    def test_C3_replaced(self):
        """传的时候，同一个位置换成了另一个文件：新文件不能算「已上传」，也不能进回收站"""
        p = self.put('upload.bin', b'AAAA')
        recycled = []

        def finish(*a, **k):
            p.write_bytes(b'BBBB')
            return 'id-for-A'

        drive = SimpleNamespace(ensure_folder=lambda f: 'folder', find_same=lambda *a, **k: None,
                                start_upload=lambda *a: 'session', upload=finish)
        self.own_queue()
        self.swap(gdrive, to_recycle_bin=lambda path: recycled.append(Path(path).read_bytes()))
        up = gdrive.Uploader(drive, workers=0)
        up._run(up.add(str(p), ['demo'], keep_local=False))
        self.assertEqual((recycled, bool(up.uploaded_info(str(p)))), ([], False))

    @known_bug('9F-07', r'^False is not true : 重开软件以后')
    def test_R2_recovery(self):
        """开着「云盘」时加的任务，没下完就重开软件：下完还要传"""
        t = pc_task(self.d)
        t.cloud = True
        self.own_store()
        task_store.save([t])
        again, = task_store.load()
        self.assertTrue(getattr(again, 'cloud', False), '重开软件以后，这个任务忘了要传云盘')

    @known_bug('9F-08', r"^'360p' != '1080p'")
    def test_A1_queued_choice(self):
        """手机：排队时选的是 1080p，中间同一个视频又解析了一次，下的还得是 1080p"""
        old = phone_card(1, 1080)
        phone_card(1, 360)
        f = self.put('demo.mp4')
        self.swap(bridge, _download_option=lambda *a, **k: ([str(f)], []))
        got = json.loads(bridge.download(old['key'], 0, str(self.d), SimpleNamespace(), False))
        self.assertEqual(got['tag'], old['options'][0]['tag'])

    @known_bug('9F-11', r"^Lists differ: \['test2', 'test3'\] != \[\]")
    def test_P1_snapshot(self):
        """没下完的任务存进文件：Cookie、认证头一个都不能留（套在图文里面的也算）"""
        t = pc_task(self.d)
        t.video.info = {'http_headers': {'Cookie': 'test1', 'Authorization': 'Bearer test2'},
                        'vd_gallery': [{'http_headers': {'Cookie': 'test3'}}]}
        self.own_store()
        task_store.save([t])
        saved = Path(task_store.PATH).read_text(encoding='utf-8')
        self.assertEqual([s for s in ('test1', 'test2', 'test3') if s in saved], [])

    @known_bug('9F-11', r"^Lists differ: \['example_value', 'private_fragment'\] != \[\]")
    def test_P2_feedback(self):
        """日志打码：带前缀的 xx_token、网址 # 后面的部分也要打掉"""
        said = logsafe.redact('解析失败 https://example.invalid/a?token=dummy&hy_token=example_value#private_fragment')
        self.assertEqual([s for s in ('dummy', 'example_value', 'private_fragment') if s in said], [])

    @known_bug('9F-11', r'^True is not false : 明文的 Cookie 文件还在')
    def test_P3_import(self):
        """明文的 Cookie 文件加密导入以后删不掉：不能说「已经删了」"""
        txt = self.d / 'sample.txt'
        txt.write_text('.example.invalid\tTRUE\t/\tTRUE\t0\tsid\tsimulated\n')
        self.swap(core, COOKIE_DIR=str(self.d), imported_plain=[])
        self.swap(secure_store, save_cookies=mock.Mock())
        with mock.patch.object(secure_store.os, 'remove', side_effect=PermissionError('busy')):
            core._encrypt_plain_cookies()
            self.assertFalse(txt.exists() and txt.name in core.imported_plain, '明文的 Cookie 文件还在，却说已经删了')


# ---------------------------------------------------------------- 出了事兜得住

class StabilityTest(Case):
    @known_bug('9B-11', r"AttributeError.*ValueError.*TypeError")
    def test_R1_config(self):
        """设置文件写坏了一处：照样打得开（坏的那一项用默认值）"""
        self.swap(config, CONFIG_PATH=self.d / 'config.json')
        bad = {}
        for data in ([], {'connections': 'bad'}, {'extra': None}):
            config.CONFIG_PATH.write_text(json.dumps(data))
            try:
                config.Settings.load()
            except Exception as e:  # noqa: BLE001
                bad[json.dumps(data)] = repr(e)
        self.assertEqual(bad, {})

    @known_bug('9B-11', r'TypeError.*NoneType.* object is not iterable')
    def test_R1_tasks(self):
        """任务文件的内容是 null：当成没有任务，不能抛错"""
        self.own_store()
        Path(task_store.PATH).write_text('null')
        try:
            got = task_store.load()
        except Exception as e:  # noqa: BLE001
            got = repr(e)
        self.assertEqual(got, [])

    @known_bug('9B-07', r"^Tuples differ: \('running', 0\) != \('failed', 0\)")
    def test_R3_worker(self):
        """开始下载之前就出了错：任务要变成「失败」，不能一直「下载中」"""
        m = manager()
        m._running = 1
        t = pc_task(self.d)
        t.status, t._slot = core.RUNNING, True
        with mock.patch.object(core, 'yt', side_effect=RuntimeError('simulated initialization failure')):
            try:
                m._worker(t)
            except RuntimeError:
                pass
        self.assertEqual((t.status, m._running), (core.FAILED, 0))

    @known_bug('9B-06', r'^\d+ != \d+ : 没写成')
    def test_R4_write_failure(self):
        """任务文件没写成（磁盘满）：不能当成写过了，不然后面的也不再写"""
        self.own_store()
        before = task_store._written
        with mock.patch.object(task_store.os, 'replace', side_effect=OSError('simulated full disk')), self.assertRaises(OSError):
            task_store.save([pc_task(self.d)])
        self.assertEqual(task_store._written, before, '没写成，却记成已经写过了')

    @known_bug('9E', r'^Lists differ: \[2, 5, 8\] != \[2, 5\]')
    def test_B1_backoff(self):
        """B站 一直说「请求太频繁」：最后一次失败以后不用再白等"""
        session = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(status_code=412))
        with mock.patch.object(bili_lists.time, 'sleep') as sleep, self.assertRaises(bili_lists.ListError):
            bili_lists._get(session, '/demo', {})
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2, 5])


# ---------------------------------------------------------------- 标记自己

class KnownBugTest(unittest.TestCase):
    """@known_bug 只放过「还是那个毛病」：修好了、不过的样子变了、测试自己出错，都要报出来"""

    def run_one(self, body):
        class T(unittest.TestCase):
            @known_bug('9X-00', '^1 != 2')
            def test(self):
                body(self)
        r = unittest.TestResult()
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            T('test').run(r)
        return r.wasSuccessful(), len(r.expectedFailures), len(r.unexpectedSuccesses), len(r.skipped), said.getvalue()

    def test_still_there(self):
        self.assertEqual(self.run_one(lambda t: t.assertEqual(1, 2)), (True, 1, 0, 0, ''))

    def test_fixed(self):
        ok, _, surprise, _, said = self.run_one(lambda t: None)
        self.assertEqual((ok, surprise), (False, 1))
        self.assertIn('已经好了：去掉 @known_bug', said)

    def test_fails_for_another_reason(self):
        ok, _, surprise, _, said = self.run_one(lambda t: t.assertEqual(3, 4))
        self.assertEqual((ok, surprise), (False, 1))
        self.assertIn('AssertionError: 3 != 4', said)

    def test_broken_test(self):
        """代码改了名字，测试自己跑不起来"""
        ok, _, surprise, _, said = self.run_one(lambda t: core.no_such_name)
        self.assertEqual((ok, surprise), (False, 1))
        self.assertIn('no_such_name', said)

    def test_skip(self):
        self.assertEqual(self.run_one(lambda t: t.skipTest('没装')), (True, 0, 0, 1, ''))


# ---------------------------------------------------------------- 两个量一量的实验（不是测试）

def measure_memory():
    phone_card(1, 720)
    tracemalloc.start()
    for i in range(2, 302):
        phone_card(i, 720, 65536)
    gc.collect()
    print(f'留着 {len(bridge._infos)} 个解析结果，{tracemalloc.get_traced_memory()[0] / 1e6:.0f} MB')


def measure_volume():
    for n in (100, 500, 1000):
        sizes = []
        up = gdrive.Uploader(None, workers=0)
        with mock.patch.multiple(gdrive, _save_json=lambda path, items: sizes.append(len(items))), \
                mock.patch.object(gdrive.os.path, 'getsize', return_value=1):
            for i in range(n):
                up.add(os.path.join(_TMP, f'{i}.bin'), ['demo'])
        print(f'加 {n} 个文件：存盘 {len(sizes)} 次，一共写了 {sum(sizes)} 条')


if __name__ == '__main__':
    if sys.argv[1:] == ['--memory']:
        measure_memory()
    elif sys.argv[1:] == ['--volume']:
        measure_volume()
    else:
        unittest.main()
