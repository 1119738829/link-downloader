"""损坏文件、B站翻页、引擎管道和云盘传输的边界情况。全部使用临时文件或内存替身。"""
import importlib.util
import io
import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import bili_lists, config, gdrive, task_store
from testkit import BRIDGE, needs
from . import _TMP


class SavedFileTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=_TMP)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.neighbors = [root / '另一个任务.part', root / '我的视频.mp4', root / 'tasks.json.broken-older']
        for p in self.neighbors:
            p.write_bytes(p.name.encode())
        self.settings, self.tasks = root / 'config.json', root / 'tasks.json'
        self.enterContext(patch.object(config, 'CONFIG_PATH', str(self.settings)))
        self.enterContext(patch.object(task_store, 'PATH', str(self.tasks)))

    def tearDown(self):
        for p in self.neighbors:
            self.assertEqual(p.read_bytes(), p.name.encode())

    def assert_original_kept(self, path, data):
        self.assertEqual(path.read_bytes(), data)
        self.assertIn(data, [f.read_bytes() for f in path.parent.glob(path.name + '.broken-*')])

    def test_bad_encoding_truncation_and_wrong_container(self):
        for path, wrong_type in [(self.settings, b'[]'), (self.tasks, b'{}')]:
            for raw in [b'\xff', b'{"x":', wrong_type]:
                with self.subTest(path=path.name, raw=raw):
                    path.write_bytes(raw)
                    if path == self.settings:
                        self.assertEqual(config.Settings.load().theme, config.Settings().theme)
                    else:
                        self.assertEqual(task_store.load(), [])
                    self.assert_original_kept(path, raw)

    def test_keep_valid_setting_with_wrong_types(self):
        data = b'{"theme":"dark","max_concurrent":true,"core_channel":"bad","extra":[]}'
        self.settings.write_bytes(data)
        settings = config.Settings.load()
        self.assertEqual(settings.theme, 'dark')
        self.assertEqual(settings.core_channel, config.Settings().core_channel)
        self.assertEqual(settings.max_concurrent, config.Settings().max_concurrent)
        self.assert_original_kept(self.settings, data)

    def test_good_tasks_survive_bad_neighbor(self):
        def task(name):
            return {'video': {'url': 'video', 'info': {}, 'title': name, 'platform': '', 'uploader': ''},
                    'option': {'kind': 'video', 'tag': '', 'label': 'HD', 'format': '1'},
                    'out_dir': str(self.tasks.parent)}
        raw = json.dumps([task('first'), None, dict(task('invalid'), pick=[False]), task('last')]).encode()
        self.tasks.write_bytes(raw)
        loaded = task_store.load()
        self.assertEqual([t.video.title for t in loaded], ['first', 'last'])
        self.assert_original_kept(self.tasks, raw)


class BiliPageTest(unittest.TestCase):
    def test_first_page_blocked_uses_other_api_and_limits(self):
        page = {'archives': [{'bvid': 'a'}, {'title': 'no id'}, {'bvid': 'b'}], 'page': {'total': 6}}
        with patch.object(bili_lists, '_get', side_effect=[bili_lists.ListError('blocked'), page]) as get:
            rows = bili_lists.load({'kind': '投稿视频', 'mid': 1}, s=object(), limit=1)
        self.assertEqual([v['id'] for v in rows], ['a'])
        self.assertEqual(get.call_args.args[1], '/x/series/recArchivesByKeywords')

    def test_later_page_error_does_not_restart_list(self):
        page = {'list': {'vlist': [{'bvid': 'a'}]}, 'page': {'count': 3}}
        with patch.object(bili_lists, '_get', side_effect=[page, bili_lists.ListError('page 2')]) as get:
            with self.assertRaisesRegex(bili_lists.ListError, 'page 2'):
                bili_lists.load({'kind': '投稿视频', 'mid': 1}, s=object())
        self.assertEqual([c.args[2]['pn'] for c in get.call_args_list], [1, 2])

    def test_stop_between_pages(self):
        page = {'archives': [{'bvid': 'x', 'duration': 10}], 'page': {'total': 4}}
        with patch.object(bili_lists, '_get', side_effect=[page]) as get:
            rows = bili_lists.load({'kind': '合集', 'sid': 2}, s=object(), should_stop=lambda: get.called)
        self.assertEqual([v['duration'] for v in rows], [10])


@needs('PySide6')
class EnginePipeTest(unittest.TestCase):
    def setUp(self):
        from app.pan import Engine
        self.engine = e = Engine()
        e._stopping = True
        e.proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(), poll=lambda: 0)
        e._outgoing = queue.Queue()

    def test_garbage_and_eof_wake_waiters_but_keep_good_response(self):
        e = self.engine
        e.proc.stdout = io.BytesIO(b'bad\n[]\n{"id":true,"error":"bad"}\n{"id":1,"result":42}\n')
        first, second = (threading.Event(), {}), (threading.Event(), {})
        e._waiters.update({1: first, 2: second})
        outgoing = e._outgoing
        e._read_stdout(e.proc)
        self.assertEqual(first[1], {'id': 1, 'result': 42})
        self.assertIn('error', second[1])
        self.assertTrue(first[0].is_set() and second[0].is_set())
        self.assertIsNone(outgoing.get_nowait())
        self.assertIsNone(e._outgoing)

    def test_stale_pipe_cannot_answer_or_disconnect_new_one(self):
        e = self.engine
        old = SimpleNamespace(stdout=io.BytesIO(b'{"id":1,"result":42}\n'))
        e._waiters[1] = (threading.Event(), {})
        current = e._outgoing
        e._read_stdout(old)
        self.assertIs(e._outgoing, current)
        self.assertEqual(e._waiters[1][1], {})
        self.assertFalse(e._waiters[1][0].is_set())

    def test_expired_call_never_written(self):
        e = self.engine
        e.proc.poll = lambda: None
        q = e._outgoing
        q.put(({'id': 1, 'method': 'pause'}, -1))
        live = {'id': 2, 'method': 'list', 'params': {'name': '文件'}}
        q.put((live, float('inf')))
        q.put(None)
        e._write_stdin(e.proc, q)
        self.assertEqual(e.proc.stdin.getvalue().count(b'\n'), 1)
        self.assertEqual(json.loads(e.proc.stdin.getvalue()), live)


class UploadBoundaryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=_TMP)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.source = root / 'test.mp4'
        self.originals = {self.source: b'abcdefgh', root / 'test.srt': b'personal',
                          root / 'other.mp4': b'separate task'}
        for p, b in self.originals.items():
            p.write_bytes(b)
        self.drive = object.__new__(gdrive.Drive)
        self.session = Mock()
        self.drive.session = lambda: self.session

    def tearDown(self):
        for p, data in self.originals.items():
            self.assertEqual(p.read_bytes(), data)

    def test_resume_requeries_after_interruption(self):
        sent = []
        responses = iter([(308, 'bytes=0-1'), (503, ''), (308, 'bytes=0-4'), (201, '')])

        def put(url, headers, timeout, data=None):
            sent.append((headers['Content-Range'], data.read() if data is not None else None))
            status, received = next(responses)
            return SimpleNamespace(status_code=status, headers={'Range': received}, json=lambda: {'id': 'uploaded'})
        self.session.put.side_effect = put
        with patch.object(gdrive.time, 'sleep'):
            self.assertEqual(self.drive.upload(self.source, 'fake'), 'uploaded')
        self.assertEqual(sent, [('bytes */8', None), ('bytes 2-7/8', b'cdefgh'),
                                ('bytes */8', None), ('bytes 5-7/8', b'fgh')])

    def test_cancel_while_streaming_and_expired_session(self):
        stopped = False

        def put(url, headers, timeout, data=None):
            nonlocal stopped
            if data is None:
                return SimpleNamespace(status_code=308, headers={})
            self.assertEqual(data.read(2), b'ab')
            stopped = True
            data.read(2)
            self.fail('取消后仍读了下一段')
        self.session.put.side_effect = put
        with self.assertRaises(InterruptedError):
            self.drive.upload(self.source, 'fake', cancelled=lambda: stopped)
        self.session.put.side_effect = [SimpleNamespace(status_code=410)]
        with self.assertRaises(gdrive.DriveError) as ctx:
            self.drive.upload(self.source, 'fake')
        self.assertEqual(ctx.exception.status, 404)

    def bridge(self):
        spec = importlib.util.spec_from_file_location('fixture_cloud', Path(BRIDGE) / 'cloud_bridge.py')
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        bridge._uploader = Mock()
        return bridge

    def test_phone_upload_only_recorded_and_keep_local(self):
        bridge = self.bridge()
        identity = list(gdrive._identity(str(self.source)))
        bridge._uploader.add_many.return_value = ['one']
        for cache in (False, True):
            data = [{'path': str(self.source), 'identity': json.dumps(identity), 'cache': cache},
                    {'path': str(self.source.with_suffix('.srt')), 'identity': [1]}]
            self.assertEqual(bridge.add_video(json.dumps(data), 'site', 100, 'title', 'g', True, 'owner'), 1)
            args, kwargs = bridge._uploader.add_many.call_args
            self.assertEqual(kwargs['owner'], 'owner')
            self.assertEqual(args[0], [(str(self.source), gdrive.video_folder('site', 100), identity, not cache)])

    def test_phone_retry_only_current_account_failed_jobs(self):
        bridge = self.bridge()
        bridge._drive = SimpleNamespace(auth=object())
        uploader = bridge._uploader
        uploader.group_jobs.return_value = [{'id': num, 'account': who, 'state': state}
                                            for num, who, state in [(1, 'a', 'failed'), (2, 'b', 'failed'), (3, 'a', 'done')]]
        with patch.object(gdrive, 'account_key', return_value='a'):
            bridge.retry('group', 'b')
            uploader.retry.assert_not_called()
            bridge.retry('group', 'a')
            uploader.retry.assert_called_once_with(1)
