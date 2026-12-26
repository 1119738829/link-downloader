"""Pixiv 小说存成 EPUB：书里的结构、插图、断网和半路停下。只用合成响应，不请求网站。"""
import io
import re
import unittest
import zipfile
from unittest import mock
from xml.etree import ElementTree

from app import pixiv, pixiv_novel
from app.pixiv import PixivBusy, PixivError, PixivLoginRequired, PixivOffline, PixivUnavailable
from testkit import needs
from .pixiv_novel import _Reader

JPG, PNG = b'\xff\xd8\xff\xe0' + b'j' * 60, b'\x89PNG\r\n\x1a\n' + b'p' * 60
IMG = 'https://i.pximg.net/'


def _upload(number):
    return {'novelImageId': number, 'sl': '2', 'urls': {
        'original': f'{IMG}novel-cover-original/{number}.png', '1200x1200': f'{IMG}c/1200x1200/{number}.jpg', '240mw': f'{IMG}c/240/{number}.jpg'}}


class _Site(_Reader):
    """pictures：{图的地址: (内容, 扩展名)、要报的错，或者几次各是什么}。没写的都取得到"""

    def __init__(self, *args):
        super().__init__(*args)
        self.pictures, self.asked, self.pages_of = {}, [], {}
        self.series.update(cover={'urls': {'original': IMG + 'o.png', '1200x1200': IMG + 'c/1200x1200/s.jpg'}}, language='zh-cn')

    def image(self, url):
        self.asked.append(url)
        got = self.pictures.get(url, (PNG, 'png') if url.endswith('.png') else (JPG, 'jpg'))
        if isinstance(got, list):
            got = got.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    def get(self, path, params=None):
        m = re.fullmatch(r'/ajax/illust/(\d+)/pages', path)
        if not m:
            return super().get(path, params)
        self.calls.append(path)
        if m[1] not in self.pages_of:
            raise PixivUnavailable('当前账号无法查看，作品可能已删除或限制访问')
        return self.pages_of[m[1]]


class Book:
    """打开存下来的书，顺便核对结构：每一页都是合格的 XML，列在清单里的都在，书里指到的都有"""

    def __init__(self, test, data):
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        test.assertIsNone(self.zip.testzip())
        first = self.zip.infolist()[0]
        test.assertEqual(('mimetype', zipfile.ZIP_STORED, b''), (first.filename, first.compress_type, first.extra))
        test.assertEqual(b'mimetypeapplication/epub+zip', data[30:58], '看书的软件靠开头这几个字认 EPUB')
        names = [i.filename for i in self.zip.infolist()]
        test.assertEqual(len(names), len(set(names)), '同一个名字存了两份')
        self.opf = self.xml('book/book.opf')
        test.assertEqual('book/book.opf', self.xml('META-INF/container.xml')[0][0].get('full-path'))
        ns = '{http://www.idpf.org/2007/opf}'
        self.items = {i.get('id'): i for i in self.opf.iter(ns + 'item')}
        listed = ['book/' + i.get('href') for i in self.items.values()]
        test.assertEqual(sorted(names), sorted(['mimetype', 'META-INF/container.xml', 'book/book.opf', *listed]))
        self.spine = [self.items[i.get('idref')].get('href') for i in self.opf.iter(ns + 'itemref')]
        self.text = {n: self.zip.read('book/' + n).decode() for n in [*self.spine, 'nav.xhtml', 'toc.ncx']}
        ids = {n: set(re.findall(r' id="([^"]+)"', t)) for n, t in self.text.items()}
        for page, text in self.text.items():
            root = self.xml('book/' + page)
            for node in root.iter():
                for key in ('href', 'src'):
                    link = node.get(key) or ''
                    if link and not link.startswith(('https://', 'http://')):
                        name, _, at = link.partition('#')
                        test.assertIn('book/' + (name or page), names, link)
                        if at:
                            test.assertIn(at, ids[name or page], link)
        self.meta = {}
        for node in self.opf.iter():
            if node.text and node.text.strip():
                self.meta.setdefault(node.tag.rpartition('}')[2], []).append(node.text)

    def xml(self, name):
        return ElementTree.fromstring(self.zip.read(name))

    def read(self, page):
        """一页上看得见的字"""
        return ''.join(self.xml('book/' + page).find('{http://www.w3.org/1999/xhtml}body').itertext())

    def toc(self):
        return [''.join(a.itertext()) for a in self.xml('book/nav.xhtml').iter('{http://www.w3.org/1999/xhtml}a')]


class PixivEpubTest(unittest.TestCase):
    def setUp(self):
        self.site = _Site()
        self.rest = self.enterContext(mock.patch.object(pixiv_novel, '_rest', side_effect=lambda seconds, stop: pixiv_novel._stop(stop)))
        self.progress = []

    def save(self, kind='series', stop=lambda: False):
        file = io.BytesIO()
        info = pixiv_novel.resolve(self.site, (kind, '30'))
        self.skipped, self.note = pixiv_novel.save(self.site, info, file, 'epub', progress=lambda *a: self.progress.append(a), should_stop=stop)
        return Book(self, file.getvalue())

    def test_series_keeps_chapters_headings_and_pictures(self):
        first, second = self.site.books['30'], self.site.books['11']
        first.update(content='[chapter:一 [[rb:春日 > はる]]]\r\n　　第一段。\r\n\r\n[uploadedimage:88]\r\n第二段[uploadedimage:88]后面',
                     textEmbeddedImages={'88': _upload('88')}, language='ja')
        second.update(content='上[newpage]下[jump:1][jump:9]\n[pixivimage:321-2][pixivimage:321]')
        self.site.pages_of['321'] = [{'urls': {'original': f'{IMG}img-original/321_p{i}.jpg'}} for i in range(2)]
        book = self.save()
        self.assertEqual(([], ''), (self.skipped, self.note))
        self.assertEqual(['info.xhtml', 'c0001.xhtml', 'c0002.xhtml', 'c0003.xhtml'], book.spine)
        self.assertEqual(['作品信息', '第 1 章  卷1', '一 春日', '第 2 章  卷2', '第 3 章  卷3'], book.toc())
        self.assertEqual(5, book.text['toc.ncx'].count('<navPoint '))
        for words in ('山间 来信', '作者：小林', '标签：四季、原创', '散记', '茶 & 风', '共 3 章', 'https://www.pixiv.net/novel/series/30'):
            self.assertIn(words, book.read('info.xhtml'))
        self.assertEqual((['山间 来信'], ['小林'], ['四季', '原创'], ['zh-cn']), tuple(book.meta[k] for k in ('title', 'creator', 'subject', 'language')))
        # 插图在原来的位置，同一张只存一份；换行、缩进、空行照旧
        one, two = book.text['c0001.xhtml'], book.text['c0002.xhtml']
        self.assertEqual(2, one.count('src="img/u88.png"'))
        self.assertLess(one.index('第一段'), one.index('img/u88.png'))
        self.assertLess(one.index('<p>第二段</p>'), one.index('<p>后面</p>'))
        for part in ('<p>　　第一段。</p>', '<p><br/></p>', '<ruby>春日<rp>（</rp><rt>はる</rt><rp>）</rp></ruby>', 'lang="ja"'):
            self.assertIn(part, one)
        for part in ('id="p2"', '<a href="#p1">（跳到第 1 页）</a>', '[jump:9]', 'img/a321-2.jpg', 'img/a321-1.jpg', 'lang="zh-cn"'):
            self.assertIn(part, two)
        self.assertEqual((PNG, JPG), (book.zip.read('book/img/u88.png'), book.zip.read('book/img/a321-2.jpg')))
        self.assertEqual('cover-image', book.items['img-cover'].get('properties'))
        self.assertEqual(1, self.site.calls.count('/ajax/illust/321/pages'))
        self.assertEqual([IMG + 'c/1200x1200/s.jpg', IMG + 'novel-cover-original/88.png', IMG + 'img-original/321_p1.jpg',
                          IMG + 'img-original/321_p0.jpg'], self.site.asked)
        self.assertIn((1 + 2 / 3, 3, '插图 2/2'), self.progress)
        self.assertEqual((3, 3), self.progress[-1])

    def test_single_uses_its_own_cover_and_title(self):
        row = self.site.books['30']
        row.update(coverUrl=IMG + 'c/600x600/novel-cover-master/a.jpg', content='正文')
        book = self.save('novel')
        self.assertEqual([IMG + 'novel-cover-master/a.jpg'], self.site.asked, '缩小过的封面换成原来的大小')
        self.assertEqual(['作品信息', '卷1'], book.toc())
        self.assertIn('所属系列：山间来信', book.read('info.xhtml'))
        self.assertIn('<h1>卷1</h1>', book.text['c0001.xhtml'])
        self.assertEqual([(1, 1)], self.progress)

    def test_locked_chapters_are_marked_in_place(self):
        self.site.lock(2)
        book = self.save()
        self.assertEqual(([2], '第 2 章当前账号看不了，已跳过'), (self.skipped, self.note))
        self.assertEqual(['作品信息', '第 1 章  卷1', '第 2 章', '第 3 章  卷3'], book.toc())
        self.assertIn('没有保存', book.read('c0002.xhtml'))

    def test_markup_never_breaks_the_page(self):
        bad = ('<script>alert(1)</script> & "引号" \x00\x0b\ud83d\ufffe\n[b:粗[i:斜]] [i:[b:又粗又斜]]\n'
               '[[jumpuri:网页 > https://example.org/a?x=1&y=二 三]] [[jumpuri:脚本 > javascript:alert(1)]]\n'
               '[[emphasismark:重点 > ﹅]] [[rb:没有注音]] [[rb: > 空]] [未知:照留] [b:没有完\n[pixivimage:../../x][uploadedimage:../../y]\n'
               '[chapter:<b>&amp;]{大括号}'
               '[[jumpuri:坏的 > https://example.org/100%?a=%E4%BA%8C#x#y]][[jumpuri:空格 > https://exam ple.org/a]]'
               '[[jumpuri:端口 > https://example.org:80a/]][[jumpuri:账号 > https://a:b@example.org/]]'
               '[[jumpuri:两点 > https://example..org/]][[jumpuri:中文 > http://例え.example:8080]][[jumpuri:问号 > https://example.org?q=1]]')
        self.site.books['30'].update(title='<b>&"\x01标题', content=bad, language='"><x')
        book = self.save('novel')
        text = book.read('c0001.xhtml')
        for words in ('<script>alert(1)</script> & "引号" ', '粗斜', '又粗又斜', '脚本（javascript:alert(1)）', '重点', '[[rb:没有注音]]', '[[rb: > 空]]',
                      '[未知:照留]', '[b:没有完', '[pixivimage:../../x]', '{大括号}'):
            self.assertIn(words, text)
        links = re.findall(r'<a href="([^"]+)"', book.text['c0001.xhtml'])
        self.assertEqual(['https://example.org/a?x=1&amp;y=%E4%BA%8C%20%E4%B8%89', 'https://example.org/100%25?a=%E4%BA%8C#x%23y',
                          'http://%E4%BE%8B%E3%81%88.example:8080', 'https://example.org?q=1'], links)
        for words in ('空格（https://exam ple.org/a）', '端口（https://example.org:80a/）', '账号（https://a:b@example.org/）', '两点（https://example..org/）'):
            self.assertIn(words, text)
        self.assertEqual(['作品信息', '<b>&" 标题', '<b>&amp;'], [' '.join(x.split()) for x in book.toc()])
        self.assertIn('有一张插图没下载下来', text)
        self.assertEqual('1 张插图没下载下来，书里写明了位置', self.note)

    def test_missing_pictures_do_not_fail_the_book(self):
        row = self.site.books['30']
        row.update(content='[uploadedimage:1][uploadedimage:2][uploadedimage:3][pixivimage:77][pixivimage:77-2]',
                   textEmbeddedImages={n: _upload(n) for n in '12'})
        gone = PixivError('Pixiv 没有给出这张图（HTTP 404）')
        self.site.pictures = {_upload('1')['urls']['original']: gone, _upload('2')['urls']['original']: gone, _upload('2')['urls']['1200x1200']: gone}
        book = self.save('novel')
        page = book.text['c0001.xhtml']
        self.assertIn('img/u1.jpg', page, '原图没有就用小一点的')
        self.assertEqual(4, page.count('有一张插图没下载下来'))       # 一张取不到，一张网站没列出来，还有一幅画的两页已经删了
        self.assertEqual(2, page.count('<a href="https://www.pixiv.net/artworks/77">'))
        self.assertEqual(1, self.site.calls.count('/ajax/illust/77/pages'), '删掉的画不用问两次')
        self.assertEqual('4 张插图没下载下来，书里写明了位置', self.note)
        self.rest.assert_not_called()

    def pictures_break(self, chapters, each, start, back):
        """好几章都有插图。取到第 start 张以后图片服务器连不上，歇到第 back 秒才好；返回问过几次、一共歇了几秒"""
        ids = [str(100 + i) for i in range(chapters)]
        self.site = _Site(ids)
        for n in ids:
            self.site.books[n].update(content=''.join(f'[uploadedimage:{n}{i:02}]' for i in range(each)),
                                      textEmbeddedImages={f'{n}{i:02}': _upload(f'{n}{i:02}') for i in range(each)})
        image, got = self.site.image, []
        self.rest.reset_mock()

        def reach(url):
            if len(got) >= start and self.rested() < back:
                self.site.asked.append(url)
                raise PixivOffline('未能连接')
            got.append(url)
            return image(url)
        self.site.image = reach
        info = pixiv_novel.resolve(self.site, ('series', '30'))
        self.progress.clear()
        file = io.BytesIO()
        _, self.note = pixiv_novel.save(self.site, info, file, 'epub', progress=lambda *a: self.progress.append(a), should_stop=lambda: False)
        Book(self, file.getvalue())
        return len(self.site.asked), self.rested()

    def rested(self):
        return sum(c.args[0] for c in self.rest.call_args_list)

    def test_pictures_wait_for_the_network_to_come_back(self):
        """下到一半断了网：等它好了接着下，一张都不少；等的时候说一声在等什么"""
        self.assertEqual((1 + 60 + 4, 37), self.pictures_break(1, 60, 8, 25))
        self.assertEqual('', self.note)
        self.assertIn('插图 8/60 · 连不上，过一会儿再试', [p[2] for p in self.progress if len(p) > 2])
        asked, rested = self.pictures_break(3, 20, 8, 126)
        self.assertEqual(('', 127), (self.note, rested))

    def test_pictures_are_given_up_when_it_stays_broken(self):
        """图片服务器一直连不上：正文照样存，不为了插图拖上几个小时"""
        asked, rested = self.pictures_break(100, 5, 0, 1e9)             # 从来没连上过：多半是这台机器上就连不上
        self.assertLessEqual((asked, rested), (6, 7))
        self.assertEqual('封面和 500 张插图没下载下来，书里写明了插图的位置', self.note)
        asked, rested = self.pictures_break(100, 5, 8, 1e9)             # 原来好好的，再也没好
        self.assertLessEqual(asked, 8 + 7 + 12)
        self.assertEqual(127, rested)
        self.assertEqual('493 张插图没下载下来，书里写明了位置', self.note)

    def test_later_chapters_get_pictures_again(self):
        """等过了还没好，这一章剩下的先不要；后面的章节好了照样都下"""
        ids = ('30', '11', '28')
        for n in ids:
            self.site.books[n].update(content=''.join(f'[uploadedimage:{n}{i}]' for i in range(6)),
                                      textEmbeddedImages={f'{n}{i}': _upload(f'{n}{i}') for i in range(6)})
        down = PixivOffline('未能连接')
        self.site.pictures = {_upload(f'30{i}')['urls']['original']: down for i in range(1, 6)}
        self.save()
        asked = [u.rsplit('/', 1)[-1] for u in self.site.asked]
        self.assertEqual([1, 7, 1, 1, 0, 0], [asked.count(f'30{i}.png') for i in range(6)])
        self.assertEqual([1] * 12, [asked.count(f'{n}{i}.png') for n in ids[1:] for i in range(6)])
        self.assertEqual('5 张插图没下载下来，书里写明了位置', self.note)

    def test_too_many_requests_wait_longer(self):
        """网站说请求太频繁：多等一会儿再问，不能当成这张图、这一章没有了"""
        self.site.books['30'].update(content='[pixivimage:321]')
        self.site.pages_of['321'] = [{'urls': {'original': f'{IMG}img-original/321_p0.jpg'}}]
        get, busy = self.site.get, ['/ajax/illust/321/pages', '/ajax/novel/11']

        def once(path, params=None):
            if path in busy:
                busy.remove(path)
                raise PixivBusy('Pixiv 请求过于频繁，请稍后再试')
            return get(path, params)
        info = pixiv_novel.resolve(self.site, ('series', '30'))
        self.site.get = once
        file = io.BytesIO()
        self.assertEqual(([], ''), pixiv_novel.save(self.site, info, file, 'epub', progress=lambda *a: None, should_stop=lambda: False))
        self.assertIn('img/a321-1.jpg', Book(self, file.getvalue()).text['c0001.xhtml'])
        self.assertEqual([], busy)
        self.assertEqual([15, 15], [c.args[0] for c in self.rest.call_args_list])

    def test_missing_cover_is_said(self):
        self.site.pictures[IMG + 'c/1200x1200/s.jpg'] = self.site.pictures[IMG + 'o.png'] = PixivError('Pixiv 没有给出这张图（HTTP 404）')
        book = self.save()
        self.assertEqual('封面没下载下来', self.note)
        self.assertNotIn('img-cover', book.items)
        self.site.series['cover'] = None                # 本来就没有封面的不说
        self.save()
        self.assertEqual('', self.note)

    def test_stop_and_lost_login_end_the_book_at_once(self):
        row = self.site.books['30']
        row.update(content='[uploadedimage:1][uploadedimage:2]', textEmbeddedImages={n: _upload(n) for n in '12'})
        stop = []
        self.site.pictures[_upload('1')['urls']['original']] = PixivOffline('已停止')
        image = self.site.image
        self.site.image = lambda url: (stop.append(1), image(url))[1] if '/1.' in url else image(url)
        with self.assertRaises(InterruptedError):
            self.save('novel', stop=lambda: bool(stop))
        self.assertFalse(any('/2.' in u for u in self.site.asked))
        self.site.image = image
        self.site.pictures[_upload('1')['urls']['original']] = PixivLoginRequired('请先登录')
        with self.assertRaises(PixivLoginRequired):
            self.save('novel')

    def test_text_survives_a_short_break_only_while_downloading(self):
        get, down = self.site.get, []

        def once(path, params=None):
            if path == '/ajax/novel/11' and len(down) < 2:
                down.append(path)
                raise PixivOffline('未能连接 Pixiv')
            return get(path, params)
        self.site.get = once
        book = self.save()
        self.assertIn('本章正文11', book.read('c0002.xhtml'))
        self.assertEqual([2, 5], [c.args[0] for c in self.rest.call_args_list])
        self.site.lock(2)                               # 打不开时先核对登录，核对的时候断一下也一样
        self.site.titles[1].update(title='卷2', available=True)
        logins = []

        def check_login():
            logins.append(1)
            if len(logins) == 1:
                raise PixivOffline('未能连接 Pixiv')
        self.site.check_login = check_login
        self.save()
        self.assertEqual(([2], 2), (self.skipped, len(logins)))
        self.site.books['11'] = {**self.site.books['30'], 'id': '11'}
        down.clear()
        with self.assertRaises(PixivOffline):           # 解析时马上说连不上，不让人干等
            pixiv_novel.resolve(self.site, ('novel', '11'))
        self.assertEqual(1, len(down))

    def test_chapters_wait_for_the_gap_in_settings(self):
        self.site.lock(2)
        self.site.settings.parse_gap = 8
        with mock.patch.object(pixiv_novel.pacing, 'turn', side_effect=[0, 3.5, 0]) as turn:
            self.save()
        self.assertEqual([mock.call(pixiv.SITE, 'pixiv.net', 2, 8)] * 3, turn.call_args_list)      # 看不了的那一章不用等
        self.assertEqual([1], [c.args[0] for c in self.rest.call_args_list])
        self.assertEqual('pixiv.net', pixiv_novel.pacing._site(pixiv.SITE))


@needs('yt_dlp')
class PixivImageTest(unittest.TestCase):
    """取一张图：只认 Pixiv 的图片服务器，格式看内容，没传完的不算"""

    def test_picture_is_checked_before_it_is_used(self):
        from yt_dlp.networking import Response
        from yt_dlp.networking.exceptions import HTTPError, TransportError
        ydl = mock.Mock()
        client = pixiv.PixivClient()
        client.ydl = ydl
        url = IMG + 'novel-cover-original/8.jpg'
        for body, headers, want in ((PNG, {'Content-Length': str(len(PNG))}, 'png'), (JPG, {}, 'jpg'), (b'<html>', {}, '')):
            ydl.urlopen.return_value = Response(io.BytesIO(body), url, headers)
            self.assertEqual((body, want), client.image(url))
        self.assertEqual(pixiv.REFERER, ydl.urlopen.call_args.args[0].headers['Referer'])
        ydl.urlopen.return_value = Response(io.BytesIO(PNG), url, {'Content-Length': str(len(PNG) + 1)})
        with self.assertRaises(PixivOffline):
            client.image(url)
        ydl.urlopen.return_value = Response(io.BytesIO(PNG), 'https://other.invalid/8.jpg', {})
        with self.assertRaises(PixivError) as caught:
            client.image(url)
        self.assertNotIsInstance(caught.exception, PixivOffline)
        ydl.urlopen.return_value = Response(io.BytesIO(PNG), url, {})
        with mock.patch.object(pixiv, '_MAX_IMAGE', 20), self.assertRaisesRegex(PixivError, '太大'):
            client.image(url)
        for error, offline in ((HTTPError(Response(io.BytesIO(b''), url, {}, status=404)), False), (TransportError('断了'), True),
                               (HTTPError(Response(io.BytesIO(b''), url, {}, status=503)), True)):
            ydl.urlopen.side_effect = error
            with self.assertRaises(PixivError) as caught:
                client.image(url)
            self.assertEqual(offline, isinstance(caught.exception, PixivOffline), str(error))
        ydl.reset_mock()
        for bad in ('https://pximg.net.other.invalid/a.jpg', 'http://i.pximg.net/a.jpg', '', None):
            with self.assertRaises(PixivError):
                client.image(bad)
        ydl.urlopen.assert_not_called()
