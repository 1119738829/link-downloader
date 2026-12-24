"""Pixiv 小说下载只用合成响应，不读取本机登录或请求网站。"""
import io
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

from app import core, pixiv, pixiv_novel
from app.pixiv import PixivError, PixivLoginRequired
from testkit import needs
from . import _TMP
from .support import core_settings


class _Reader:
    uid = '567'

    def __init__(self, ids=('30', '11', '28')):
        self.calls = []
        self.series = {'id': '30', 'title': '山间\n来信', 'userName': '小林', 'userId': '87',
                       'publishedContentCount': len(ids), 'isConcluded': False,
                       'caption': '<p>散记<br />四季</p><p>茶 &amp; 风</p>', 'firstNovelId': ids[0],
                       'tags': ['四季', '原创', '四季', '']}
        self.titles = [{'id': n, 'title': f'卷{i}', 'available': True} for i, n in enumerate(ids, 1)]
        self.pages = {}
        self.books = {n: {'id': n, 'title': f'卷{i}', 'userId': '87', 'userName': '小林',
                          'content': f'本章正文{n}', 'description': '单篇：茶 &amp; 风',
                          'tags': {'tags': [{'tag': '随笔', 'locked': False}, {'tag': '茶'}, {'tag': '茶'}]},
                          'restrict': 0, 'coverUrl': 'https://i.pximg.net/novel-cover/sample.jpg',
                          'seriesNavData': {'seriesId': 30, 'title': '山间来信', 'order': i},
                          'bookmarkData': {'id': '私人收藏编号'}}
                      for i, n in enumerate(ids, 1)}

    def get(self, path, params=None):
        self.calls.append(path)
        if path == '/ajax/novel/series/30':
            return self.series
        if path == '/ajax/novel/series/30/content_titles':
            return self.titles
        if path == '/ajax/novel/series_content/30':
            assert params['order_by'] == 'asc' and 0 < params['limit'] <= 30
            return self.pages[params['last_order']]
        if path.startswith('/ajax/novel/') and path.split('/')[-1] in self.books:
            return self.books[path.split('/')[-1]]
        raise AssertionError(path)


class PixivNovelTest(unittest.TestCase):
    def test_match(self):
        for url in ['https://www.pixiv.net/novel/show.php?id=123#2', 'https://m.pixiv.net/novel/show.php?id=123',
                    'https://pixiv.net/en/novel/show.php?utm_source=x&id=123&lang=en']:
            self.assertEqual(('novel', '123'), pixiv_novel.match(url))
            self.assertEqual(('novel', '123'), pixiv.match(url))
        self.assertEqual(('series', '38'), pixiv_novel.match('https://www.pixiv.net/novel/series/38/?p=2'))
        for url in ['https://www.pixiv.net/artworks/1', 'https://www.pixiv.net/users/1/novels',
                    'https://pixiv.net.example/novel/show.php?id=7', 'https://evil@pixiv.net/novel/show.php?id=7',
                    'https://www.pixiv.net/novel/show.php?id=1&id=2', 'https://www.pixiv.net/novel/series/0',
                    'https://www.pixiv.net/novel/series/2/edit', 'https://www.pixiv.net/novel/series/1/series/2',
                    'https://www.pixiv.net/novel/show.php?id=一']:
            self.assertIsNone(pixiv_novel.match(url), url)

    def test_standalone_and_markup(self):
        c = _Reader()
        b = c.books['30']
        b.pop('seriesNavData')
        b['title'] = '标题\r\n分行'
        b['pageCount'] = 2
        b['content'] = ('[chapter:春日]\r\n　　原样 <x> & text。\n[[rb:茶 > ちゃ]] [b:浓] [i:淡] '
                        '[[emphasismark:清 > ﹅]]\n[jump:2][newpage]第二页\n[[jumpuri:资料 > https://example.org/a?x=2]]'
                        '\n[pixivimage:321-2][uploadedimage:88]\n[未知:照留]')
        info = pixiv_novel.resolve(c, ('novel', '30'))
        self.assertEqual('PixivNovel', info['extractor_key'])
        self.assertEqual('单篇：茶 & 风', info['description'])
        self.assertEqual(['随笔', '茶'], info['tags'])
        self.assertNotIn('\n', info['title'])
        self.assertNotIn('series_id', info['vd_novel'])
        self.assertNotIn('原样', json.dumps(info, ensure_ascii=False))
        file = io.BytesIO()
        progress = []
        pixiv_novel.write_txt(c, info, file, progress=lambda i, n: progress.append((i, n)))
        txt = file.getvalue().decode('utf-8')
        self.assertEqual([(1, 1)], progress)
        self.assertIn('标签：随笔、茶', txt)
        self.assertIn('单篇：茶 & 风', txt)
        self.assertLess(txt.index('简介'), txt.index('春日'))
        for phrase in ('春日', '　　原样 <x> & text。', '茶（ちゃ） 浓 淡 清', '第 2 页', '第二页', '资料',
                       'https://example.org/a?x=2', 'artworks/321', '88', '[未知:照留]'):
            self.assertIn(phrase, txt)
        for tag in ('[chapter:', '[newpage]', '[[rb:', '[[jumpuri:', '[b:', '[i:', '[[emphasismark:', '\r'):
            self.assertNotIn(tag, txt)

    def test_single_in_series_stays_single(self):
        c = _Reader()
        info = pixiv_novel.resolve(c, ('novel', '30'))
        self.assertEqual('30', info['vd_novel']['series_id'])
        self.assertEqual(1, info['vd_novel']['count'])
        self.assertEqual(['随笔', '茶'], info['tags'])
        self.assertEqual('单篇：茶 & 风', info['description'])
        self.assertNotIn('私人收藏编号', json.dumps(info, ensure_ascii=False))
        file = io.BytesIO()
        pixiv_novel.write_txt(c, info, file)
        txt = file.getvalue().decode()
        self.assertEqual(1, txt.count('本章正文'))
        self.assertIn('所属系列：山间来信', txt)
        self.assertIn('标签：随笔、茶', txt)
        self.assertIn('单篇：茶 & 风', txt)
        self.assertNotIn('四季', txt)
        self.assertEqual({'/ajax/novel/30'}, set(c.calls))
        self.assertNotEqual(info['id'], pixiv_novel.resolve(c, ('series', '30'))['id'])

    def test_single_notes_privacy(self):
        c = _Reader()
        c.series['caption'] = ''
        c.books['30']['description'] = ('序言<br>见<a href="https://example.org/private">链接</a>'
                                        '<script>未显示的信息</script>')
        info = pixiv_novel.resolve(c, ('novel', '30'))
        self.assertEqual('序言\n见链接', info['description'])
        self.assertEqual(['随笔', '茶'], info['tags'])
        c.series.update(isMasked=True, caption='不可见简介', tags=['不可见标签'])
        info = pixiv_novel.resolve(c, ('novel', '30'))
        self.assertEqual(['随笔', '茶'], info['tags'])
        file = io.BytesIO()
        pixiv_novel.write_txt(c, info, file)
        self.assertNotIn('不可见', file.getvalue().decode())
        self.assertNotIn('未显示的信息', file.getvalue().decode())
        self.assertNotIn('example.org', file.getvalue().decode())

    def test_empty_series_description_does_not_use_chapter_notes(self):
        c = _Reader(('98', '75', '85', '44', '11', '72'))
        c.series.update(caption='', description='这不是系列简介')
        info = pixiv_novel.resolve(c, ('series', '30'))
        self.assertEqual('', info['description'])
        file = io.BytesIO()
        pixiv_novel.write_txt(c, info, file)
        txt = file.getvalue().decode()
        self.assertIn('标签：四季、原创', txt)
        self.assertNotIn('简介', txt)
        self.assertNotIn('单篇：', txt)
        self.assertEqual(6, txt.count('本章正文'))

    def test_series_order_uses_directory_not_chapter_numbers_or_navigation_direction(self):
        c = _Reader()
        # 目录可倒序。单篇导航可能按相反方向命名，章节序号也可能不连续。
        c.titles.reverse()
        c.books['30']['seriesNavData'].update(order=0, prev={'id': 11, 'available': True})
        c.books['11']['seriesNavData'].update(order='50', prev={'id': 28}, next={'id': 30})
        c.books['28']['seriesNavData'].update(order=8, next={'id': '11'})
        info = pixiv_novel.resolve(c, ('series', '30'))
        file = io.BytesIO()
        pixiv_novel.write_txt(c, info, file)
        txt = file.getvalue().decode()
        self.assertLess(txt.index('本章正文30'), txt.index('本章正文11'))
        self.assertLess(txt.index('本章正文11'), txt.index('本章正文28'))

    def test_series_order_and_progress(self):
        c = _Reader()
        for i, row in enumerate(c.titles, 1):
            row['order'] = i
        c.titles.reverse()
        info = pixiv_novel.resolve(c, ('series', '30'))
        self.assertEqual(3, info['vd_novel']['count'])
        self.assertEqual(['四季', '原创'], info['tags'])
        self.assertNotIn('本章正文', json.dumps(info, ensure_ascii=False))
        self.assertFalse(any(f'/ajax/novel/{n}' in c.calls for n in c.books))
        file = io.BytesIO()
        progress = []
        pixiv_novel.write_txt(c, info, file, progress=lambda i, n: progress.append((i, n)))
        txt = file.getvalue().decode()
        self.assertIn('小林', txt)
        self.assertEqual(1, txt.count('标签：四季、原创'))
        self.assertEqual(1, txt.count('散记\n四季\n茶 & 风'))
        self.assertNotIn('<br', txt)
        self.assertLess(txt.index('作者'), txt.index('标签'))
        self.assertLess(txt.index('简介'), txt.index('第 1 章'))
        self.assertEqual(3, txt.count('本章正文'))
        self.assertLess(txt.index('本章正文30'), txt.index('本章正文11'))
        self.assertLess(txt.index('本章正文11'), txt.index('本章正文28'))
        self.assertEqual([(1, 3), (2, 3), (3, 3)], progress)

    def test_long_series_uses_project_entry_and_includes_last_chapter(self):
        c = _Reader([str(8000 - i) for i in range(1001)])
        info = pixiv.resolve(c, pixiv.match('https://www.pixiv.net/novel/series/30'))
        self.assertEqual(c.uid, info['vd_pixiv_uid'])
        self.assertEqual(1001, info['vd_novel']['count'])
        self.assertNotIn('本章正文', json.dumps(info, ensure_ascii=False))
        file = io.BytesIO()
        pixiv_novel.write_txt(c, info, file)
        txt = file.getvalue().decode()
        self.assertEqual(1001, txt.count('本章正文'))
        self.assertTrue(txt.rstrip().endswith('本章正文7000'))

    def test_paged_when_light_directory_is_short(self):
        ids = [str(200 - i) for i in range(35)]
        c = _Reader(ids)
        c.titles = c.titles[:10]
        for start in (0, 30):
            rows = [{'id': n, 'series': {'contentOrder': i + 1}} for i, n in enumerate(ids[start:start+30], start)]
            c.pages[start] = {'page': {'seriesContents': rows}}
        info = pixiv_novel.resolve(c, ('series', '30'))
        file = io.BytesIO()
        pixiv_novel.write_txt(c, info, file)
        self.assertEqual(35, file.getvalue().decode().count('本章正文'))
        c.pages[30]['thumbnails'] = {'novel': [{'id': ids[-1], 'isMasked': True}]}
        with self.assertRaises(PixivError):
            pixiv_novel.resolve(c, ('series', '30'))
        c.pages[30]['thumbnails'] = {'novel': {'id': ids[-1], 'isMasked': True}}
        with self.assertRaises(PixivError):
            pixiv_novel.resolve(c, ('series', '30'))
        c.pages[30] = c.pages[0]
        with self.assertRaises(PixivError):
            pixiv_novel.resolve(c, ('series', '30'))

    def test_restricted_titles_are_not_fetched(self):
        for bad in ({'available': False}, {'isMasked': True}, {'isPaid': True}, {'id': '30'}, {'id': ''}):
            with self.subTest(bad=bad):
                c = _Reader()
                c.titles[1].update(bad)
                with self.assertRaises(PixivError):
                    pixiv_novel.resolve(c, ('series', '30'))
                self.assertNotIn('/ajax/novel/11', c.calls)

    def test_recheck_access_and_identity(self):
        for bad in ({'isUnlisted': True}, {'isMasked': True}, {'isUnavailable': True}, {'isVisible': False},
                    {'restrict': 1}, {'isPaid': True}, {'isFree': False}, {'title': '-----'},
                    {'isPreview': True}, {'available': False}, {'id': '55'}, {'content': ''}, {'pageCount': 3},
                    {'userId': '88'}, {'seriesNavData': {'seriesId': 30, 'order': 2, 'next': {'id': '99'}}},
                    {'seriesNavData': {'seriesId': 30, 'isMasked': True}},
                    {'seriesNavData': {'seriesId': 30, 'order': 2, 'prev': {'id': '30', 'available': False}}},
                    {'seriesNavData': {'seriesId': 31}}, {'seriesNavData': {'seriesId': 30, 'prev': {'id': '11'}}}):
            with self.subTest(bad=bad):
                c = _Reader()
                info = pixiv_novel.resolve(c, ('series', '30'))
                c.books['11'].update(bad)
                file = io.BytesIO()
                with self.assertRaises(PixivError):
                    pixiv_novel.write_txt(c, info, file)
                self.assertNotIn('本章正文11', file.getvalue().decode())
                self.assertNotIn('/ajax/novel/28', c.calls)

    def test_cancel_and_changed_series(self):
        c = _Reader()
        info = pixiv_novel.resolve(c, ('series', '30'))
        done = []
        with self.assertRaises(InterruptedError):
            pixiv_novel.write_txt(c, info, io.BytesIO(), progress=lambda i, n: done.append(i), should_stop=lambda: bool(done))
        self.assertEqual([1], done)
        self.assertNotIn('/ajax/novel/11', c.calls)
        c.series['publishedContentCount'] = 2
        c.titles.pop()
        with self.assertRaises(PixivError):
            pixiv_novel.write_txt(c, info, io.BytesIO())

    def test_series_changes_while_reading(self):
        c = _Reader()
        info = pixiv_novel.resolve(c, ('series', '30'))
        done = []

        def changed(i, n):
            done.append(i)
            if i == 2:
                c.titles[1]['id'] = '22'

        with self.assertRaises(PixivError):
            pixiv_novel.write_txt(c, info, io.BytesIO(), progress=changed)
        self.assertEqual([1, 2], done)

    def test_restricted_catalog_does_not_retry_another_route(self):
        c = _Reader()
        original = c.get

        def restricted(path, params=None):
            if path.endswith('/content_titles'):
                raise PixivError('登录已过期')
            return original(path, params)

        c.get = restricted
        with self.assertRaisesRegex(PixivError, '登录已过期'):
            pixiv_novel.resolve(c, ('series', '30'))
        self.assertEqual(['/ajax/novel/series/30'], c.calls)

    def test_short_write_never_reports_success(self):
        class ShortWrite(io.BytesIO):
            def write(self, data):
                return super().write(data[:-1])

        c = _Reader()
        info = pixiv_novel.resolve(c, ('novel', '30'))
        done = []
        with self.assertRaises(OSError):
            pixiv_novel.write_txt(c, info, ShortWrite(), progress=lambda i, n: done.append(i))
        self.assertFalse(done)

    def test_lost_login_and_tampered_task(self):
        c = _Reader()
        info = pixiv_novel.resolve(c, ('novel', '30'))
        c.calls.clear()
        c.uid = ''
        with self.assertRaises(PixivLoginRequired):
            pixiv_novel.write_txt(c, info, io.BytesIO())
        c.uid = '567'
        info['vd_pixiv_uid'] = '568'
        with self.assertRaises(PixivLoginRequired):
            pixiv_novel.write_txt(c, info, io.BytesIO())
        info['vd_pixiv_uid'] = c.uid
        info['vd_novel']['id'] = '../123'
        with self.assertRaises(PixivError):
            pixiv_novel.write_txt(c, info, io.BytesIO())
        self.assertFalse(c.calls)

    def test_expired_login_between_chapters_keeps_login_prompt(self):
        c = _Reader()
        info = pixiv_novel.resolve(c, ('series', '30'))
        original = c.get

        def expires(path, params=None):
            if path == '/ajax/novel/11':
                raise PixivLoginRequired('登录状态已改变')
            return original(path, params)

        c.get = expires
        with self.assertRaises(PixivLoginRequired):
            pixiv_novel.write_txt(c, info, io.BytesIO())
        self.assertNotIn('/ajax/novel/28', c.calls)


@needs('yt_dlp')
class PixivNovelDesktopTest(unittest.TestCase):
    """沿用真实的任务管理、取名、临时文件和交付代码。只替换登录和网页响应。"""

    def setUp(self):
        self.reader = _Reader()
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=_TMP)))
        self.enterContext(mock.patch.object(core, 'site_cookies_fresh', return_value=None))
        ydl = core.yt().YoutubeDL
        self.enterContext(mock.patch.object(ydl, 'urlopen', side_effect=AssertionError('不得联网')))
        self.reader.ydl = self.enterContext(ydl({'quiet': True, 'noprogress': True}))
        self.enterContext(mock.patch.object(pixiv, 'PixivClient', return_value=nullcontext(self.reader)))
        self.stages = []
        self.pause_once = False
        self.manager = core.DownloadManager(core_settings, self.update, lambda *_: None)

    def update(self, task):
        self.stages.append(task.stage)
        if self.pause_once and '1/3' in task.stage:
            self.pause_once = False
            self.manager.pause(task)

    def task(self, kind='series'):
        info = pixiv.resolve(self.reader, (kind, '30'))
        options = core.build_options(info)
        video = core.ParsedVideo(info['webpage_url'], info, info['title'], 'Pixiv', 0, info['uploader'], options)
        task = core.DownloadTask(video, options[0], str(self.folder))
        task.status = core.RUNNING
        return task

    def files(self):
        # 包含 .vd-... 下面的临时文件，不能只看用户最后会看到的名字。
        return {p for p in self.folder.rglob('*') if p.is_file()}

    def download(self, task):
        self.manager._download(task)
        self.assertEqual(core.DONE, task.status, task.error)
        path = Path(task.filepath)
        self.assertEqual('.txt', path.suffix)
        self.assertEqual(self.folder, path.parent)
        self.assertEqual(path.stat().st_size, task.total)
        self.assertEqual(task.total, task.downloaded)
        self.assertEqual(1, len(task.outputs))
        self.assertEqual('text', task.outputs[0]['kind'])
        return path

    def test_single_and_series_publish_one_file_each(self):
        for kind, n, tags in [('novel', 1, '随笔、茶'), ('series', 3, '四季、原创')]:
            with self.subTest(kind=kind):
                path = self.download(self.task(kind))
                txt = path.read_text(encoding='utf-8')
                self.assertEqual(n, txt.count('本章正文'))
                self.assertIn('标签：' + tags, txt)
                self.assertTrue(any(f'{n}/{n}' in stage for stage in self.stages))
        self.assertEqual(2, len(self.files()))

    def test_pause_removes_partial_and_resume_restarts_cleanly(self):
        task = self.task()
        self.pause_once = True
        self.manager._download(task)
        self.assertEqual(core.PAUSED, task.status)
        self.assertFalse(task.filepath)
        self.assertFalse(self.files())
        self.assertNotIn('/ajax/novel/11', self.reader.calls)
        task.status, task._stop = core.RUNNING, None
        path = self.download(task)
        self.assertEqual(3, path.read_text(encoding='utf-8').count('本章正文'))
        self.assertEqual({path}, self.files())

    def test_second_chapter_restricted_does_not_leave_buffered_first_chapter(self):
        task = self.task()
        self.reader.books['11']['isUnavailable'] = True
        self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertIn('第 2 章', task.error)
        self.assertFalse(task.filepath)
        self.assertFalse(task.outputs)
        self.assertFalse(self.files())

    def test_existing_same_name_is_not_overwritten(self):
        first = self.download(self.task())
        first.write_bytes(b'existing')
        second = self.download(self.task())
        self.assertNotEqual(first, second)
        self.assertEqual(b'existing', first.read_bytes())
        self.assertIn('本章正文28', second.read_text(encoding='utf-8'))
        self.assertEqual({first, second}, self.files())

    def test_restore_mid_chapter_after_exit_restarts_once_and_preserves_foreign_edits(self):
        from app import task_store
        for edited in (False, True):
            with self.subTest(edited=edited):
                task = self.task()
                info = task.video.info
                target = self.reader.ydl.prepare_filename({**info, 'ext': 'txt'},
                                                          outtmpl=self.manager._outtmpl(task, core_settings()))
                partial = Path(task.files.temp(target))
                partial.write_bytes(b'incomplete')
                task.downloaded, task.progress = 10, 0.7
                snapshot = json.loads(json.dumps(task_store._snapshot([task])))
                if edited:
                    partial.write_bytes(b'local changes')
                with mock.patch.object(task_store.config, 'read_json', return_value=snapshot):
                    again, = task_store.load()
                self.assertEqual(core.PAUSED, again.status)
                again.status = core.RUNNING
                path = self.download(again)
                self.assertEqual(3, path.read_text(encoding='utf-8').count('本章正文'))
                if edited:
                    self.assertEqual(b'local changes', partial.read_bytes())
                else:
                    self.assertFalse(partial.exists())

    def test_logout_pauses_only_pixiv_before_more_requests(self):
        running, queued, other = self.task(), self.task(), self.task()
        queued.status = other.status = core.QUEUED
        other.video.info = {'extractor_key': 'Generic'}
        self.manager.tasks.extend([running, queued, other])
        self.manager.pause_pixiv()
        self.assertEqual('pause', running._stop)
        self.assertEqual(core.PAUSED, queued.status)
        self.assertEqual(core.QUEUED, other.status)
        self.manager._download(running)
        self.assertEqual(core.PAUSED, running.status)
        self.assertFalse(self.files())
