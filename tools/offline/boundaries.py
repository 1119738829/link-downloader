"""损坏文件、B站翻页、引擎管道和云盘传输的边界情况。全部使用临时文件或内存替身。"""
import contextlib
import importlib.util
import io
import json
import os
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import bili_lists, config, gdrive, task_store
from testkit import BRIDGE, ROOT, needs
from . import _TMP


class LegacyStartupTest(unittest.TestCase):
    """启动和导入都在临时目录。不打开真实窗口、浏览器或旧版安装目录。"""
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir=_TMP)))
        self.data = self.home / 'VideoDownloader'
        self.pending = self.data / 'import_pending'
        self.current = self.data / 'config.json'
        self.legacy = self.home / '旧版'
        self.legacy.mkdir()
        self.before = b'{"theme":"light"}'
        self.after = b'{"theme":"dark"}'

    def child(self, code, *, expected=0):
        p = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], cwd=ROOT,
                           env=dict(os.environ, APPDATA=str(self.home)), timeout=30, capture_output=True)
        self.assertEqual(p.returncode, expected, p.stderr[-1200:])
        return p.stdout.decode('utf-8').strip()

    def launch(self, args=(), pre='', *, expected=0):
        return self.child(f"""
import os, runpy, sys
from types import SimpleNamespace
sys.frozen = True
sys.executable = {str(self.legacy / 'test.exe')!r}
sys.argv = ['main.py', *{args!r}]
def run(instance, **kwargs):
    from app.config import Settings
    print(Settings.load().theme)
sys.modules['app.gui'] = SimpleNamespace(run=run)
sys.modules['app.browser'] = SimpleNamespace(available=lambda: False, shutdown=lambda: None)
sys.modules['app.core'] = SimpleNamespace(preload=lambda: None, Parser=lambda *args: None, _js_runtimes=lambda: [])
from app import core_update
core_update.current_version = lambda: 'test'
{pre}
runpy.run_path('main.py', run_name='__main__')
""", expected=expected)

    def stage(self):
        self.pending.mkdir(parents=True)
        self.current.write_bytes(self.before)
        (self.pending / 'config.json').write_bytes(self.after)

    @staticmethod
    def old_db(db):
        db.execute('''create table downloads (
            id integer primary key, vkey text not null, title text, platform text, uploader text,
            url text, quality text, filepath text, size integer, ts real)''')

    def test_import_is_read_only_and_primary_migrates_once(self):
        (self.legacy / 'config.json').write_bytes(self.after)
        self.child(f"import sys; sys.frozen=True; sys.executable={str(self.legacy / 'test.exe')!r}; "
                   "from app.single_instance import default_name; default_name()")
        self.assertFalse(self.data.exists())
        self.assertEqual(self.launch(), 'dark')
        self.assertEqual((self.legacy / 'config.json').read_bytes(), self.after)
        self.current.write_bytes(self.before)
        self.assertEqual(self.launch(), 'light')

    def test_selftest_keeps_pending_settings_and_kernel(self):
        self.stage()
        self.current.write_bytes(b'{"proxy":"http://example.invalid"}')
        original = self.current.read_bytes()
        mark = self.data / 'core_update.reset'
        mark.touch()
        report = self.home / 'report.txt'
        self.launch(('--selftest', str(report)))
        self.assertIn('yt-dlp: test', report.read_text('utf-8'))
        self.assertEqual(self.current.read_bytes(), original)
        self.assertEqual((self.pending / 'config.json').read_bytes(), self.after)
        self.assertTrue(mark.exists())

    def test_selftest_with_url_does_not_consume_plain_login_files(self):
        self.stage()
        report = self.home / 'report.txt'
        cookies = [self.legacy / 'cookies' / 'bilibili.txt', self.data / 'cookies' / 'example.txt',
                   self.data / 'bilibili.txt', self.pending / 'cookies' / 'pending.txt']
        sample = b'# Netscape HTTP Cookie File\n.test.invalid\tTRUE\t/\tFALSE\t0\tnone\tfake\n'
        for path in cookies:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(sample)
        self.launch(('--selftest', str(report), 'https://example.invalid/a.mp4'), pre="""
del sys.modules['app.core']
from app import core
def submit(url, ok, err, expand):
    core.folder_cookies()
    err(url, 'offline', '')
core.Parser = lambda *args: SimpleNamespace(submit=submit)
core.preload = lambda: None
core._js_runtimes = lambda: []
""")
        self.assertIn('offline', report.read_text('utf-8'))
        for path in cookies:
            self.assertTrue(path.exists(), path.name)
            self.assertEqual(path.read_bytes(), sample)
        self.assertFalse((self.data / 'bilibili.bin').exists())
        self.assertFalse((self.data / 'cookies' / 'example.bin').exists())

    def test_read_only_backup_is_writable_after_import(self):
        self.stage()
        history = self.pending / 'history.db'
        with contextlib.closing(sqlite3.connect(history)) as db:
            self.old_db(db)
        for path in (history, self.pending / 'config.json'):
            path.chmod(0o444)
        self.assertEqual(self.launch(), 'dark')
        for name in ('history.db', 'config.json'):
            self.assertTrue((self.data / name).stat().st_mode & 0o200, name)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows 单实例锁')
    def test_activate_does_not_import_until_primary_restarts(self):
        from app.single_instance import SingleInstance, name_for
        self.stage()
        mark = self.data / 'core_update.reset'
        mark.touch()
        first = SingleInstance(name_for(str(self.data)))
        try:
            self.assertTrue(first.primary)
            self.assertEqual(self.launch(), '')
            self.assertTrue(first.activation_requested())
            self.assertEqual(self.current.read_bytes(), self.before)
            self.assertEqual((self.pending / 'config.json').read_bytes(), self.after)
            self.assertTrue(mark.exists())
        finally:
            first.close()
        self.assertEqual(self.launch(), 'dark')
        self.assertFalse(self.pending.exists())
        self.assertFalse(mark.exists())

    def test_failed_switch_restores_all_and_next_start_can_retry(self):
        self.stage()
        for folder, n in ((self.data, 1), (self.pending, 2)):
            db = sqlite3.connect(folder / 'history.db')
            with contextlib.closing(db), db:
                self.old_db(db)
                db.execute("insert into downloads (vkey, size) values ('example', ?)", (n,))
            (folder / 'cookies').mkdir()
            (folder / 'cookies' / f'{n}.bin').write_bytes(bytes([n]))
        neighbor = self.data / 'mine.txt'
        neighbor.write_bytes(b'untouched')
        def saved():
            with contextlib.closing(sqlite3.connect(self.data / 'history.db')) as db:
                return db.execute('select size from downloads').fetchone()[0]
        self.assertEqual(self.launch(pre="""
import shutil
failed = False
def block(fn):
    def call(src, dst, *args, **kwargs):
        global failed
        if not failed and os.path.abspath(dst) == os.path.join(os.environ['APPDATA'], 'VideoDownloader', 'history.db'):
            failed = True
            raise PermissionError('history.db')
        return fn(src, dst, *args, **kwargs)
    return call
os.replace, os.rename, shutil.copy2 = map(block, (os.replace, os.rename, shutil.copy2))
"""), 'light')
        self.assertEqual(saved(), 1)
        self.assertEqual((self.pending / 'config.json').read_bytes(), self.after)
        self.assertEqual(self.launch(), 'dark')
        self.assertEqual(saved(), 2)
        self.assertFalse(self.pending.exists())
        self.assertEqual(neighbor.read_bytes(), b'untouched')
        self.assertEqual({f.name for f in (self.data / 'cookies').iterdir()}, {'1.bin', '2.bin'})

    def test_replacing_pending_is_a_fresh_snapshot(self):
        from app.legacy_data import stage_import
        self.stage()
        (self.pending / 'tasks.json').write_bytes(b'[]')
        (self.legacy / 'config.json').write_bytes(b'{')
        with patch.object(config, 'PENDING', str(self.pending)), patch.object(config, 'DATA', str(self.data)):
            with self.assertRaises(OSError):
                stage_import(self.legacy)
            self.assertEqual((self.pending / 'config.json').read_bytes(), self.after)
            (self.legacy / 'config.json').write_bytes(b'{}')
            stage_import(self.legacy)
        self.assertEqual(list(self.pending.iterdir()), [self.pending / 'config.json'])
        self.assertEqual(self.current.read_bytes(), self.before)
        self.assertEqual(self.launch(), 'system')
        self.assertFalse((self.data / 'tasks.json').exists())

    def test_interrupted_install_and_wal_recovery(self):
        self.stage()
        db = sqlite3.connect(self.pending / 'history.db')
        with contextlib.closing(db):
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
            self.old_db(db)
            db.execute("insert into downloads (id, vkey) values (123, 'example')")
            db.commit()
            self.assertGreater((self.pending / 'history.db-wal').stat().st_size, 0)
            self.launch(pre="""
original = os.rename
def interrupted(src, dst):
    original(src, dst)
    if os.path.abspath(dst) == os.path.join(os.environ['APPDATA'], 'VideoDownloader', 'config.json'):
        os._exit(43)
os.rename = interrupted
""", expected=43)
            self.assertEqual(self.current.read_bytes(), self.after)
            # 模拟突然关机留下未合并的副本。
            files = {p.name: p.read_bytes() for p in self.pending.glob('history.db*')}
        for name, value in files.items():
            (self.pending / name).write_bytes(value)
        (self.pending / 'config.json').write_bytes(b'{')
        self.assertEqual(self.launch(), 'light')
        self.assertEqual(self.current.read_bytes(), self.before)
        (self.pending / 'config.json').write_bytes(self.after)
        self.assertEqual(self.launch(), 'dark')
        self.assertFalse(self.pending.exists())
        with contextlib.closing(sqlite3.connect(self.data / 'history.db')) as db:
            self.assertEqual(db.execute('select id from downloads').fetchall(), [(123,)])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows 不允许重命名打开的数据库')
    def test_open_database_and_missing_config_stay_unchanged(self):
        self.stage()
        self.current.unlink()
        with contextlib.closing(sqlite3.connect(self.pending / 'history.db')) as pending:
            self.old_db(pending)
        with contextlib.closing(sqlite3.connect(self.data / 'history.db')) as db:
            db.execute('create table original (v)')
            self.assertEqual(self.launch(), 'system')
            self.assertFalse(self.current.exists())
            self.assertEqual(db.execute('select count(*) from original').fetchone()[0], 0)
        self.assertEqual(self.launch(), 'dark')
        self.assertFalse(self.pending.exists())

    def test_wrong_kind_of_legacy_item_must_not_replace_login_directory(self):
        self.stage()
        (self.data / 'cookies').mkdir()
        login = self.data / 'cookies' / 'test.bin'
        login.write_bytes(b'preserve')
        (self.pending / 'cookies').write_bytes(b'not a folder')
        self.assertEqual(self.launch(), 'light')
        self.assertEqual(login.read_bytes(), b'preserve')
        self.assertEqual((self.pending / 'config.json').read_bytes(), self.after)

    def test_abandoned_snapshot_does_not_reappear_after_a_second_restart(self):
        self.stage()
        previous = self.data / 'import_pending.previous'
        previous.mkdir()
        (previous / 'config.json').write_bytes(self.before)
        self.assertEqual(self.launch(), 'dark')
        self.assertEqual(self.launch(), 'dark')
        self.assertFalse(self.pending.exists())

    def test_interrupted_replacement_before_new_snapshot_keeps_the_original(self):
        self.stage()
        self.pending.rename(self.data / 'import_pending.previous')
        self.assertEqual(self.launch(), 'dark')
        self.assertFalse(self.pending.exists())

    def test_locked_retired_snapshot_does_not_report_a_false_failure(self):
        from app.legacy_data import stage_import
        self.stage()
        (self.legacy / 'config.json').write_bytes(b'{}')
        rename = os.rename

        def locked(src, dst):
            if Path(src) == self.data / 'import_pending.previous':
                raise PermissionError('busy')
            return rename(src, dst)

        with patch.object(config, 'PENDING', str(self.pending)), patch.object(config, 'DATA', str(self.data)), \
                patch.object(os, 'rename', locked):
            self.assertEqual(stage_import(self.legacy), ['config.json'])
        self.assertEqual(self.launch(), 'system')
        self.assertEqual(self.launch(), 'system')

    def test_invalid_old_tasks_or_history_leave_every_current_file_in_place(self):
        from app.legacy_data import stage_import
        self.stage()
        (self.legacy / 'config.json').write_bytes(b'{}')
        with patch.object(config, 'PENDING', str(self.pending)), patch.object(config, 'DATA', str(self.data)):
            tasks = self.legacy / 'tasks.json'
            for bad in (b'[', b'{}', b'[1]', b'[{}]', b'[{"video":{}, "option":null}]'):
                with self.subTest(bad=bad):
                    tasks.write_bytes(bad)
                    with self.assertRaises(OSError):
                        stage_import(self.legacy)
            tasks.unlink()
            history = self.legacy / 'history.db'
            for schema in ('', 'create table another_app (id)', 'create table downloads (vkey)'):
                with self.subTest(schema=schema):
                    with contextlib.closing(sqlite3.connect(history)) as db:
                        db.execute(schema)
                    with self.assertRaises(OSError):
                        stage_import(self.legacy)
                    history.unlink()
        self.assertEqual(self.current.read_bytes(), self.before)
        self.assertEqual((self.pending / 'config.json').read_bytes(), self.after)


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


class BiliOpusPageTest(unittest.TestCase):
    """UP 主主页里，投稿视频和图文投稿分别翻页、保留选择。"""

    VIDEO = {'key': 'up:12', 'kind': '投稿视频', 'label': '投稿视频', 'mid': '12', 'count': 2}
    OPUS = {'key': 'opus:12', 'kind': '图文投稿', 'label': '图文投稿（含动态）', 'mid': '12'}
    FIRST = {'list': {'vlist': [{'bvid': 'BV1', 'title': '视频'}]}, 'page': {'count': 2}}
    OFFSET = '1234567890123456789'

    @staticmethod
    def page(*numbers, offset=''):
        return {'items': [{'opus_id': str(i), 'content': f'图文 {i}\n第二行',
                           'cover': {'url': f'http://i0.hdslb.com/bfs/new_dyn/{i}.jpg@600w.webp'}} for i in numbers],
                'offset': offset, 'has_more': bool(offset)}

    def home(self):
        return dict(kind='UP 主', title='作者', sources=[dict(self.VIDEO), dict(self.OPUS)])

    def test_space_and_direct_tabs(self):
        from app import collection
        home = 'https://space.bilibili.com/12'
        for url, first in ((home, 'up:12'), (home + '/upload/video?from=dynamic', 'up:12'),
                           (home + '/dynamic?from=x', 'opus:12'), (home + '/upload/opus/', 'opus:12'),
                           ('https://m.bilibili.com/space/12/dynamic', 'opus:12')):
            first_page = self.FIRST if first == 'up:12' else self.page(8, offset=self.OFFSET)
            # 专栏数不是图文总数。贴图文页时不用先读要求登录的视频投稿。
            answers = [{'card': {'name': '作者'}, 'archive_count': 2, 'article_count': 67}, {}, {}, first_page]
            with self.subTest(url=url), patch.object(bili_lists, '_session', return_value=Mock()), \
                    patch.object(bili_lists, '_get', side_effect=answers) as get:
                col = bili_lists.collection(bili_lists.match(url))
                self.assertEqual([s['key'] for s in col['sources']], ['up:12', 'opus:12'])
                self.assertEqual(col['source'], first)
                self.assertEqual(get.call_count, 4)
                if first == 'opus:12':
                    self.assertEqual(get.call_args.args[1], '/x/polymer/web-dynamic/v1/opus/feed/space')
                    self.assertEqual(col['posts']['total'], 0)
                    self.assertIn('图文', collection.summary(col))
                else:
                    self.assertEqual(get.call_args.args[1], '/x/space/wbi/arc/search')

    def test_video_login_does_not_hide_other_tabs(self):
        limit = bili_lists.Restricted(bili_lists._ERRORS[-101])
        with patch.object(bili_lists, '_get', side_effect=[limit, self.page(8)]) as get:
            col = self.home()
            bili_lists._with_entries(col, col['sources'][0], object())
            self.assertEqual(col['entries'], [])
            self.assertIn('登录', col['posts']['note'])
            self.assertIn('图文', col['posts']['note'])
            self.assertEqual(col['posts']['next'], 1)
            self.assertEqual(get.call_count, 1)
            with patch.object(bili_lists, '_session'):
                self.assertEqual(bili_lists.switch(col, 'opus:12')[0]['id'], '8')
            self.assertEqual(get.call_count, 2)

    def test_page_retry_duplicate_and_no_cover(self):
        a = self.page(8, 8, 7, offset=self.OFFSET)
        a['items'] += [{'opus_id': '6', 'cover': None, 'content': ''}, {'opus_id': '3/other'}, {}, None]
        a['items'][0]['jump_url'] = '//invalid.example/bad'
        b = self.page(7, 5)
        with patch.object(bili_lists, '_get', side_effect=[a, bili_lists.ListError('超时'), b]) as get:
            rows, state = bili_lists.post_page(self.OPUS, {}, set(), s=object())
            self.assertEqual([e['id'] for e in rows], ['8', '7', '6'])
            self.assertEqual(rows[0]['url'], 'https://www.bilibili.com/opus/8')
            self.assertTrue(rows[0]['image'])
            self.assertEqual(rows[0]['title'], '图文 8 第二行')
            self.assertTrue(rows[-1]['title'])
            self.assertTrue(rows[0]['thumbnail'].startswith('https://i0.hdslb.com/bfs/new_dyn/8.jpg@'))
            self.assertEqual(rows[0]['thumbnail'].count('@'), 1)
            self.assertEqual((state['next'], state['offset']), (2, self.OFFSET))
            saved = dict(state)
            seen = {e['url'] for e in rows}
            with self.assertRaisesRegex(bili_lists.ListError, '超时'):
                bili_lists.post_page(self.OPUS, state, seen, s=object())
            rows, end = bili_lists.post_page(self.OPUS, state, seen, s=object())
            self.assertEqual([e['id'] for e in rows], ['5'])
            self.assertEqual((len(seen), state, end['next']), (3, saved, 0))
            self.assertEqual(bili_lists.post_page(self.OPUS, end, seen, s=object()), ([], end))
            self.assertEqual([(c.args[2]['host_mid'], c.args[2]['page'], c.args[2]['offset']) for c in get.call_args_list],
                             [('12', 1, ''), ('12', 2, self.OFFSET), ('12', 2, self.OFFSET)])

    def test_duplicate_page_can_continue_when_offset_advanced(self):
        seen = {'https://www.bilibili.com/opus/1'}
        with patch.object(bili_lists, '_get', side_effect=[self.page(1, offset='4'), self.page(3)]) as get:
            rows, cursor = bili_lists.post_page(self.OPUS, {'next': 2, 'offset': '5'}, seen, s=object())
            self.assertEqual((rows, cursor['next'], cursor['offset']), ([], 3, '4'))
            self.assertIn('继续读', cursor['note'])
            self.assertEqual(get.call_count, 1)
            rows, end = bili_lists.post_page(self.OPUS, cursor, seen, s=object())
            self.assertEqual(get.call_args.args[2]['offset'], '4')
            self.assertEqual(([e['id'] for e in rows], end['next']), (['3'], 0))

    def test_empty_duplicate_and_stuck_cursor(self):
        seen = {'https://www.bilibili.com/opus/1'}
        first = {'next': 2, 'offset': '5'}
        for page in (self.page(1, offset='5'), self.page(2, offset='5'), dict(self.page(2), has_more=True)):
            with self.subTest(page=page), patch.object(bili_lists, '_get', return_value=page):
                rows, state = bili_lists.post_page(self.OPUS, first, seen, s=object())
                self.assertTrue(state['note'])
                self.assertFalse(state['next'])
                self.assertEqual(len(rows), int(page['items'][0]['opus_id'] == '2'))
        with patch.object(bili_lists, '_get', return_value=self.page()):
            rows, state = bili_lists.post_page(self.OPUS, {}, set(), s=object())
            self.assertFalse(rows)
            self.assertFalse(state['next'])
            self.assertIn('图文', state['note'])
        for malformed in ({}, ['unexpected'], {'items': None}):
            with self.subTest(data=malformed), patch.object(bili_lists, '_get', return_value=malformed):
                with self.assertRaisesRegex(bili_lists.ListError, '图文'):
                    bili_lists.post_page(self.OPUS, {}, set(), s=object())

    def test_more_than_a_thousand_posts(self):
        # 交互式翻页不受普通合集 1000 个视频的上限影响。
        seen, cursor = set(), {}
        with patch.object(bili_lists, '_get') as get:
            for pn in range(1, 52):
                start = (pn - 1) * 20 + 1
                get.return_value = self.page(*range(start, start + 20), offset=str(pn) if pn < 51 else '')
                rows, cursor = bili_lists.post_page(self.OPUS, cursor, seen, s=object())
                seen.update(e['url'] for e in rows)
                self.assertEqual(cursor['next'], pn + 1 if pn < 51 else 0)
        self.assertEqual(len(seen), 1020)

    def test_android_bridge_isolated_cursors(self):
        import sys
        with patch.object(sys, 'path', [BRIDGE, *sys.path]):
            import bridge_parse as bridge
            import parse_results
        col = self.home()
        with patch.object(bili_lists, '_get', side_effect=[self.FIRST, self.page(8, offset=self.OFFSET), self.page(7)]), \
                patch.object(bridge.bridge, '_settings', return_value=SimpleNamespace(proxy='')), patch.object(bili_lists, '_session'):
            sheet = bridge._list_sheet(bili_lists._with_entries(col, col['sources'][0], object()))
            key = sheet['key']
            self.addCleanup(parse_results.release_result, key)
            first = json.loads(bridge.collection_switch(key, 'opus:12'))
            self.assertEqual(first['posts']['offset'], self.OFFSET)
            more = json.loads(bridge.collection_more(key, 'opus:12', json.dumps(first['posts']), first['entries'][0]['url']))
            self.assertEqual([e['id'] for e in more['entries']], ['7'])
            self.assertFalse(more['posts']['next'])
            self.assertEqual((col['source'], col['entries'][0]['id'], col['posts']['next']), ('up:12', 'BV1', 2))
            self.assertIn('error', json.loads(bridge.collection_more(key, 'opus:13', '{}', '')))

    @needs('PySide6')
    def test_switch_keep_both_lists_and_selection(self):
        import os
        import time
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        import shiboken6
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QWidget
        from app.episode_dialog import EpisodeDialog
        app = QApplication.instance() or QApplication([])

        def wait():
            limit = time.monotonic() + 4
            while (dlg._loading or dlg._reading) and time.monotonic() < limit:
                app.processEvents()
                time.sleep(.01)
            self.assertFalse(dlg._loading or dlg._reading)

        def read(src, state, seen):
            return bili_lists.post_page(src, state, seen, s=object())

        col = self.home()
        parent = QWidget()
        self.addCleanup(shiboken6.delete, parent)
        parent.thumbs = Mock()
        parent.thumbs.get.return_value = None
        page = self.page(8, offset='8')
        page['items'][0]['content'] = '示例 <b>原文</b>'
        last = {'list': {'vlist': [{'bvid': 'BV2', 'title': '视频二'}]}, 'page': {'count': 2}}
        with patch.object(bili_lists, '_get', side_effect=[self.FIRST, page, self.page(7), last]) as get, \
                patch.object(bili_lists, '_session'):
            bili_lists._with_entries(col, col['sources'][0], object())
            dlg = EpisodeDialog(col, parent=parent, loader=bili_lists.switch, post_loader=read)
            self.addCleanup(shiboken6.delete, dlg)
            self.addCleanup(dlg.close)
            dlg.show()
            dlg._toggle(dlg.list.item(0))
            dlg.search.setText('视频')
            dlg.other_posts.click()
            wait()
            self.assertEqual([e['id'] for e in dlg.entries], ['8'])
            self.assertFalse(dlg.list.item(0).isHidden())
            self.assertIn('&lt;b&gt;', dlg.list.item(0).toolTip())
            app.processEvents()
            parent.thumbs.request.assert_called_with(dlg.entries[0]['thumbnail'], 'https://www.bilibili.com/')
            self.assertTrue(dlg.more.isVisible())
            dlg.more.click()
            wait()
            dlg._toggle(dlg.list.item(1))
            dlg.other_posts.click()
            wait()
            self.assertEqual([e['id'] for e in dlg.entries], ['BV1'])
            self.assertEqual(dlg.list.item(0).checkState(), Qt.Checked)
            dlg.more.click()
            wait()
            self.assertEqual([e['id'] for e in dlg.entries], ['BV1', 'BV2'])
            dlg.sources.setCurrentIndex(1)
            wait()
            self.assertEqual([e['id'] for e in dlg.entries], ['8', '7'])
            self.assertFalse(dlg.more.isVisible())
            self.assertEqual(dlg.list.item(1).checkState(), Qt.Checked)
            self.assertEqual([e['id'] for e in dlg._checked()], ['BV1', '7'])
            self.assertEqual(get.call_count, 4)


class BiliPageTest(unittest.TestCase):
    def posts(self, total, answer):
        source = {'kind': '投稿视频', 'key': 'up:1', 'mid': 1, 'count': 9999}
        with patch.object(bili_lists, '_get', side_effect=answer) as fetch:
            col = bili_lists._with_entries({'sources': [source]}, source, object())
            self.assertLessEqual(len(col['entries']), 50)
            self.assertEqual(fetch.call_count, 1)
            rows, state = col['entries'], col['posts']
            while state['next']:
                self.assertLess(fetch.call_count, 100)
                more, state = bili_lists.post_page(source, state, {e['url'] for e in rows}, s=object())
                rows += more
        self.assertEqual([e['id'] for e in rows], [str(i) for i in range(1, total + 1)])
        return state

    def test_stop_before_posts(self):
        source = dict(kind='投稿视频', key='up:1', mid=1)
        with patch.object(bili_lists, 'post_page', return_value=([], {'total': 0})) as read:
            col = bili_lists._with_entries({'sources': [source]}, source, object(), lambda: True)
        read.assert_not_called()
        self.assertEqual(col['entries'], [])

    def test_posts_pages(self):
        for n in (0, 1000, 1001, 4053):
            def answer(s, path, params, **kw):
                first = 50 * (params['pn'] - 1) + 1
                return {'page': {'count': n}, 'list': {'vlist': [{'bvid': str(i)} for i in range(first, min(first + 50, n + 1))]}}
            with self.subTest(n=n):
                state = self.posts(n, answer)
                self.assertEqual(state['total'], n)
                self.assertFalse(state['note'])

    def test_posts_partial_duplicate_and_unknown(self):
        def page(start, end, count=None):
            return {'list': {'vlist': [{'bvid': str(i)} for i in range(start, end)]}, 'page': {'count': count}}
        self.posts(102, [page(1, 51), page(50, 100), page(100, 103)])
        self.posts(101, [page(1, 51, 100), page(51, 101, 101), page(101, 102, 101)])
        self.assertTrue(self.posts(50, [page(1, 51, 200), page(1, 51, 200)])['note'])
        self.assertTrue(self.posts(50, [page(1, 51, 200), page(51, 51, 200)])['note'])
        self.assertEqual(self.posts(50, [page(1, 51), page(51, 51)])['total'], 0)
        self.posts(51, [page(1, 51, 200), page(51, 52, 51)])

    def test_posts_retry_same_page(self):
        first = {'next': 21, 'total': 1001, 'alt': False}
        answer = {'list': {'vlist': [{'bvid': 'last'}]}, 'page': {'count': 1001}}
        seen = {str(i) for i in range(1000)}
        with patch.object(bili_lists, '_get', side_effect=[bili_lists.ListError('later'), answer]) as fetch:
            with self.assertRaises(bili_lists.ListError):
                bili_lists.post_page({'mid': 1}, first, seen, s=object())
            rows, state = bili_lists.post_page({'mid': 1}, first, seen, s=object())
        self.assertEqual([c.args[2]['pn'] for c in fetch.call_args_list], [21, 21])
        self.assertEqual((rows[0]['id'], state['next'], len(seen)), ('last', 0, 1000))

    @needs('PySide6')
    def test_post_dialog_preserves_selection_and_ignores_late_page(self):
        import os
        import time
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        import shiboken6
        from app.episode_dialog import EpisodeDialog
        app = QApplication.instance() or QApplication([])

        def wait(ready):
            limit = time.monotonic() + 6
            while not ready() and time.monotonic() < limit:
                app.processEvents()
                time.sleep(.01)
            self.assertTrue(ready())

        def batch(start, end):
            return [bili_lists._video_entry(str(i), '投稿' + str(i)) for i in range(start, end)]

        rows = batch(1, 1001)
        state = {'next': 21, 'total': 4053, 'note': ''}
        col = dict(kind='UP 主', title='长标题' * 45, source='up:1', entries=rows, posts=state,
                   sources=[dict(key='up:1', label='投稿视频'), dict(key='other', label='合集')])
        hold = threading.Event()
        self.addCleanup(hold.set)

        def read(src, cursor, seen):
            hold.wait(4)
            return batch(1001, 4054), dict(state, next=0)
        dlg = EpisodeDialog(col, loader=lambda c, k: batch(5001, 5002) if k == 'other' else rows, post_loader=read)
        self.addCleanup(shiboken6.delete, dlg)  # 无父窗口，close 只会隐藏，不能留到 Qt 退出再销毁
        self.addCleanup(dlg.close)
        font = dlg.font()
        font.setPixelSize(20)
        dlg.setFont(font)
        dlg.resize(600, 480)
        dlg.show()
        self.assertLessEqual(dlg.width(), 600)
        dlg._toggle(dlg.list.item(1))
        dlg.all_posts.click()
        previous = dlg._reading
        self.assertTrue(previous)
        dlg.stop.click()
        dlg._on_page(previous, read_result := (batch(4000, 4001), state, True), '')
        self.assertEqual(len(dlg.entries), 1000)
        dlg.more.click()
        previous = dlg._reading
        dlg.sources.setCurrentIndex(1)
        wait(lambda: dlg._loading is None)
        dlg._on_page(previous, read_result, '')
        self.assertEqual(dlg.entries[0]['id'], '5001')
        dlg.sources.setCurrentIndex(0)
        wait(lambda: dlg._loading is None)
        hold.set()
        dlg.all_posts.click()
        wait(lambda: dlg._reading is None)
        self.assertEqual(dlg.list.item(1).checkState(), Qt.Checked)
        dlg.list.scrollToBottom()
        dlg._toggle(dlg.list.item(4052))
        dlg._toggle(dlg.list.item(1000))
        dlg._accept()
        self.assertEqual([e['id'] for e in dlg.selected], ['2', '1001', '4053'])

    def test_stop_on_limits_without_fallback(self):
        for status, code, reason in [(200, -352, '风控'), (200, -412, '频繁'), (412, 0, '频繁'),
                                     (403, 0, '权限'), (401, 0, '登录'), (429, 0, '频繁'),
                                     (200, -101, '登录'), (200, -105, '验证码'),
                                     (200, -999, '安全验证'), (200, -403, '权限')]:
            with self.subTest(status=status, code=code), patch.object(bili_lists, '_wbi', return_value={}):
                s = Mock()
                s.get.return_value.status_code = status
                s.get.return_value.json.return_value = dict(code=code, message=reason, data={'list': {'vlist': []}})
                with self.assertRaisesRegex(bili_lists.ListError, reason):
                    bili_lists.post_page({'mid': 1}, {}, set(), s=s)
                self.assertEqual(s.get.call_count, 1)

    def test_post_errors_reach_both_clients(self):
        import sys
        from app import core
        with patch.object(sys, 'path', [BRIDGE, *sys.path]):
            import bridge_parse
        url = 'https://space.bilibili.com/123'
        settings = SimpleNamespace(proxy='')
        for code in (-352, -412, -101, -403):
            error = bili_lists.Restricted(bili_lists._ERRORS[code])
            report = Mock()
            with patch.object(bili_lists, 'collection', side_effect=error) as read, \
                    patch.object(bridge_parse, 'bridge', SimpleNamespace(_settings=lambda: settings)):
                self.assertTrue(core.Parser._bili_list(Mock(), url, settings, Mock(), report))
                phone = bridge_parse._bili_list_result(url)
                self.assertEqual(read.call_count, 2)
                report.assert_called_once()
                self.assertEqual(phone['error'], bridge_parse._bili_error(report.call_args.args[1]))

    def test_nav_limit_and_partial_list(self):
        s = Mock()
        s.get.return_value.status_code = 412
        s.get.return_value.json.return_value = {}
        with patch.dict(bili_lists._mixin, key=''), self.assertRaisesRegex(bili_lists.ListError, '频繁'):
            bili_lists.post_page({'mid': 1}, {}, set(), s=s)
        self.assertEqual(s.get.call_count, 1)
        page = {'list': {'vlist': [{'bvid': 'a'}]}, 'page': {'count': 3}}
        with patch.object(bili_lists, '_get', side_effect=[page, bili_lists.ListError('网络中断')]):
            with self.assertRaisesRegex(bili_lists.ListError, '已保留') as got:
                bili_lists.load({'kind': '投稿视频', 'mid': 1}, s=object())
            self.assertEqual([v['id'] for v in got.exception.partial], ['a'])

    def test_first_page_compatibility_error_tries_once_and_limits(self):
        page = {'archives': [{'bvid': 'a'}, {'title': 'no id'}, {'bvid': 'b'}], 'page': {'total': 6}}
        with patch.object(bili_lists, '_get', side_effect=[bili_lists.ListError('旧版接口格式变化'), page]) as get:
            rows = bili_lists.load({'kind': '投稿视频', 'mid': 1}, s=object(), limit=1)
        self.assertEqual([v['id'] for v in rows], ['a'])
        self.assertEqual(get.call_count, 2)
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

    def test_retry_while_previous_output_is_still_closing(self):
        """上一进程已退出但读线程还没收尾。重试要能叫停旧写线程，不能关到新队列。"""
        from app import pan
        e = pan.Engine()
        gates = [threading.Event(), threading.Event()]
        threads, queues = [], []

        def worker(**kw):
            t = threading.Thread(**kw)
            threads.append(t)
            return t

        def child(gate):
            class Output(io.BytesIO):
                def __iter__(self):
                    gate.wait(8)
                    return super().__iter__()
            return SimpleNamespace(stdin=io.BytesIO(), stdout=Output(), stderr=io.BytesIO(), poll=lambda: 0)

        first, second = map(child, gates)
        with tempfile.TemporaryDirectory(dir=_TMP) as home, patch.object(pan, 'DATA_DIR', home), \
                patch.object(pan, 'engine_path', lambda: sys.executable), patch.object(pan, 'migrate_pandl_accounts'), \
                patch.object(pan, 'threading', SimpleNamespace(Thread=worker)), \
                patch.object(pan.subprocess, 'Popen', side_effect=[first, second]):
            try:
                e.start(home)
                queues.append(e._outgoing)
                e.retry(home)
                queues.append(e._outgoing)
                self.assertIs(e.proc, second)
                gates[0].set()
                for t in threads[:3]:
                    t.join(2)
                self.assertFalse(any(t.is_alive() for t in threads[:3]), '旧进程的线程没有退出')
                self.assertTrue(all(pipe.closed for pipe in (first.stdin, first.stdout, first.stderr)))
                self.assertIs(e._outgoing, queues[1])
                self.assertFalse(second.stdin.closed)
                e._stopping = True
                gates[1].set()
                for t in threads[3:]:
                    t.join(2)
                self.assertFalse(any(t.is_alive() for t in threads[3:]))
                self.assertTrue(all(pipe.closed for pipe in (second.stdin, second.stdout, second.stderr)))
            finally:
                e._stopping = True
                for gate in gates:
                    gate.set()
                for q in queues:
                    q.put(None)
                for t in threads:
                    t.join(2)

    def test_expired_call_never_written(self):
        e = self.engine
        e.proc.poll = lambda: None
        q = e._outgoing
        q.put(({'id': 1, 'method': 'pause'}, -1, False))
        live = {'id': 2, 'method': 'list', 'params': {'name': '文件'}}
        q.put((live, float('inf'), False))
        q.put(None)
        e._write_stdin(e.proc, q)
        self.assertEqual(e.proc.stdin.getvalue().count(b'\n'), 1)
        self.assertEqual(json.loads(e.proc.stdin.getvalue()), live)

    def test_cancelled_magnet_waiting_for_pipe_is_never_sent(self):
        e = self.engine
        e._stopping = False
        e.proc.poll = lambda: None
        cancelled, expired = Mock(), Mock()
        with patch('app.pan.QTimer'):
            first = e.call('saveMagnet', {'sessionId': 'first'}, cancelled)
            e.cancel(first)
            second = e.call('saveMagnet', {'sessionId': 'second'}, expired)
            e._expire(second, 'saveMagnet')
            e.call('closeShare', {'sessionId': 'first'})
            e._outgoing.put(None)
            e._write_stdin(e.proc, e._outgoing)
        lines = [json.loads(line) for line in e.proc.stdin.getvalue().splitlines()]
        self.assertEqual([m['method'] for m in lines], ['cancel', 'cancel', 'closeShare'])
        self.assertEqual([m['params']['request'] for m in lines[:2]], [first, second])
        cancelled.assert_not_called()
        expired.assert_called_once()
        self.assertIn('核对', expired.call_args.args[1])

    def test_magnet_deadline_starts_at_enqueue_and_only_limits_submission(self):
        e = self.engine
        e._stopping = False
        e.proc.poll = lambda: None
        old, live, opened = Mock(), Mock(), Mock()
        with patch('app.pan.QTimer'), patch('app.pan.time') as clock:
            clock.monotonic.return_value, clock.time.return_value = 0, 1000
            stale = e.call('saveMagnet', {'sessionId': 'old'}, old)
            ordinary = e.call('openShare', callback=opened)
            clock.monotonic.return_value, clock.time.return_value = 4, 1004
            current = e.call('saveMagnet', {'sessionId': 'live'}, live)
            clock.monotonic.return_value, clock.time.return_value = 6, 1006
            e._outgoing.put(None)
            e._write_stdin(e.proc, e._outgoing)
            lines = [json.loads(line) for line in e.proc.stdin.getvalue().splitlines()]
            self.assertEqual([m['method'] for m in lines], ['openShare', 'saveMagnet'])
            self.assertNotIn('sendBy', lines[0])
            self.assertEqual(lines[1]['id'], current)
            self.assertEqual(lines[1]['sendBy'], 1009000)
            self.assertFalse(e.waiting(stale))
            old.assert_called_once()
            self.assertIn('未发出', old.call_args.args[1])
            self.assertTrue(e.waiting(current))
            clock.monotonic.return_value, clock.time.return_value = 20, 1020
            e._dispatch({'id': ordinary, 'result': {'sessionId': 'other'}})
            opened.assert_called_once_with({'sessionId': 'other'}, '')
            e._dispatch({'id': current, 'result': 'PENDING'})
            live.assert_called_once_with('PENDING', '')


FAKE_ENGINE = """
import json, sys
def say(m):
    sys.stdout.write(json.dumps(m) + chr(10))
    sys.stdout.flush()
say({'event': 'xunleiWeb', 'data': {'id': 'a', 'op': 'stage', 'profile': 'c' * 32, 'shareId': 'SampleShare'}})
rid = 0
for line in sys.stdin:
    m = json.loads(line)
    if m['method'] in ('ping', 'shutdown'):
        rid = m['id']
        say({'event': 'xunleiWeb', 'data': {'id': 'a', 'op': 'cancel'}})
    elif m['method'] == 'xunleiWebReply':
        say({'id': rid, 'result': m['params']})
        rid = 0
        break
"""


@needs('PySide6')
class ExitWhileStagingTest(unittest.TestCase):
    """迅雷正在转存一个文件时退出、暂停：界面线程在等引擎收尾，引擎叫停、网页回话都要走得通（X-192）"""

    def test_reply_reaches_the_engine(self):
        from PySide6.QtWidgets import QApplication
        from app import pan, xunlei
        app = QApplication.instance() or QApplication([])
        opening, go, ok = threading.Event(), threading.Event(), {'status': 'OK', 'dir': 'd', 'backup': 'b', 'owned': True}

        class Page:
            closed = False

            def call(self, method, params=None, session=None, timeout=15):
                if 'awaitPromise' in (params or {}):
                    opening.set()
                    go.wait(5)
                    return {'result': {'value': ok}}
                return {'targetId': 't', 'sessionId': 's', 'result': {'value': True}}

        class Slow:
            cdp = Page()

            def __init__(self, **kw):
                if not handed:
                    opening.set()
                    go.wait(5)              # 浏览器还在启动

            def close(self):
                pass
        real = pan.subprocess.Popen
        with tempfile.TemporaryDirectory(dir=_TMP) as td, patch.object(xunlei.browser, 'Browser', Slow), \
                patch.object(xunlei, '_managed', lambda profile: Path(td)), patch.object(pan, 'engine_path', lambda: sys.executable), \
                patch.object(pan, 'migrate_pandl_accounts'), \
                patch.object(pan.subprocess, 'Popen', lambda args, **kw: real([sys.executable, '-c', FAKE_ENGINE], **kw)):
            for handed in (False, True):
                for method in ('ping', 'shutdown'):
                    with self.subTest(handed=handed, method=method):
                        opening.clear()
                        go.clear()
                        eng, box = pan.Engine(), []
                        eng.start(td)
                        self.addCleanup(eng.proc.kill)
                        end = time.monotonic() + 5
                        while not opening.is_set() and time.monotonic() < end:
                            app.processEvents()
                            time.sleep(.01)
                        self.assertTrue(opening.is_set())
                        if handed:
                            threading.Timer(.3, go.set).start()
                        call = eng.call_sync
                        eng.call_sync = lambda *a, **kw: box.append(call(*a, **kw))         # 引擎把收到的话原样带回来
                        began = time.monotonic()
                        with contextlib.suppress(RuntimeError):
                            eng.stop() if method == 'shutdown' else eng.call_sync('ping', timeout=3)
                        self.assertEqual(box, [{'id': 'a', 'webResult': ok if handed else {'error': 'unsent'}}])
                        self.assertLess(time.monotonic() - began, 2.5)
                        go.set()
                        eng._stopping = True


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
