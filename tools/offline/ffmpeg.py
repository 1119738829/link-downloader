"""直播、ffmpeg 下载和杜比视界合并。"""
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from testkit import PROGRAMS, needs, needs_program
from app import core, ffdl, task_store
from .support import _Server, core_settings
from . import _TMP


class MergeQueueTest(unittest.TestCase):
    def setUp(self):
        self.settings = core_settings()
        self.settings.max_concurrent = 3
        self.manager = core.DownloadManager(lambda: self.settings, lambda t: None, lambda *a: None)
        self.go = threading.Event()
        self.release = threading.Event()
        self.tasks = []
        self.started = []
        self.entered = []
        for _ in range(7):
            opt = core.QualityOption('视频', 'HD', 'v+a', 'video', streams=[('v', 16), ('a', 8)])
            vid = core.ParsedVideo(url='u', info={'id': 'one'}, title='x', platform='test',
                                   duration=None, uploader='', options=[opt])
            self.tasks.append(core.DownloadTask(vid, opt, _TMP))
            self.started.append(threading.Event())
            self.entered.append(threading.Event())

    def tearDown(self):
        self.go.set()
        self.release.set()
        for t in self.manager.tasks:
            for _ in range(200):
                if t.status != core.QUEUED and t._settled.wait(0.02):
                    break
                time.sleep(0.01)
            self.assertTrue(t._settled.is_set())
            self.assertNotEqual(t.status, core.QUEUED)
        self.assertEqual(self.manager._running, 0)

    def run_queue(self, n, work):
        def download(t):
            i = self.tasks.index(t)
            self.started[i].set()
            self.go.wait(5)
            work(i, t)
            if t._stop:
                self.manager._stopped(t)
            else:
                t.status = core.DONE
        self.manager._download = download
        for task in self.tasks[:n]:
            self.manager.add(task)
        self.go.set()

    def merge(self, t):
        self.manager._on_postprocess(t, {'status': 'started', 'postprocessor': 'Merger'})

    def test_three_local_merges_allow_three_more_downloads(self):
        def work(i, t):
            if i < 3:
                self.merge(t)
                self.merge(t)  # 重复通知不能重复归还
                self.entered[i].set()
            self.release.wait(6)
        self.run_queue(7, work)
        self.assertTrue(all(e.wait(2) for e in self.entered[:3]))
        self.assertTrue(self.started[5].wait(2), '三项在合并时，后面三项没有补满')
        self.assertEqual((self.manager._running, self.manager.running_count()), (3, 6))
        self.assertFalse(self.started[6].is_set())
        self.assertFalse(self.manager.remove(self.tasks[0]))

    def test_merge_backlog_bounded(self):
        self.settings.max_concurrent = 1
        def work(i, t):
            self.merge(t)
            self.entered[i].set()
            self.release.wait(6)
        self.run_queue(4, work)
        self.assertTrue(self.entered[0].wait(2))
        self.assertTrue(self.started[1].wait(2))
        self.assertFalse(self.entered[1].wait(0.15))
        self.assertFalse(self.started[2].is_set())

    def test_stream_finished_and_early_postprocessors_keep_slot(self):
        self.settings.max_concurrent = 1
        def work(i, t):
            self.manager._on_progress(t, {'status': 'finished', 'info_dict': {'format_id': 'v'}})
            for pp in ('ThumbnailsConvertor', 'MoveFiles', 'Unknown'):
                self.manager._on_postprocess(t, {'status': 'started', 'postprocessor': pp})
            self.entered[i].set()
            self.release.wait(6)
        self.run_queue(2, work)
        self.assertTrue(self.entered[0].wait(2))
        self.assertFalse(self.started[1].wait(0.15))
        self.assertEqual(self.manager._running, 1)

    def test_subtitles_wait_and_take_priority(self):
        self.settings.max_concurrent = 1
        extra = threading.Event()
        ready = threading.Event()
        order = []
        def work(i, t):
            if i == 0:
                self.merge(t)
                ready.set()
                t.filepath = os.path.join(_TMP, 'queue-extra.mp4')
                t.save_subs = True
                self.manager._download_extras(t, None)
            elif i == 1:
                self.release.wait(5)
            else:
                order.append('next')
        self.settings.save_subs = True
        fake = mock.MagicMock()
        def fetch(*a, **kw):
            order.append('subs')
            extra.set()
            return {}
        fake.__enter__.return_value.process_ie_result.side_effect = fetch
        with mock.patch.object(core, 'pick_subtitles', return_value=(['zh'], [])), \
                mock.patch.object(core, 'base_options', return_value={}), mock.patch.object(core, 'new_ydl', return_value=fake), \
                mock.patch.object(core, 'fix_hls_subs', return_value={}):
            self.run_queue(3, work)
            self.assertTrue(self.started[1].wait(2))
            self.assertTrue(ready.wait(2))
            self.assertFalse(extra.wait(0.15))
            self.release.set()
            self.assertTrue(extra.wait(2))
            self.assertTrue(self.started[2].wait(2))
            self.assertTrue(self.tasks[2]._settled.wait(2))
            self.assertTrue(self.tasks[0]._settled.wait(2))
        self.assertEqual(order, ['subs', 'next'])
        self.assertEqual(self.tasks[0].status, core.DONE)

    def test_cancel_returning_worker_and_failure_do_not_leak_slots(self):
        self.settings.max_concurrent = 1
        waiting = threading.Event()
        self.manager.on_update = lambda t: waiting.set() if t.stage == '等待下载' else None
        def work(i, t):
            if i == 0:
                self.merge(t)
                if not self.manager._network_again(t):
                    self.entered[i].set()
            elif i == 1:
                self.release.wait(5)
                self.merge(t)
                raise RuntimeError('合并失败')
        self.run_queue(3, work)
        self.assertTrue(waiting.wait(2))
        self.manager.cancel(self.tasks[0])
        self.assertTrue(self.entered[0].wait(2))
        self.assertTrue(self.tasks[0]._settled.wait(2))
        self.assertEqual(self.tasks[0].status, core.CANCELED)
        self.assertFalse(self.started[2].is_set())
        self.release.set()
        self.assertTrue(self.started[2].wait(2))
        self.assertTrue(self.tasks[1]._settled.wait(2))
        self.assertEqual(self.tasks[1].status, core.FAILED)

    def test_change_limit_wakes_waiting_merge(self):
        self.settings.max_concurrent = 1
        waiting = threading.Event()
        self.manager.on_update = lambda t: waiting.set() if t.stage == '等待合并' else None
        def work(i, t):
            if i < 2:
                self.merge(t)
                self.entered[i].set()
            self.release.wait(5)
        self.run_queue(5, work)
        self.assertTrue(waiting.wait(2))
        self.assertFalse(self.entered[1].is_set())
        self.settings.max_concurrent = 2
        self.manager._schedule()
        self.assertTrue(self.entered[1].wait(2))
        self.assertTrue(self.started[3].wait(2))
        self.assertEqual(self.manager._running, 2)
        self.assertFalse(self.started[4].is_set())


class LiveTest(unittest.TestCase):
    """直播：清晰度按档位列出来（GitHub #25），录的时候文件名不重复、不和别的下载抢名额"""
    @staticmethod
    def info(**kw):
        def f(name, note, q, proto='https', codec='avc'):
            return {'format_id': name, 'format_note': note, 'quality': q, 'ext': 'flv' if proto == 'https' else 'mp4',
                    'url': 'http://x/' + name, 'protocol': proto, 'vcodec': codec}
        return core.tidy_live({
            'id': '1', 'title': '某某的直播 2026-12-12 04:27', 'is_live': True, 'extractor_key': 'BiliLive', 'extractor': 'BiliLive',
            'webpage_url': 'https://live.bilibili.com/1',
            'formats': [f('blue-1', '蓝光', 3), f('source-0', '原画', 4, codec='hevc'), f('source-4', '原画', 4), f('4K-1', '4K', 5),
                        f('high-1', '超清', 2), f('high-2', '超清', 2, 'm3u8_native')], **kw})

    def test_qualities(self):
        info = self.info()
        o = core.build_options(info)
        self.assertEqual([x.label for x in o if x.kind == 'video'], ['4K · H.264', '原画 · H.264', '蓝光 · H.264', '超清 · H.264'])
        self.assertEqual([x.format for x in o if x.kind == 'video'][1], 'source-4')        # 兼容优先：不选 H.265 那个
        self.assertEqual(core.short_summary(info, o), '正在直播 · 最高 4K')
        self.assertEqual(core.platform_name(info), 'B站')

    def test_tidy(self):
        info = self.info()
        self.assertEqual((info['title'], info['vd_title']), ('某某的直播',) * 2)
        self.assertEqual({f['ext'] for f in info['formats']}, {'ts'})
        # 不是直播的不动
        video = {'title': '第 1 天 2026-12-12 04:27', 'formats': [{'ext': 'mp4', 'vcodec': 'avc1'}]}
        self.assertEqual(core.tidy_live(dict(video)), video)

    def task(self, info):
        o = core.build_options(info)
        return core.DownloadTask(core.ParsedVideo(url='u', info=info, title=info['title'], platform='B站', duration=None,
                                                  uploader='', options=o), o[0], _TMP)

    @needs('yt_dlp')
    def test_file_name(self):
        s = core_settings()
        for title in ('某某的直播', '很长的标题' * 30):      # 标题长的时候 yt-dlp 加在后面的时间会被截掉，两次录的就重名了
            info = self.info()
            info.update(title=title + ' 2026-12-12 04:27', vd_title=title)
            for s.filename_template in ('title_quality', 'title', 'title_id', 'uploader_title'):
                tmpl = core.DownloadManager._outtmpl(self.task(info), s)
                with core.new_ydl({**core.base_options(s, core._Logger()), 'outtmpl': {'default': tmpl}}) as ydl:
                    name = os.path.basename(ydl.prepare_filename({**info, 'ext': 'ts'}))
                self.assertRegex(name, r'[^\d] \d{4}-\d\d-\d\d \d\d_\d\d_\d\d( \[.+\])?\.ts$')
                self.assertEqual(len(re.findall(r'\d{4}-\d\d-\d\d', name)), 1, name)

    def test_does_not_wait_for_a_slot(self):
        s = core_settings()
        s.max_concurrent = 1
        go = threading.Event()
        m = core.DownloadManager(lambda: s, lambda t: None, lambda *a: None)
        m._download = lambda t: (go.wait(5), setattr(t, 'status', core.DONE))
        video = {'id': '2', 'title': 'v', 'formats': [{'format_id': '1', 'ext': 'mp4', 'vcodec': 'avc1', 'height': 720, 'url': 'http://x'}]}
        a, b, live = self.task(dict(video)), self.task(dict(video)), self.task(self.info())
        for t in (a, b, live):
            m.add(t)
        self.assertEqual([t.status for t in (a, b, live)], [core.RUNNING, core.QUEUED, core.RUNNING])
        go.set()
        for _ in range(100):
            if b.status == core.DONE and m._running == 0:
                break
            time.sleep(0.05)
        self.assertEqual((b.status, m._running), (core.DONE, 0))

    def test_slot_is_given_back(self):
        """录的中途重新解析、对方正好下播（is_live 没了）：「同时下载几个」的名额不能算错"""
        s = core_settings()
        m = core.DownloadManager(lambda: s, lambda t: None, lambda *a: None)
        m._download = lambda t: (t.video.info.update(is_live=False), setattr(t, 'status', core.DONE))
        live = self.task(self.info())
        with mock.patch.object(m, '_schedule', wraps=m._schedule) as again:
            m.add(live)
            for _ in range(100):
                if live.status == core.DONE and again.call_count > 1:
                    break
                time.sleep(0.05)
        self.assertEqual((live.status, m._running), (core.DONE, 0))

    @needs('yt_dlp')
    def test_convert_failed(self):
        """录好了、没能转成 MP4：存成 .ts，不算失败，也不算「已暂停」（对方断开的那一刻点了「结束录制」的也一样）；不要了的就删掉"""
        s = core_settings()
        for stop, want in ((None, (core.DONE, ['a.ts'])), ('finish', (core.DONE, ['a.ts'])), ('cancel', (core.CANCELED, ['a.mp4']))):
            t = self.task(self.info())
            t.out_dir = out = tempfile.mkdtemp(dir=_TMP)

            class Ydl:
                __enter__, __exit__ = lambda me: me, lambda me, *_a: False
                prepare_filename = staticmethod(lambda _i: os.path.join(out, 'a.ts'))

                @staticmethod
                def process_ie_result(*_a, **_k):
                    for name in ('a.ts', 'a.mp4'):
                        with open(os.path.join(out, name), 'wb') as f:
                            f.write(b'x')
                    t._stop = stop
                    raise core.yt().DownloadError('Conversion failed!')
            m = core.DownloadManager(lambda: s, lambda _t: None, lambda *a: None)
            with mock.patch.object(core, 'new_ydl', lambda *_a: Ydl()), mock.patch.object(core, 'site_cookies_fresh'), \
                    mock.patch.object(core, 'pick_fast_urls', lambda *_a: []):
                m._download(t)
            self.assertEqual((t.status, sorted(os.listdir(out))), want, stop)

    @needs('yt_dlp')
    def test_flv_address(self):
        """直播间网页里找到的 .flv 地址：服务器不说有多大的是直播，说了的是普通文件"""
        def handler(h, _n):
            whole = b'FLV' + bytes(4000)
            part = h.path == '/range.flv' and h.headers.get('Range')
            h.send_response(206 if part else 200)
            h.send_header('Content-Type', 'video/x-flv')
            if part:
                whole = whole[:2]
                h.send_header('Content-Range', 'bytes 0-1/4003')
            if h.path != '/live.flv':
                h.send_header('Content-Length', str(len(whole)))
            h.end_headers()
            h.wfile.write(whole)
            for _ in range(100 if h.path == '/live.flv' else 0):        # 一直有新内容，等对方断开
                time.sleep(0.05)
                h.wfile.write(whole)
        srv = _Server(handler)
        try:
            opts = core.base_options(core_settings(), core._Logger())
            got = {p: core.extract(opts, f'http://127.0.0.1:{srv.port}/{p}.flv') for p in ('live', 'range', 'file')}
        finally:
            srv.close()
        self.assertEqual({p: (bool(i.get('is_live')), i['formats'][0]['ext']) for p, i in got.items()},
                         {'live': (True, 'ts'), 'range': (False, 'flv'), 'file': (False, 'flv')})

    def test_not_saved_for_next_time(self):
        t = self.task(self.info())
        t.status = core.PAUSED
        self.assertEqual(task_store._snapshot([t]), [])             # 直播不能接着录：下次打开不恢复

    def test_hints(self):
        for raw, want in (('ERROR: [twitch:stream] x: The channel is not currently live', '现在没有在直播'),
                          ('ERROR: [youtube] x: This live event will begin in 3 hours.', '还没有开始播'),
                          ('ERROR: [youtube] x: Premieres in 2 hours', '还没有开始播'),
                          ('ERROR: [youtube] x: This live stream recording is not available.', '直播已经结束了')):
            self.assertTrue(core.friendly_error(Exception(raw))[0].startswith(want), raw)


@needs('yt_dlp')
class FfmpegDownloadTest(unittest.TestCase):
    """由 ffmpeg 下载的（片段、录直播）：要有进度，暂停、取消、结束录制马上生效。用一个假的 ffmpeg 代替"""
    FAKE = '''import sys, threading, time
mode = sys.argv[1]
quit = threading.Event()
threading.Thread(target=lambda: sys.stdin.read(1) == 'q' and quit.set(), daemon=True).start()
if mode == 'fail':
    print('[https @ 0] HTTP error 403 Forbidden', file=sys.stderr)
    sys.exit(1)
n = 0
while not quit.is_set() and not (mode == 'done' and n == 10):
    if mode != 'stall' or n < 3:
        n += 1
    print(f'total_size={n * 1000}\\nout_time_us={n * 1000000}\\nprogress=continue', flush=True)
    time.sleep(0.1)
'''

    def setUp(self):
        core.yt()
        ffdl.install()
        self.script = os.path.join(_TMP, 'fake_ffmpeg.py')
        with open(self.script, 'w', encoding='utf-8') as f:
            f.write(self.FAKE)
        p = mock.patch.object(ffdl, '_PROGRESS', [])        # 这几个参数是给真的 ffmpeg 的
        p.start()
        self.addCleanup(p.stop)
        self.seen = []

    def run_job(self, mode, info, stop=lambda: False, finish=None, stall=60):
        from yt_dlp.downloader import external
        test = self

        class FD:
            params = {'vd_should_stop': stop, 'vd_finish': finish}

            @staticmethod
            def undo_temp_name(name):
                return name.removesuffix('.part')

            @staticmethod
            def _hook_progress(d, _info):
                test.seen.append(d)
        ffdl._now.job = job = ffdl._Job(FD(), 'a.mp4.part', info)
        job.LIVE_STALL = stall
        try:
            with external.Popen([sys.executable, self.script, mode], stdin=subprocess.PIPE) as proc:
                try:
                    return proc.wait()
                except BaseException:
                    proc.kill()
                    raise
        finally:
            ffdl._now.job = None

    def test_section_progress(self):
        self.assertEqual(self.run_job('done', {'section_start': 100, 'section_end': 110}), 0)
        last = self.seen[-1]
        self.assertEqual(last['filename'], 'a.mp4')
        self.assertEqual(last['total_bytes_estimate'], 10000)        # 10 秒的片段、每秒 1000 字节
        self.assertGreater(last['downloaded_bytes'], self.seen[0]['downloaded_bytes'])
        self.assertTrue(any(d['speed'] and d['eta'] is not None for d in self.seen))

    def test_stops_at_once(self):
        t0 = time.monotonic()
        with self.assertRaises(core.yt().DownloadCancelled):
            self.run_job('forever', {'section_start': 0, 'section_end': 9999}, stop=lambda: time.monotonic() - t0 > 1)
        self.assertLess(time.monotonic() - t0, 4)

    def test_error_text(self):
        with self.assertRaises(core.yt().DownloadError) as e:
            self.run_job('fail', {'section_start': 0, 'section_end': 10})
        self.assertIn('HTTP Error 403: Forbidden', str(e.exception))        # 下载任务看到它会重新解析再试

    def test_live_finish_and_stall(self):
        t0 = time.monotonic()
        self.assertEqual(self.run_job('forever', {'is_live': True}, finish=lambda: time.monotonic() - t0 > 1), 0)
        self.assertGreater(self.seen[-1]['vd_seconds'], 2)
        t0 = time.monotonic()
        self.assertEqual(self.run_job('stall', {'is_live': True}, finish=lambda: False, stall=1), 0)       # 一直没有新数据：当成断了
        self.assertLess(time.monotonic() - t0, 6)


_FFMPEG = PROGRAMS['ffmpeg']


@needs('yt_dlp')
@needs_program('ffmpeg')
class DolbyVisionMergeTest(unittest.TestCase):
    """电脑版合并杜比视界：ffmpeg 默认会悄悄丢掉杜比视界标记（dvvC），存下来就只是普通 HDR"""

    @staticmethod
    def mark(data):
        """给普通 H.265 的 MP4 加上杜比视界标记（规格 8，能当 HLG 放）"""
        b = bytearray(data)
        boxes, at, end = [], 0, len(b)
        for name in (b'moov', b'trak', b'mdia', b'minf', b'stbl', b'stsd', b'hvc1'):
            while bytes(b[at + 4:at + 8]) != name:
                at += struct.unpack('>I', b[at:at + 4])[0]
                assert at < end
            end = at + struct.unpack('>I', b[at:at + 4])[0]
            boxes.append(at)
            at += 16 if name == b'stsd' else 8
        box = struct.pack('>I4s', 32, b'dvvC') + bytes([1, 0, 8 << 1, 4 << 3 | 0b101, 4 << 4]) + bytes(19)
        b[end:end] = box
        for i in boxes:
            b[i:i + 4] = struct.pack('>I', struct.unpack('>I', b[i:i + 4])[0] + len(box))
        return bytes(b)

    def setUp(self):
        core.yt()
        self.dir = tempfile.mkdtemp(prefix='vd-dv-', dir=_TMP)
        self.files = {}
        frag = ['-movflags', '+frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4']
        for name, args in (('v.mp4', ['testsrc2=size=160x90:rate=10', '-t', '4', '-pix_fmt', 'yuv420p10le', '-c:v', 'libx265',
                                      '-x265-params', 'log-level=error:keyint=10', '-tag:v', 'hvc1']),
                           ('a.m4a', ['sine=duration=4', '-c:a', 'aac'])):
            out = os.path.join(self.dir, name)
            subprocess.run([_FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', *args, *frag, out], check=True, stdin=subprocess.DEVNULL)
            with open(out, 'rb') as f:
                self.files[name] = f.read()
            os.remove(out)
        self.files['v.mp4'] = self.mark(self.files['v.mp4'])
        self.srv = _Server(self.serve)
        self.addCleanup(self.srv.close)

    def serve(self, h, _n):
        data = self.files[h.path.strip('/')]
        m = re.match(r'bytes=(\d+)-(\d*)', h.headers.get('Range') or '')
        a, z = (int(m[1]), min(int(m[2] or len(data)), len(data) - 1)) if m else (0, len(data) - 1)
        h.send_response(206 if m else 200)
        h.send_header('Accept-Ranges', 'bytes')
        h.send_header('Content-Length', str(z - a + 1))
        if m:
            h.send_header('Content-Range', f'bytes {a}-{z}/{len(data)}')
        h.end_headers()
        try:
            h.wfile.write(data[a:z + 1])
        except OSError:
            pass

    def download(self, section=None, precise=False, files=1):
        url = f'http://127.0.0.1:{self.srv.port}/'
        info = {'id': 'v1', 'title': '测试', 'webpage_url': url, 'extractor': 'generic', 'extractor_key': 'Generic', 'duration': 4,
                'formats': [{'format_id': 'a', 'url': url + 'a.m4a', 'ext': 'm4a', 'vcodec': 'none', 'acodec': 'mp4a.40.2'},
                            {'format_id': 'v', 'url': url + 'v.mp4', 'ext': 'mp4', 'vcodec': 'dvh1.08.01', 'acodec': 'none'}]}
        opt = core.QualityOption('杜比视界', '杜比视界', 'v+a', 'video', streams=[('v', 0), ('a', 0)])
        v = core.ParsedVideo(url=url, info=info, title='测试', platform='网页', duration=4, uploader='', options=[opt])
        t = core.DownloadTask(v, opt, self.dir)
        t.section, t.precise = section, precise
        mgr = core.DownloadManager(lambda: core_settings(), lambda t: None, lambda lv, m: None)
        mgr._download_extras = lambda t, lg: None
        mgr._download(t)
        self.assertEqual((t.status, t.error), (core.DONE, ''))
        self.assertEqual(len(os.listdir(self.dir)), files, os.listdir(self.dir))
        with open(t.filepath, 'rb') as f:
            return f.read()

    def test_merge_keeps_dolby_vision(self):
        from yt_dlp.postprocessor.ffmpeg import FFmpegMergerPP
        import shutil
        # 同盘保存只移动成品一次，不能额外复制整片。保留旁边的任务文件。
        neighbor = os.path.join(self.dir, '测试 [杜比视界].mp4.keep')
        with open(neighbor, 'wb') as f:
            f.write(b'other')
        merge = FFmpegMergerPP.run
        stamps = []

        def record(pp, info):
            result = merge(pp, info)
            stamps.append(os.stat(result[1]['filepath']).st_ino)
            return result

        with mock.patch.object(FFmpegMergerPP, 'run', record), mock.patch.object(shutil, 'copyfile', wraps=shutil.copyfile) as copy:
            self.assertIn(b'dvvC', self.download(files=2))
        copy.assert_not_called()
        output, = [p for p in os.listdir(self.dir) if p.endswith('.mp4')]
        self.assertEqual(stamps, [os.stat(os.path.join(self.dir, output)).st_ino])
        with open(neighbor, 'rb') as f:
            self.assertEqual(f.read(), b'other')

    def test_section_keeps_dolby_vision(self):
        self.assertIn(b'dvvC', self.download((1, 3)))

    def test_precise_section_is_another_file(self):
        # 同一段先下了快速剪的，再要一份精确剪的：是另一个文件，不能显示「已存在」了事
        self.assertNotEqual(self.download((1, 3)), self.download((1, 3), precise=True, files=2))
