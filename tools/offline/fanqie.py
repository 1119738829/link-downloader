"""番茄网页试读和会员整本。用合成页面核对请求范围及实际保存的 TXT 和 EPUB。"""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests

from app import core, explain, fanqie, site_login, task_store
from . import _TMP
from .support import core_settings
from app.pacing import turn as real_turn

_SITE = 'https://fanqienovel.com'
_BOOK = _SITE + '/page/100?enter_from=stack-room'
_SINGLE = _SITE + '/reader/21'
_PHOTO = 'http://p3-reading-sign.fqnovelpic.com/demo.jpeg?secret=notpublic'
_ILLUSTRATED = ('<p>甲</p><div data-fanqie-type="image" source="user"><p class="picture" group-id="1">'
                f'<img src="{_PHOTO}" width="50" height="60" alt=""/></p>'
                '<p class="pictureDesc" group-id="1">图注</p></div><p>乙</p>')
_VISIBLE_IMAGE = ("<p>甲</p><div data-fanqie-type='image' source='user'><p class='picture' group-id='1'>"
                  f"<img src='{_PHOTO}' width='50' height='60' alt /></p>"
                  "<p class='pictureDesc' group-id='1'>图注</p></div><p>乙</p>")


class FanqieTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(fanqie, '_not_before', 0.0))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=_TMP)))
        self.urls = []
        self.rows = [dict(itemId=n, needPay=0, isChapterLock=False, isPaidStory=False, isPaidPublication=False)
                     for n in ('21', '12', '33', '44')]
        self.rows[2]['isChapterLock'] = True
        self.book = dict(bookName='山谷', bookId='100', author='小林')
        self.directory = dict(self.book, chapterTotal=4, chapterListWithVolume=[self.rows[:1], self.rows[1:]])
        self.chapters = {c['itemId']: dict(self.book, **c, title='章节' + c['itemId'],
                                         content='<p>\ue3e9山间 &amp; 林中</p><p>听雨</p>') for c in self.rows}
        self.visible = True
        self.css = 'url(https://example.org/dc027189e0ba4cd.woff)'
        self.enterContext(mock.patch('requests.Session.get', side_effect=self.read))
        self.enterContext(mock.patch('app.pacing.turn', return_value=0))
        self.enterContext(mock.patch('app.pacing.wait', return_value=None))
        self.manager = core.DownloadManager(core_settings, lambda t: None, lambda *_: None)

    def read(self, url, **kwargs):
        self.urls.append(url)
        page = ''
        if url == _SITE + '/page/100':
            state = dict(page=self.directory)
        else:
            chapter = self.chapters[url.rsplit('/', 1)[1]]
            if self.visible:
                page = '<div class="muye-reader-content noselect"><div>' + chapter['content'] + '</div></div>'
            state = dict(reader=dict(chapterData=chapter), common=dict(css=self.css))
        page += '<script>window.__INITIAL_STATE__=' + json.dumps(state)[:-1] + ',"libra":undefined};</script>'
        return SimpleNamespace(status_code=200, content=page.encode())

    def test_whole_book_parse_cache_and_account(self):
        from app.parse_cache import ParseCache
        marks = {fanqie.DOMAIN: 11}
        cache = ParseCache(str(self.folder / 'parsed.db'), lambda: 10080, lambda: marks)
        self.addCleanup(cache.close)
        cache.load()
        parser = core.Parser(core_settings, lambda *_: None)
        parser.cache = cache
        videos = []
        def parse():
            parser._run(_BOOK, lambda u, v: videos.append(v), lambda *args: self.fail(str(args)), None)
        parse()
        self.assertFalse(cache.has(_BOOK), '不缓存试读目录')
        self.rows[2]['isChapterLock'] = False
        parse()
        self.assertTrue(cache.has(_BOOK, fresh=True), '完整目录未写入解析缓存')
        with mock.patch('app.parse_cache.time.time', return_value=cache.get(_BOOK).at + 6 * 86400):
            hit = cache.get(_BOOK.partition('?')[0])
            self.assertEqual(hit.videos[0][0]['vd_novel']['chapters'], ['21', '12', '33', '44'])
            self.assertNotIn('听雨', str(hit))
        with mock.patch('app.parse_cache.time.time', return_value=cache.get(_BOOK).at + 7 * 86400):
            self.assertFalse(cache.has(_BOOK))
        marks[fanqie.DOMAIN] = 22
        self.assertIsNone(cache.get(_BOOK))

    def test_android_directory_recall(self):
        from testkit import BRIDGE
        from app.history import History
        from app.parse_cache import ParseCache
        sys.path.insert(0, BRIDGE)
        self.addCleanup(sys.path.remove, BRIDGE)
        import android_bridge as b
        import parse_results
        history = History(str(self.folder / 'history.db'))
        self.addCleanup(history.conn.close)
        cache = ParseCache(str(self.folder / 'parsed.db'), lambda: 1440)
        cache.load()
        self.addCleanup(cache.close)
        self.enterContext(mock.patch.object(b, '_core', core))
        self.enterContext(mock.patch.object(b, '_history', history))
        self.enterContext(mock.patch.object(b, '_parsed', cache))
        self.rows[2]['isChapterLock'] = False
        parsed = json.loads(b.parse(_BOOK))
        self.addCleanup(parse_results.release_result, parsed['key'])
        self.assertTrue(cache.has(_BOOK), '手机版解析完成后未保存目录')
        self.urls.clear()
        recovered = json.loads(b.recall(_BOOK, True, True))
        self.addCleanup(parse_results.release_result, recovered['key'])
        self.assertGreater(recovered['cached'], 0)
        self.assertEqual(recovered['options'], parsed['options'])
        self.assertEqual([], self.urls)

    def test_append_new_chapter_only_when_both_directories_are_full(self):
        self.rows[2]['isChapterLock'] = False
        self.chapters['33']['isChapterLock'] = False
        for ext in ('txt', 'epub'):
            with self.subTest(ext=ext):
                with mock.patch.dict(self.directory, chapterListWithVolume=[self.rows[:3]], chapterTotal=3):
                    info = fanqie.resolve(('page', '100'), core_settings())
                with mock.patch.dict(self.rows[-1], isChapterLock=True), self.assertRaises(fanqie.FanqieError):
                    fanqie.save(core_settings(), info, io.BytesIO(), ext)
                with mock.patch.dict(self.directory, chapterListWithVolume=[self.rows[::-1]]), self.assertRaises(fanqie.FanqieError):
                    fanqie.save(core_settings(), info, io.BytesIO(), ext)
                out = io.BytesIO()
                _, note = fanqie.save(core_settings(), info, out, ext)
                self.assertIn('共 4 章', note)
                self.assertEqual(4, info['vd_novel']['count'])
                self.assertIn('44', info['vd_novel']['chapters'])
                self.assertGreater(out.tell(), 0)

    def task(self, url=_BOOK, ext='txt'):
        videos = []
        parser = core.Parser(core_settings, lambda *_: None)
        parser._run(url, lambda u, v: videos.append(v), lambda *args: self.fail(str(args)), None)
        v, = videos
        self.assertEqual('番茄小说', v.platform)
        self.assertEqual([('txt', 'text'), ('epub', 'text')], [(o.format, o.kind) for o in v.options])
        self.assertNotEqual(v.options[0].tag, v.options[1].tag)
        option = next(o for o in v.options if o.format == ext)
        v.info = task_store.slim_info(v.info, option)
        self.assertNotIn('听雨', str(v.info))
        task = core.DownloadTask(v, option, str(self.folder))
        task.status = core.RUNNING
        return task

    def epub(self, url=_BOOK):
        from .pixiv_epub import Book
        task = self.task(url, 'epub')
        self.manager._download(task)
        self.assertEqual(core.DONE, task.status, task.error)
        file = Path(task.filepath)
        self.assertEqual('.epub', file.suffix)
        self.assertEqual(file.stat().st_size, task.total)
        book = Book(self, file.read_bytes())
        self.addCleanup(book.zip.close)
        return task, book

    def test_illustration_txt_keeps_caption_without_request_or_placeholder(self):
        self.chapters['21']['content'] = _ILLUSTRATED + '<p>［插图］</p>'
        task = self.task(_SINGLE)
        self.manager._download(task)
        self.assertEqual(core.DONE, task.status, task.error)
        text = Path(task.filepath).read_text(encoding='utf-8').partition('章节21')[2]
        self.assertEqual(['甲', '图注', '乙', '［插图］'], [line for line in text.splitlines() if line.strip()])
        self.assertEqual({_SINGLE}, set(self.urls))

    def test_illustration_with_single_quotes_and_bare_alt_in_second_chapter(self):
        self.chapters['12']['content'] = _ILLUSTRATED * 2

        def read(url, **kwargs):
            page = self.read(url)
            page.content = page.content.replace(_ILLUSTRATED.encode(), _VISIBLE_IMAGE.encode())
            return page

        task = self.task()
        with mock.patch('requests.Session.get', side_effect=read):
            self.manager._download(task)
        self.assertEqual(core.DONE, task.status, task.error)
        text = Path(task.filepath).read_text(encoding='utf-8').partition('章节12')[2]
        self.assertEqual(['甲', '图注', '乙'] * 2, [line for line in text.splitlines() if line.strip()])

    def test_illustration_quote_compatibility_preserves_text_and_source_checks(self):
        visible = _VISIBLE_IMAGE.replace('图注', "图'注")
        content = _ILLUSTRATED.replace('图注', "图'注")
        page = '<div class="muye-reader-content"><div>' + visible + '</div></div>'
        photos = {}
        self.assertEqual("甲\n\n［插图］\n\n图'注\n\n乙", fanqie._body(page, content, '', photos))
        self.assertEqual({1: _PHOTO}, photos)
        for other in (content.replace("图'注", '图"注'), content.replace(_PHOTO, _PHOTO + '2'),
                      content.replace('乙', '丙'), content.replace('alt=""', 'alt="丙"')):
            with self.subTest(other=other), self.assertRaises(fanqie.FanqieError):
                fanqie._body(page, other, '')

    def test_illustration_epub_restores_inline_photo_before_caption_without_refetch(self):
        from .pixiv_epub import Book, PNG
        self.sign_in()
        self.chapters['21']['content'] = _ILLUSTRATED
        task = self.task(ext='epub')
        photos = []

        def request(session, url, **kwargs):
            if url.startswith(_SITE + '/'):
                return self.read(url)
            photos.append((url, list(session.cookies), kwargs.get('allow_redirects')))
            response = requests.Response()
            response.status_code, response.raw = 200, io.BytesIO(PNG)
            return response

        with mock.patch('requests.Session.get', request):
            with mock.patch.dict(self.chapters['12'], content=''):
                self.manager._download(task)
            self.assertEqual(core.FAILED, task.status)
            self.assertIn('第 2 章', task.error)
            self.assertEqual(1, task_store.save([task]))
            self.assertNotIn('notpublic', Path(task_store.PATH).read_text(encoding='utf-8'))
            restored, = task_store.load()
            self.urls.clear()
            self.resume(restored)
        self.assertNotIn(_SINGLE, self.urls)
        self.assertEqual([(_PHOTO.replace('http:', 'https:'), [], False)], photos)
        book = Book(self, Path(restored.filepath).read_bytes())
        self.addCleanup(book.zip.close)
        image, = book.xml('book/c0001.xhtml').findall('.//{*}img')
        self.assertEqual(PNG, book.zip.read('book/' + image.get('src')))
        text = book.text['c0001.xhtml']
        self.assertLess(text.index('甲'), text.index('<img'))
        self.assertLess(text.index('<img'), text.index('图注'))
        self.assertLess(text.index('图注'), text.index('乙'))
        for name in book.zip.namelist():
            self.assertNotIn(b'notpublic', book.zip.read(name))

    def test_illustration_unavailable_stops_epub_before_caching_incomplete_chapter(self):
        self.chapters['12']['content'] = _ILLUSTRATED
        task = self.task(ext='epub')

        def request(url, **kwargs):
            if url.startswith(_SITE + '/'):
                return self.read(url)
            raise requests.ConnectionError(url)

        with mock.patch('requests.Session.get', side_effect=request):
            self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertIn('第 2 章', task.error)
        self.assertIn('插图', task.error)
        self.assertNotIn('notpublic', task.error)
        self.assertIsNotNone(task.novel_cache.read('100', '21'))
        self.assertIsNone(task.novel_cache.read('100', '12'))
        self.assertFalse(list(self.folder.rglob('*.epub')))

    def test_illustration_rejects_locked_or_mismatched_body(self):
        self.chapters['21']['content'] = _ILLUSTRATED
        with mock.patch.dict(self.chapters['21'], isChapterLock=True), self.assertRaises(fanqie.LoginRequired):
            fanqie.resolve(('reader', '21'), core_settings())
        page = self.read(_SINGLE)
        page.content = page.content.replace('<p>乙</p>'.encode(), '<p>丙</p>'.encode(), 1)
        with mock.patch('requests.Session.get', return_value=page), self.assertRaises(fanqie.FanqieError):
            fanqie.resolve(('reader', '21'), core_settings())

    def test_illustration_untrusted_host_is_never_contacted(self):
        self.chapters['21']['content'] = _ILLUSTRATED.replace('fqnovelpic.com', 'fqnovelpic.com.example.org')
        task = self.task(ext='epub')
        self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertIn('插图', task.error)
        self.assertTrue(all(url.startswith(_SITE + '/') for url in self.urls))

    def test_member_epub_embeds_cover_description_and_both_directories(self):
        from .pixiv_epub import PNG
        self.sign_in()
        cover = 'https://p3-novel-sign.byteimg.com/novel-pic/book.image?temporary=expires'
        self.directory.update(thumbUrl=cover, abstract='山 < 雨 & 风\n第二行')
        self.chapters['21']['content'] = '<p>保留 [newpage] &amp; [b:原文]</p><p>下一段</p>'
        sent = []

        def request(session, url, **kwargs):
            if url != cover:
                return self.read(url)
            sent.append((list(session.cookies), kwargs['allow_redirects']))
            response = requests.Response()
            response.status_code = 200
            response.raw = io.BytesIO(PNG)
            return response

        with mock.patch('requests.Session.get', request):
            task, book = self.epub()
        self.assertEqual([([], False)], sent)
        self.assertEqual('EPUB · 4 章', task.tag)
        self.assertEqual(['山谷'], book.meta['title'])
        self.assertEqual(['小林'], book.meta['creator'])
        self.assertEqual(['zh-Hans'], book.meta['language'])
        self.assertEqual([self.directory['abstract']], book.meta['description'])
        self.assertIn('山 < 雨 & 风', book.read('info.xhtml'))
        self.assertIn('第二行', book.read('info.xhtml'))
        self.assertEqual('cover-image', book.items['img-cover'].get('properties'))
        self.assertEqual(PNG, book.zip.read('book/img/cover.png'))
        self.assertIn('img/cover.png', book.text['cover.xhtml'])
        self.assertEqual(['cover.xhtml', 'info.xhtml', 'nav.xhtml'], book.spine[:3])
        self.assertEqual(['封面', '作品简介', '章节21', '章节12', '章节33', '章节44'], book.toc())
        self.assertEqual([p for p in book.spine if p != 'nav.xhtml'],
                         [p.get('src') for p in book.xml('book/toc.ncx').iterfind('.//{*}content')])
        self.assertIn('保留 [newpage] & [b:原文]', book.read(book.spine[3]))
        for name in book.zip.namelist():
            self.assertNotIn(b'test-session', book.zip.read(name))
            self.assertNotIn(b'temporary=expires', book.zip.read(name))

    def test_epub_preview_and_single_keep_only_permitted_chapters(self):
        self.directory.update(abstract='书籍简介', thumbUrl='https://example.com/cover.jpg')
        task, book = self.epub()
        self.assertEqual('试读 EPUB · 2 章（共 4 章）', task.tag)
        self.assertIn('未取得封面', task.note)
        self.assertNotIn('img-cover', book.items)
        self.assertEqual(['作品简介', '章节21', '章节12'], book.toc())
        self.assertNotIn(_SITE + '/reader/33', self.urls)
        self.urls.clear()
        task, book = self.epub(_SINGLE)
        self.assertEqual('EPUB', task.tag)
        self.assertEqual(['作品简介', '章节21'], book.toc())
        self.assertIn('书籍简介', book.read('info.xhtml'))
        self.assertTrue(all(u in (_SINGLE, _SITE + '/page/100') for u in self.urls))

    def test_epub_losing_access_discards_the_zip(self):
        self.sign_in()
        task = self.task(ext='epub')
        self.chapters['33']['isChapterLock'] = True
        self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertFalse(any(p.is_file() for p in self.folder.rglob('*')))

    def test_unknown_font_retries_only_the_affected_page_once(self):
        def page(url, **kwargs):
            self.css = 'different.woff' if url == _SINGLE and url not in self.urls else 'url(/dc027189e0ba4cd.woff)'
            return self.read(url, **kwargs)

        with mock.patch('requests.Session.get', side_effect=page):
            _, book = self.epub()
        self.assertIn('在山间 & 林中', book.read('c0001.xhtml'))
        self.assertEqual([_SINGLE, _SINGLE, _SITE + '/reader/12'], [u for u in self.urls if '/reader/' in u])
        self.urls.clear()
        self.css = 'different.woff'
        with self.assertRaises(fanqie.FanqieError):
            fanqie.resolve(('reader', '21'), core_settings())
        self.assertEqual([_SINGLE, _SINGLE], self.urls)

    def test_font_retry_rechecks_access(self):
        task = self.task(ext='epub')
        self.css = 'different.woff'
        with mock.patch('app.pacing.wait', side_effect=lambda _: self.chapters['21'].update(isChapterLock=True)):
            self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertIn('阅读权限', task.error)
        self.assertFalse(any(p.is_file() for p in self.folder.rglob('*')))

    def test_missing_or_unusable_metadata_never_saves_html_as_cover(self):
        self.directory.update(abstract=None, thumbUrl={}, thumbUri='https://p3-novel-sign.byteimg.com/unavailable')

        def request(url, **kwargs):
            if url != self.directory['thumbUri']:
                return self.read(url)
            response = requests.Response()
            response.status_code = 200
            response.raw = io.BytesIO(b'<html>login required</html>')
            return response

        with mock.patch('requests.Session.get', side_effect=request):
            task, book = self.epub()
        self.assertIn('未取得封面', task.note)
        self.assertIn('未提供简介', task.note)
        self.assertNotIn('img-cover', book.items)
        self.assertNotIn('description', book.meta)
        self.assertNotIn('login required', book.read('info.xhtml'))

    def test_only_contiguous_public_chapters_in_directory_order(self):
        task = self.task()
        self.assertIn('试读 2 章', task.option.label)
        self.assertIn('其余 2 章', core.preview_note(task.video.info))
        self.manager._download(task)
        self.assertEqual(core.DONE, task.status, task.error)
        text = Path(task.filepath).read_text(encoding='utf-8')
        self.assertLess(text.index('章节21'), text.index('章节12'))
        self.assertEqual(2, text.count('在山间 & 林中\n\n听雨'))
        self.assertNotIn('章节33', text)
        self.assertEqual([_SINGLE, _SITE + '/reader/12'], [u for u in self.urls if '/reader/' in u])

    def test_single_chapter_and_url_scope(self):
        for url in (_SITE + '.example.org/reader/21', _SITE + '/reader/21/x', _SITE + '@example.org/page/100'):
            self.assertIsNone(fanqie.match(url))
        task = self.task(_SINGLE + '?source=test')
        self.manager._download(task)
        self.assertEqual(core.DONE, task.status, task.error)
        self.assertIn('章节21', Path(task.filepath).read_text(encoding='utf-8'))
        self.assertEqual({_SINGLE}, set(self.urls))

    def sign_in(self):
        self.rows[2]['isChapterLock'] = self.chapters['33']['isChapterLock'] = False
        cookie = site_login._to_cookie(dict(name='sessionid', value='test-session', domain='.fanqienovel.com', secure=True))
        other = site_login._to_cookie(dict(name='other', value='wrong-site', domain='.example.com'))
        return self.enterContext(mock.patch('app.secure_store.load_cookies', return_value=[cookie, other]))

    def test_member_full_book_uses_only_site_cookies_and_keeps_body_out_of_metadata(self):
        self.sign_in()
        self.chapters['33']['content'] = '<p>undefined 是正文中的单词</p>'
        sent = []

        def request(session, url, **kwargs):
            sent.append((url, list(session.cookies.keys()), kwargs.get('allow_redirects')))
            return self.read(url)

        with mock.patch('requests.Session.get', request):
            task = self.task()
            self.assertEqual('整本 4 章 TXT', task.option.label)
            self.assertNotIn('试读', task.video.title)
            self.assertNotIn('test-session', str(task.video.info))
            self.assertFalse(core.preview_note(task.video.info))
            self.manager._download(task)
        self.assertEqual(core.DONE, task.status, task.error)
        self.assertTrue(all(names == ['sessionid'] and redirect is False for _, names, redirect in sent))
        txt = Path(task.filepath).read_text(encoding='utf-8')
        self.assertIn('整本 · 共 4 章', txt)
        self.assertIn('undefined 是正文中的单词', txt)
        self.assertEqual(['章节21', '章节12', '章节33', '章节44'],
                         [line for line in txt.splitlines() if line.startswith('章节')])
        self.assertNotIn('test-session', txt)

    def test_logout_stops_after_current_chapter_and_never_publishes_partial_file(self):
        cookies = self.sign_in()
        task = self.task()
        def logout(t):
            if '1/4' in t.stage:
                cookies.return_value = []

        self.manager.on_update = logout
        self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertIn('退出', task.error)
        self.assertEqual([_SINGLE], [u for u in self.urls if '/reader/' in u])
        self.assertFalse(any(p.is_file() for p in self.folder.rglob('*')))

    def test_expiry_cannot_replace_full_book_with_trial(self):
        self.sign_in()
        task = self.task()
        self.rows[2]['isChapterLock'] = True
        self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertFalse(any('/reader/' in u for u in self.urls))
        self.assertFalse(any(p.is_file() for p in self.folder.rglob('*')))

    def test_locked_reader_offers_site_login(self):
        problems = []
        parser = core.Parser(core_settings, lambda *_: None)
        parser._run(_SITE + '/reader/33', lambda *_: self.fail('不得下载锁定的片段'),
                    lambda u, why, raw: problems.append(why), None)
        why, = problems
        self.assertEqual((explain.LOGIN, 'fanqienovel.com'), (why.act, why.site))
        self.assertIn(site_login.get(why.site), site_login.listed())

    def test_changed_directory_before_publish_rejects_entire_book(self):
        self.sign_in()
        task = self.task()
        def changed(t):
            if '4/4' in t.stage:
                self.rows[0]['itemId'] = '27'

        self.manager.on_update = changed
        self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertFalse(any(p.is_file() for p in self.folder.rglob('*')))

    def test_missing_permission_login_or_new_font_rejects_chapter(self):
        for change in (dict(isChapterLock=True), dict(needPay=1), dict(isPaidStory=True),
                       dict(isPaidPublication=True), dict(isChapterLock=None), dict(content='<p>\ue3f6</p>')):
            with self.subTest(change=change), mock.patch.dict(self.chapters['21'], change):
                with self.assertRaises(fanqie.FanqieError):
                    fanqie.resolve(('reader', '21'), core_settings())
        self.css = 'other.woff'
        with self.assertRaises(fanqie.FanqieError):
            fanqie.resolve(('reader', '21'), core_settings())
        self.visible = False
        self.chapters['21']['content'] = '<p>仅脚本中的文字</p>'
        with self.assertRaises(fanqie.FanqieError):
            fanqie.resolve(('reader', '21'), core_settings())

    def test_permission_changed_or_wrong_book_leaves_no_file(self):
        for change in (dict(isChapterLock=True), dict(bookId='900')):
            task = self.task()
            with self.subTest(change=change), mock.patch.dict(self.chapters['12'], change):
                self.manager._download(task)
                self.assertEqual(core.FAILED, task.status)
                self.assertFalse(any(p.is_file() for p in self.folder.rglob('*')))

    def test_changed_directory_never_requests_new_chapter(self):
        task = self.task()
        self.rows[1]['itemId'] = '88'
        self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertFalse(any('/reader/' in u for u in self.urls))

    def test_pause_stops_before_next_chapter(self):
        task = self.task()
        self.manager.on_update = lambda t: self.manager.pause(t) if '1/2' in t.stage else None
        self.manager._download(task)
        self.assertEqual(core.PAUSED, task.status)
        self.assertEqual([_SINGLE], [u for u in self.urls if '/reader/' in u])
        self.assertFalse(any(p.is_file() for p in self.folder.rglob('*')))
        self.urls.clear()
        self.resume(task)
        self.assertEqual([_SITE + '/reader/12'], [u for u in self.urls if '/reader/' in u])

    def test_auto_pacing_credits_chapter_time_and_keeps_manual_gap(self):
        from app import pacing
        self.sign_in()
        options = core_settings()
        info = fanqie.resolve(('page', '100'), options)
        for ext, gap in (('txt', 0), ('epub', 0), ('txt', 2)):
            now, starts = [0.0], []
            def advance(seconds):
                now[0] += seconds
            def fetch(url, **kwargs):
                if '/reader/' in url:
                    starts.append(now[0])
                    advance(.24)
                return self.read(url)
            options.parse_gap = gap
            with (
                self.subTest(ext=ext, gap=gap),
                mock.patch.object(pacing, 'turn', real_turn),
                mock.patch.object(pacing, '_lines', {}),
                mock.patch.object(pacing, 'time', SimpleNamespace(monotonic=lambda: now[0])),
                mock.patch.object(pacing.random, 'uniform', return_value=1),
                mock.patch.object(pacing, 'wait', side_effect=advance),
                mock.patch('requests.Session.get', side_effect=fetch),
            ):
                fanqie.save(options, info, io.BytesIO(), ext)
                self.assertEqual(4, len(starts))
                for a, b in zip(starts, starts[1:]):
                    if gap:
                        self.assertAlmostEqual(gap, b - a)
                    else:
                        self.assertLessEqual(.24, b - a)
                        self.assertLess(b - a, .5)

    def test_retry_after_waits_and_retries_only_the_throttled_chapter(self):
        self.sign_in()
        info = self.task().video.info
        now, requests_at = [0.0], []
        def wait(seconds):
            now[0] += seconds
        def fetch(url, **kwargs):
            if '/reader/' in url:
                requests_at.append((url.split('/')[-1], now[0]))
                if len(requests_at) == 2:
                    return SimpleNamespace(status_code=429, headers={'Retry-After': '8'})
            return self.read(url)
        with (mock.patch('requests.Session.get', side_effect=fetch), mock.patch('app.pacing.wait', side_effect=wait),
              mock.patch.object(fanqie, 'time', SimpleNamespace(monotonic=lambda: now[0]))):
            fanqie.save(core_settings(), info, io.BytesIO(), 'txt')
        self.assertEqual(['21', '12', '12', '33', '44'], [n for n, _ in requests_at])
        self.assertGreaterEqual(requests_at[2][1] - requests_at[1][1], 8)

    def test_cancel_while_throttled_preserves_previous_chapter(self):
        info = self.task().video.info
        cache = fanqie.ChapterCache(workspace=self.folder)
        def fetch(url, **kwargs):
            if url.endswith('/reader/12'):
                return SimpleNamespace(status_code=429, headers={'Retry-After': '20'})
            return self.read(url)
        with mock.patch('requests.Session.get', side_effect=fetch), mock.patch('app.pacing.wait') as wait:
            with self.assertRaises(InterruptedError):
                fanqie.save(core_settings(), info, io.BytesIO(), 'epub', cache=cache, should_stop=lambda: wait.called)
        self.assertIsNotNone(cache.read('100', '21'))
        self.assertIsNone(cache.read('100', '12'))

    def test_repeated_or_long_throttling_stops_without_losing_current_position(self):
        info = self.task().video.info
        for status, header, attempts in ((429, '121', 1), (429, '2', 2), (403, '1', 1)):
            now, readers = [0.0], []
            def wait(seconds):
                now[0] += seconds
            def fetch(url, **kwargs):
                if '/reader/' in url:
                    readers.append(url)
                    return SimpleNamespace(status_code=status, headers={'Retry-After': header})
                return self.read(url)
            with (
                self.subTest(status=status, header=header),
                mock.patch.object(fanqie, '_not_before', 0.0),
                mock.patch.object(fanqie, 'time', SimpleNamespace(monotonic=lambda: now[0])),
                mock.patch('app.pacing.wait', side_effect=wait),
                mock.patch('requests.Session.get', side_effect=fetch),
            ):
                with self.assertRaisesRegex(fanqie.FanqieError, '第 1 章未保存'):
                    fanqie.save(core_settings(), info, io.BytesIO(), 'txt')
                self.assertEqual([_SINGLE] * attempts, readers)
                if status == 429:
                    with self.assertRaisesRegex(fanqie.FanqieError, '访问频率'):
                        fanqie.resolve(('reader', '21'), core_settings())
                    self.assertEqual(attempts, len(readers))

    def test_retry_after_date_and_invalid_value(self):
        with mock.patch.object(fanqie, 'time', SimpleNamespace(time=lambda: 0)):
            self.assertEqual(90, fanqie._retry_after('Thu, 01 Jan 1970 00:01:30 GMT'))
            self.assertGreater(fanqie._retry_after('invalid'), 0)

    def test_android_reader_diagnoses_bad_pages_without_showing_private_data(self):
        for data, message in (
            ('<title>安全验证</title><div>abcdef</div>', '安全验证'),
            ('<title>登录</title><input value="abcdef">', '登录'),
            ('<title>稍后再试</title>abcdef', '缺少网页数据'),
            ('window.__INITIAL_STATE__={"reader":', '数据不完整'),
            ('window.__INITIAL_STATE__={"reader":{"secret":"abcdef"}}', '缺少章节信息'),
            ('', '空响应'),
        ):
            with self.subTest(message=message), mock.patch('requests.Session.get', return_value=SimpleNamespace(
                    status_code=200, content=data.encode())) as get:
                with self.assertRaisesRegex(fanqie.FanqieError, message) as caught:
                    fanqie.resolve(('reader', '21'), core_settings())
                self.assertNotIn('abcdef', str(caught.exception))
                self.assertEqual(1, get.call_count)
                self.assertEqual(_SINGLE if message == '安全验证' else '', caught.exception.verify_page)

    def test_chapter_gate_preserves_checkpoint_and_points_to_exact_webpage(self):
        task = self.task()
        cache = fanqie.ChapterCache(workspace=self.folder)
        def fetch(url, **kwargs):
            if url.endswith('/reader/12'):
                return SimpleNamespace(status_code=200, content='<title>安全验证</title>'.encode())
            return self.read(url)
        with mock.patch('requests.Session.get', side_effect=fetch), self.assertRaises(fanqie.FanqieError) as caught:
            fanqie.save(core_settings(), task.video.info, io.BytesIO(), 'epub', cache=cache)
        self.assertEqual(_SITE + '/reader/12', caught.exception.verify_page)
        self.assertIn('第 2 章未保存', str(caught.exception))
        self.assertIsNotNone(cache.read('100', '21'))
        self.assertIsNone(cache.read('100', '12'))

    def resume(self, task):
        self.manager.on_update = lambda t: None
        self.manager.restore(task)
        self.manager.resume(task)
        self.assertTrue(task._settled.wait(10))
        self.assertEqual(core.DONE, task.status, task.error)

    def long_book(self):
        self.sign_in()
        ids = [str(n) for n in range(1, 156)]
        self.directory.update(chapterTotal=len(ids), chapterListWithVolume=[[dict(self.rows[0], itemId=n) for n in ids]])
        self.chapters = {n: dict(self.chapters['21'], itemId=n, title='章节' + n, content=f'<p>正文第{n}章</p>') for n in ids}
        return ids

    def test_android_only_saves_verified_fanqie_login(self):
        from testkit import BRIDGE
        sys.path.insert(0, BRIDGE)
        self.addCleanup(sys.path.remove, BRIDGE)
        import android_bridge as b
        import bridge_login
        from app import login_check
        self.enterContext(mock.patch.object(b, '_core', core))
        saved = self.enterContext(mock.patch.object(bridge_login, '_save_site'))
        self.enterContext(mock.patch.object(bridge_login, 'cookies_status', return_value='{}'))
        query = self.enterContext(mock.patch.object(login_check._Net, 'get'))
        cookies = json.dumps({fanqie.DOMAIN: {'sessionid': 'test-session'}, 'example.org': {'foo': 'wrong'}})
        endpoint = _SITE + '/api/reader/user/info'
        query.return_value = (200, '{"code":-1,"data":{}}', endpoint)
        self.assertIn('error', json.loads(b.site_cookies_save(fanqie.DOMAIN, cookies)))
        saved.assert_not_called()
        query.return_value = (200, '{"code":0,"data":{"id":"123","isVip":true}}', endpoint)
        result = json.loads(b.site_cookies_save(fanqie.DOMAIN, cookies))
        self.assertTrue(result['verified'])
        self.assertNotIn('test-session', str(result))
        self.assertEqual([('sessionid', '.fanqienovel.com')], [(c.name, c.domain) for c in saved.call_args.args[1]])

    def test_android_restores_only_same_book_and_format(self):
        from testkit import BRIDGE
        from app.history import History
        from .pixiv_epub import Book
        sys.path.insert(0, BRIDGE)
        self.addCleanup(sys.path.remove, BRIDGE)
        import android_bridge as b
        import parse_results
        history = History(str(self.folder / 'history.db'))
        self.addCleanup(history.conn.close)
        self.enterContext(mock.patch.object(b, '_core', core))
        self.enterContext(mock.patch.object(b, '_history', history))
        self.enterContext(mock.patch.object(b, '_parsed', None))
        cb = mock.Mock()
        cb.is_cancelled.return_value = False
        self.long_book()
        parsed = json.loads(b.parse(_BOOK))
        self.assertEqual('番茄小说', parsed['platform'])
        self.assertNotIn('正文第', str(parsed))
        for i, ext in enumerate(('txt', 'epub')):
            with self.subTest(ext=ext):
                work = str(self.folder / ext)
                choice = parsed['options'][i]['choice']
                token = b.video_resume_token(parsed['key'], choice)
                self.assertTrue(token)
                self.assertNotIn('test-session', token)
                with mock.patch.dict(self.chapters['153'], content=''):
                    failed = json.loads(b.download(parsed['key'], choice, work, cb))
                self.assertIn('第 153 章', failed['error'])
                self.assertFalse(list(Path(work).glob('*.' + ext)))
                self.urls.clear()
                with mock.patch.dict(self.directory['chapterListWithVolume'][0][3], isChapterLock=True):
                    self.assertIn('error', json.loads(b.video_resume(token, work, cb)))
                restored = json.loads(b.video_resume(token, work, cb))
                self.assertFalse(restored['restart'])
                self.assertEqual(choice, restored['choice'])
                self.addCleanup(parse_results.release_result, restored['key'])
                result = json.loads(b.download(restored['key'], restored['choice'], work, cb))
                self.assertEqual(['153', '154', '155'], [u.split('/')[-1] for u in self.urls if '/reader/' in u])
                self.assertEqual(ext, result['ext'])
                data = Path(result['files'][0]).read_bytes()
                if ext == 'txt':
                    self.assertEqual(155, data.decode().count('正文第'))
                else:
                    book = Book(self, data)
                    self.addCleanup(book.zip.close)
                    self.assertEqual(['章节' + str(n) for n in range(1, 156)], book.toc()[-155:])
        parse_results.release_result(parsed['key'])

    def test_retry_chapter_153_after_restart(self):
        from .pixiv_epub import Book
        ids = self.long_book()
        for ext in ('txt', 'epub'):
            with self.subTest(ext=ext):
                task = self.task(ext=ext)
                with mock.patch.dict(self.chapters['153'], content=''):
                    self.manager._download(task)
                self.assertEqual(core.FAILED, task.status)
                self.assertIn('第 153 章', task.error)
                self.assertEqual(1, task_store.save([task]))
                snapshot = Path(task_store.PATH).read_text(encoding='utf-8')
                self.assertNotIn('正文第', snapshot)
                self.assertNotIn('test-session', snapshot)
                restored, = task_store.load()
                self.assertAlmostEqual(152 / 155, restored.progress)
                self.urls.clear()
                self.resume(restored)
                self.assertEqual(['153', '154', '155'], [u.split('/')[-1] for u in self.urls if '/reader/' in u])
                self.assertFalse(task.novel_cache.folder.exists())
                data = Path(restored.filepath).read_bytes()
                titles = ['章节' + n for n in ids]
                bodies = [f'正文第{n}章' for n in ids]
                if ext == 'txt':
                    lines = data.decode().splitlines()
                    self.assertEqual(titles, [s for s in lines if s.startswith('章节')])
                    self.assertEqual(bodies, [s for s in lines if s.startswith('正文第')])
                else:
                    book = Book(self, data)
                    self.addCleanup(book.zip.close)
                    self.assertEqual(titles, book.toc()[-len(ids):])
                    for name, body in zip(book.spine[-len(ids):], bodies):
                        self.assertIn(body, book.read(name))

    def test_resume_fetches_first_missing_before_reading_or_rendering_saved_chapters(self):
        from app import secure_store
        from .pixiv_epub import Book
        self.sign_in()
        for ext in ('txt', 'epub'):
            with self.subTest(ext=ext):
                info = self.task(ext=ext).video.info
                cache = fanqie.ChapterCache(workspace=self.folder / ext)
                for number in ('21', '12'):
                    secure_store.write_json(cache.folder / f'{number}.part',
                                            ['100', number, '章节' + number, '原有正文' + number])
                output, stages, requests_at = io.BytesIO(), [], []

                def progress(done, total, note=''):
                    stages.append(done)

                def fetch(url, **kwargs):
                    if '/reader/' in url:
                        requests_at.append((url.split('/')[-1], reads.call_count, output.tell()))
                    return self.read(url)

                with (mock.patch.object(cache, 'read', wraps=cache.read) as reads,
                      mock.patch('requests.Session.get', side_effect=fetch)):
                    fanqie.save(core_settings(), info, output, ext, cache=cache, progress=progress)
                self.assertEqual([('33', 0, 0), ('44', 0, 0)], requests_at)
                self.assertTrue(stages)
                self.assertGreaterEqual(min(stages), 2)
                self.assertEqual(4, stages[-1])
                if ext == 'txt':
                    self.assertEqual(['原有正文21', '原有正文12'],
                                     [s for s in output.getvalue().decode().splitlines() if s.startswith('原有正文')])
                else:
                    book = Book(self, output.getvalue())
                    self.addCleanup(book.zip.close)
                    self.assertEqual(['章节21', '章节12', '章节33', '章节44'], book.toc()[-4:])
                    self.assertIn('原有正文21', book.read('c0001.xhtml'))
                    self.assertIn('原有正文12', book.read('c0002.xhtml'))

    def test_epub_defers_cover_until_complete_and_reuses_metadata_after_publish_failure(self):
        for first_status in (200, 403):
            with self.subTest(first_cover_status=first_status):
                self._retry_epub_metadata(first_status)

    def _retry_epub_metadata(self, first_status):
        from .pixiv_epub import Book, PNG
        cover = 'https://p3-novel-sign.byteimg.com/cover.png?temporary=expires'
        refreshed = cover + '2'
        self.directory.update(thumbUrl=cover, abstract='云中漫游')
        task = self.task(ext='epub')
        covers = []

        def fetch(url, **kwargs):
            if url.startswith(_SITE + '/'):
                return self.read(url)
            covers.append(url)
            response = requests.Response()
            response.status_code = first_status if url == cover else 200
            response.raw = io.BytesIO(PNG)
            return response

        with mock.patch('requests.Session.get', side_effect=fetch):
            with mock.patch.dict(self.chapters['12'], content=''):
                self.manager._download(task)
            self.assertEqual(core.FAILED, task.status)
            self.assertEqual([], covers)
            task.status = core.RUNNING
            with mock.patch.object(task.files, 'publish', side_effect=OSError('临时故障')):
                self.manager._download(task)
            self.assertEqual(core.FAILED, task.status)
            self.assertEqual([cover], covers)
            self.assertEqual(1, task_store.save([task]))
            restored, = task_store.load()
            self.directory.update(thumbUrl=refreshed, abstract='')
            self.urls.clear()
            self.resume(restored)
        self.assertFalse(any('/reader/' in u for u in self.urls))
        self.assertEqual([cover] if first_status == 200 else [cover, refreshed], covers)
        book = Book(self, Path(restored.filepath).read_bytes())
        self.addCleanup(book.zip.close)
        self.assertEqual(PNG, book.zip.read('book/img/cover.png'))
        self.assertEqual(['云中漫游'], book.meta['description'])
        self.assertFalse(task.novel_cache.folder.exists())

    def test_cached_cover_does_not_hide_late_description_on_subsequent_retries(self):
        from .pixiv_epub import Book, PNG
        info = self.task(ext='epub').video.info
        with mock.patch.object(fanqie, '_cover', return_value=(PNG, 'png')) as fetch:
            for current, expected in (('', ''), ('后补的简介', '后补的简介'), ('', '后补的简介')):
                self.directory.update(abstract=current)
                output = io.BytesIO()
                fanqie.save(core_settings(), info, output, 'epub', cache=fanqie.ChapterCache(workspace=self.folder))
                book = Book(self, output.getvalue())
                self.addCleanup(book.zip.close)
                self.assertEqual(PNG, book.zip.read('book/img/cover.png'))
                self.assertEqual(expected, ''.join(book.meta.get('description', [])))
                if expected:
                    self.assertIn(expected, book.read('info.xhtml'))
            self.assertEqual(1, fetch.call_count)

    def test_revoked_access_during_assembly_blocks_publish(self):
        self.sign_in()
        for ext in ('txt', 'epub'):
            with self.subTest(ext=ext), mock.patch.dict(self.rows[2], isChapterLock=False):
                task = self.task(ext=ext)

                def revoke(t):
                    if '生成' in t.stage:
                        self.rows[2]['isChapterLock'] = True

                self.manager.on_update = revoke
                self.manager._download(task)
                self.assertTrue(self.rows[2]['isChapterLock'])
                self.assertEqual(core.FAILED, task.status)
                self.assertFalse(list(self.folder.rglob('*.' + ext)))

    def test_cancel_during_assembly_then_repair_only_corrupt_chapter(self):
        from .pixiv_epub import Book
        self.sign_in()
        for ext in ('txt', 'epub'):
            with self.subTest(ext=ext):
                info = self.task(ext=ext).video.info
                workspace = self.folder / ext
                cache = fanqie.ChapterCache(workspace=workspace)
                output = io.BytesIO()
                assembling = False

                def progress(done, total, note=''):
                    nonlocal assembling
                    if '生成' in note:
                        self.assertEqual((4, 4), (done, total))
                        assembling = True

                with self.assertRaises(InterruptedError):
                    fanqie.save(core_settings(), info, output, ext, cache=cache, progress=progress,
                                should_stop=lambda: assembling and output.tell() > 0)
                self.assertEqual(4, len(list(cache.folder.glob('*.part'))))
                damaged = cache.folder / '12.part'
                data = bytearray(damaged.read_bytes())
                data[-1] ^= 1
                damaged.write_bytes(data)
                self.urls.clear()
                result = io.BytesIO()
                fanqie.save(core_settings(), info, result, ext, cache=fanqie.ChapterCache(workspace=workspace))
                self.assertEqual([_SITE + '/reader/12'], [u for u in self.urls if '/reader/' in u])
                titles = ['章节21', '章节12', '章节33', '章节44']
                if ext == 'txt':
                    self.assertEqual(titles, [s for s in result.getvalue().decode().splitlines() if s.startswith('章节')])
                else:
                    book = Book(self, result.getvalue())
                    self.addCleanup(book.zip.close)
                    self.assertEqual(titles, book.toc()[-4:])

    def test_only_image_txt_is_not_requested_again_during_final_save(self):
        self.chapters['21']['content'] = _ILLUSTRATED.split('</p>', 1)[1].split('<p class="pictureDesc"')[0] + '</div>'
        task = self.task()
        self.manager._download(task)
        self.assertEqual(core.DONE, task.status, task.error)
        self.assertEqual(1, self.urls.count(_SINGLE))
        text = Path(task.filepath).read_text('utf-8')
        self.assertIn('章节21', text)
        self.assertNotIn('［插图］', text)

    def test_android_invalid_cached_chapter_is_repaired_without_masking_other_errors(self):
        from app import secure_store
        class AEADBadTagException(Exception):
            pass
        info = self.task().video.info
        cache = fanqie.ChapterCache(workspace=self.folder)
        fanqie.save(core_settings(), info, io.BytesIO(), 'txt', cache=cache)
        self.urls.clear()
        original = secure_store.read_json
        def damaged(path, *args):
            if path.name == '21.part':
                raise AEADBadTagException()
            return original(path, *args)
        with mock.patch.object(secure_store, 'read_json', side_effect=damaged):
            fanqie.save(core_settings(), info, io.BytesIO(), 'txt', cache=cache)
        self.assertEqual([_SINGLE], [u for u in self.urls if '/reader/' in u])
        with mock.patch.object(secure_store, 'read_json', side_effect=RuntimeError('存储服务不可用')):
            with self.assertRaisesRegex(RuntimeError, '存储服务不可用'):
                cache.read('100', '21')

    def test_retry_waits_for_access_and_replaces_only_damaged_chapter(self):
        self.sign_in()
        task = self.task(ext='epub')
        with mock.patch.dict(self.chapters['44'], content=''):
            self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.urls.clear()
        with mock.patch.dict(self.rows[2], isChapterLock=True):
            task.status = core.RUNNING
            self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertFalse(any('/reader/' in u for u in self.urls))
        self.assertFalse(any(self.folder.rglob('*.epub')))
        (task.novel_cache.folder / '12.part').write_bytes(b'incomplete')
        self.resume(task)
        self.assertEqual(['12', '44'], [u.split('/')[-1] for u in self.urls if '/reader/' in u])

    def test_retry_after_publish_failure_needs_no_reader_pages(self):
        task = self.task()
        with mock.patch.object(task.files, 'publish', side_effect=OSError('保存位置暂时不可用')):
            self.manager._download(task)
        self.assertEqual(core.FAILED, task.status)
        self.assertFalse(any(self.folder.rglob('*.txt')))
        self.urls.clear()
        self.resume(task)
        self.assertFalse(any('/reader/' in u for u in self.urls))
        self.assertEqual(2, Path(task.filepath).read_text(encoding='utf-8').count('听雨'))

    def test_cancel_and_remove_clear_only_their_own_checkpoints(self):
        tasks = [self.task() for _ in range(3)]
        with mock.patch.dict(self.chapters['12'], content=''):
            for task in tasks:
                self.manager._download(task)
                self.assertEqual(core.FAILED, task.status)
                self.assertTrue(task.novel_cache.folder.exists())
        canceled, removed, saved = tasks
        self.manager.cancel(canceled)
        self.assertFalse(canceled.novel_cache.folder.exists())
        self.manager.restore(removed)
        self.assertTrue(self.manager.remove(removed))
        self.assertFalse(removed.novel_cache.folder.exists())
        self.assertTrue(saved.novel_cache.folder.exists())
        saved.status, saved._stop = core.RUNNING, 'cancel'
        self.assertEqual(1, task_store.save([saved]))
        self.assertFalse(task_store.load())
        self.assertFalse(saved.novel_cache.folder.exists())
