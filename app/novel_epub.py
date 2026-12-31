"""小说存成 EPUB。番茄提供纯文本段落，Pixiv 另有分页、注音和文中插图。

按 EPUB 3 写，另带一份 EPUB 2 的目录（toc.ncx），老的看书软件也认。写完一章就进压缩包，插图一张一张下，
不把整本书留在内存里。插图没拿到的在原来的位置写明，不为了一张图让整本失败。"""
import re
import time
import uuid
import zipfile
from html import escape, unescape
from urllib.parse import quote

from .pixiv import SITE, PixivError, PixivLoginRequired, PixivOffline
from .pixiv_novel import _stop, patient

_BAD = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')      # XML 里不许有的字
_PAIRED = re.compile(r'\[\[(rb|jumpuri|emphasismark):([^\[\]\n]+)\]\]')
_INLINE = re.compile(r'\[(b|i|jump):([^\[\]\n]+)\]')
_BLOCK = re.compile(r'\[newpage\]|\[(chapter|uploadedimage|pixivimage):([^\[\]\n]+)\]')
_WORK = re.compile(r'([1-9][0-9]{0,19})(?:-([1-9][0-9]{0,3}))?')
_LANG = re.compile(r'[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*')
_URL = re.compile(r'https?://[\w-]+(\.[\w-]+)*\.?(:([0-9]{1,4}|[1-5][0-9]{4}))?([/?#]|$)', re.I)     # 主机名、端口不对的，看书的软件会报错
_MEDIA = {'jpg': 'image/jpeg', 'png': 'image/png', 'gif': 'image/gif', 'webp': 'image/webp'}
_PAGE = '''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="{lang}" xml:lang="{lang}">
<head><title>{title}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>
{body}
</body>
</html>
'''
_CSS = '''p { margin: 0; line-height: 1.7; white-space: pre-wrap; }
h1 { font-size: 1.4em; margin: 1em 0; }
h2 { font-size: 1.2em; margin: 1.5em 0 1em; }
em.dot { font-style: normal; -webkit-text-emphasis-style: dot; text-emphasis-style: dot; }
.page { page-break-before: always; break-before: page; }
.pic { text-align: center; margin: 1em 0; }
.pic img { max-width: 100%; max-height: 100%; }
.gap { color: #888; margin: 1em 0; }
'''
_TEXT_CSS = '''.cover { text-align: center; margin: 0; }
.cover img { width: 100%; max-width: 32em; max-height: 95vh; object-fit: contain; }
.intro p { margin: .45em 0; }
.intro .byline { font-size: .9em; margin-bottom: 1.6em; }
.prose p { text-indent: 2em; margin: .35em 0; line-height: 1.8; }
nav ol { list-style: none; padding: 0; }
nav li { margin-bottom: .55em; }
nav a { display: block; line-height: 1.6; text-decoration: none; }
'''


def _xml(text):
    return escape(_BAD.sub('', text))


def _tag(lang):
    """网站写的是哪种语言，看不懂的就不写"""
    return lang if isinstance(lang, str) and _LANG.fullmatch(lang) else ''


def _bare(html):
    """小标题写进目录：注音和标签去掉"""
    return unescape(re.sub(r'<r[tp]>.*?</r[tp]>|<[^>]+>', '', html)).strip()


def _link(url, label):
    """正文里的链接。不是网址的只写出来，不做成能点的"""
    url = unescape(url)
    if not _URL.match(url):
        return f'{label}（{_xml(url)}）'
    url, at, part = (quote(re.sub('%(?![0-9A-Fa-f]{2})', '%25', x), safe='%/:=&?~#+!$,;*()' if x == '#' else '%/:=&?~+!$,;*()') for x in url.partition('#'))
    return f'<a href="{_xml(url + at + part)}">{label}</a>'


def _paired(m):
    label, sep, extra = (x.strip() for x in m[2].partition('&gt;'))
    if not sep or not label:
        return m[0]
    if m[1] == 'rb':
        return f'<ruby>{label}<rp>（</rp><rt>{extra}</rt><rp>）</rp></ruby>'
    return f'<em class="dot">{label}</em>' if m[1] == 'emphasismark' else _link(extra, label)


class Epub:
    """逐章写入书页，最后按阅读顺序生成目录和清单。client 仅用于获取 Pixiv 插图。"""

    def __init__(self, file, client=None, should_stop=None):
        self.client, self.should_stop = client, should_stop
        self._lost, self._no_cover = 0, False       # 几张插图没拿到；有封面，没拿到
        self._pics, self._works = {}, {}    # {图的名字: 书里的路径，空的 = 没拿到}；{作品编号: 各页的地址}
        self._got, self._broken, self._tries = False, 0, 3      # 取到过图没有；连着几张连不上；这一章里还让几张连不上
        self._items, self._spine, self._toc = [], [], []
        self.zip = zipfile.ZipFile(file, 'w', zipfile.ZIP_DEFLATED)

    def __enter__(self):
        self._put('mimetype', 'application/epub+zip', zipfile.ZIP_STORED)       # 规定要放在最前面，而且不压缩
        self._put('META-INF/container.xml', '<?xml version="1.0"?>\n<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                  '<rootfiles><rootfile full-path="book/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>\n')
        return self

    def __exit__(self, *_):
        self.zip.close()

    def _put(self, name, data, how=zipfile.ZIP_DEFLATED):
        info = zipfile.ZipInfo(name)
        info.compress_type, info.external_attr = how, 0o644 << 16
        self.zip.writestr(info, data)

    def _add(self, name, data, kind, extra=''):
        self._put('book/' + name, data, zipfile.ZIP_STORED if kind.startswith('image/') else zipfile.ZIP_DEFLATED)
        self._items.append(f'<item id="{name.replace("/", "-").rpartition(".")[0]}" href="{name}" media-type="{kind}"{extra}/>')

    def _page(self, name, title, body, lang='', heads=()):
        self._add(name, _PAGE.format(lang=_tag(lang) or self.lang, title=_xml(title), body=body), 'application/xhtml+xml')
        self._spine.append(name.rpartition('.')[0])
        self._toc.append((title, name, heads))

    # ------------------------------------------------------------ 一页一页写
    def begin_text(self, title, author, description, url, cover, note):
        """中文纯文本小说的扉页。书架缩略图和封面页共用一张内嵌图片。"""
        self._add('style.css', _CSS + _TEXT_CSS, 'text/css')
        self.title, self.author, self.description, self.url = title, author, description, url
        self.lang, self.tags = 'zh-Hans', ()
        if cover:
            data, ext = cover
            src = f'img/cover.{ext}'
            self._add(src, data, _MEDIA[ext], ' properties="cover-image"')
            self._pics['cover'] = src
            self._page('cover.xhtml', '封面', f'<div class="cover"><img src="{src}" alt="{_xml(title)}封面"/></div>')
        body = [f'<h1>{_xml(title)}</h1>', f'<p class="byline">{_xml(author)}　著</p>' if author else '',
                f'<p>{_xml(note)}</p>']
        if description:
            body.append('<h2>作品简介</h2>')
            body.extend(f'<p>{_xml(p.strip())}</p>' for p in description.splitlines() if p.strip())
        body.append(f'<p>{_link(url, "在番茄小说中阅读")}</p>')
        self._page('info.xhtml', '作品简介', '<div class="intro">' + '\n'.join(body) + '</div>')
        self._spine.append('nav')

    def text_chapter(self, number, title, content, pictures=None):
        """插图按非空行从零编号。保留没有对应图片的占位文字和原文中的 Pixiv 标记。"""
        blocks = []
        lines = (line for line in content.splitlines() if line.strip())
        for index, line in enumerate(lines):
            if pictures and index in pictures and line.strip() == '［插图］':
                data, ext = pictures[index]
                src = f'img/c{number:04}-{index}.{ext}'
                self._add(src, data, _MEDIA[ext])
                blocks.append(f'<div class="pic"><img src="{src}" alt="插图"/></div>')
            else:
                blocks.append(f'<p>{_xml(line)}</p>')
        paragraphs = '\n'.join(blocks)
        self._page(f'c{number:04}.xhtml', title, f'<div class="prose"><h1>{_xml(title)}</h1>\n{paragraphs}</div>')

    def begin(self, title, lines, url, say, *, author, tags, description, covers, lang):
        """第一页：封面、书名和网站上写的说明。say(在做什么, 这一章做了几分之几)：告诉界面"""
        self._add('style.css', _CSS, 'text/css')
        self.title, self.author, self.tags, self.description, self.url = title, author, tags, description, url
        self.lang = _tag(lang) or 'ja'
        self._tell = lambda why: say(f'封面 · {why}，过一会儿再试')
        cover = self._picture('cover', lambda: covers, ' properties="cover-image"')
        self._no_cover = not cover and any(covers)
        body = f'<div class="pic"><img src="{cover}" alt="封面"/></div>\n' if cover else ''
        body += f'<h1>{_xml(title)}</h1>\n' + ''.join(f'<p>{_xml(x) or "<br/>"}</p>\n' for line in lines for x in line.split('\n'))
        self._page('info.xhtml', '作品信息', body + f'<p>{_link(url, _xml(url))}</p>')

    def chapter(self, title, row, say):
        """一章：正文、目录里的小标题和插图。row 是网站给的这一章"""
        name, content = f'c{len(self._spine):04}.xhtml', row['content'].replace('\r\n', '\n').replace('\r', '\n').strip('\n')
        pages = content.count('[newpage]') + 1

        def inline(m):
            if m[1] != 'jump':
                return f'<{m[1]}>{m[2]}</{m[1]}>'
            n = m[2].strip()
            return f'<a href="#p{int(n)}">（跳到第 {int(n)} 页）</a>' if re.fullmatch('[0-9]{1,6}', n) and 1 <= int(n) <= pages else m[0]
        text = _PAIRED.sub(_paired, _xml(content))
        while (done := _INLINE.sub(inline, text)) != text:      # [i:[b:字]] 这样一层套一层的
            text = done
        marks = {m[0]: m for m in _BLOCK.finditer(text) if m[1] in ('uploadedimage', 'pixivimage')}
        # 上一章连着连不上的，这一章先试一张看看；好几章都这样，就不再试了
        shown, self._tries = {}, 3 if self._broken < 3 else 1 if self._got and self._broken < 8 else 0
        for i, (mark, m) in enumerate(marks.items(), 1):
            _stop(self.should_stop)
            now, part = f'插图 {i}/{len(marks)}', i / (len(marks) + 1)
            say(now, part)
            self._tell = lambda why, now=now, part=part: say(f'{now} · {why}，过一会儿再试', part)
            shown[mark] = self._figure(m[1], m[2].strip(), row)
        title = title or self.title
        out, heads, page = [f'<h1>{_xml(title)}</h1>', '<div id="p1">'], [], 1
        for line in text.split('\n'):
            at = 0
            for m in _BLOCK.finditer(line):
                if line[at:m.start()].strip():
                    out.append(f'<p>{line[at:m.start()]}</p>')
                at = m.end()
                if m[0] == '[newpage]':
                    page += 1
                    out.append(f'</div>\n<div class="page" id="p{page}">')
                elif m[1] == 'chapter':
                    heads.append((_bare(m[2]), f'{name}#h{len(heads) + 1}', ()))
                    out.append(f'<h2 id="h{len(heads)}">{m[2].strip()}</h2>')
                else:
                    out.append(shown[m[0]])
            if line[at:].strip():
                out.append(f'<p>{line[at:]}</p>')
            elif not at:
                out.append('<p><br/></p>')          # 作者空着的行照留
        self._page(name, title, '\n'.join(out) + '\n</div>', row.get('language'), heads)

    def gap(self, text):
        """看不了的几章，在原来的位置写明"""
        self._page(f'c{len(self._spine):04}.xhtml', text, f'<p class="gap">{_xml(text)}  当前账号看不了，没有保存</p>')

    # ------------------------------------------------------------ 插图
    def _figure(self, kind, value, row):
        where = ''
        if kind == 'uploadedimage':                 # 作者传在小说里的
            pics = row.get('textEmbeddedImages')
            pic = pics.get(value) if isinstance(pics, dict) else None
            urls = pic.get('urls') if isinstance(pic, dict) else None
            urls = [urls.get('original'), urls.get('1200x1200')] if isinstance(urls, dict) else []
            src = self._picture(f'u{value}', lambda: urls) if re.fullmatch('[0-9]{1,20}', value) else ''
        elif m := _WORK.fullmatch(value):           # 引用的一幅画：可能是别人的，也可能已经删了
            where, page = f'{SITE}/artworks/{m[1]}', int(m[2] or 1)
            src = self._picture(f'a{m[1]}-{page}', lambda: self._artwork(m[1], page))
        else:
            return f'<p>[pixivimage:{value}]</p>'
        if src:
            return f'<div class="pic"><img src="{src}" alt="插图"/></div>'
        self._lost += 1
        return '<p class="gap">【这里有一张插图没下载下来' + (where and f'：{_link(where, where)}') + '】</p>'

    def _artwork(self, work, page):
        if work not in self._works:
            try:
                self._works[work] = self._fetch(self.client.get, f'/ajax/illust/{work}/pages')
            except (PixivLoginRequired, PixivOffline):
                raise
            except PixivError:                      # 画删了、没有公开：引用它的别的几页也不用再问
                self._works[work] = None
        rows = self._works[work]
        row = rows[page - 1] if isinstance(rows, list) and len(rows) >= page else None
        urls = row.get('urls') if isinstance(row, dict) else None
        return [urls.get('original'), urls.get('regular')] if isinstance(urls, dict) else []

    def _fetch(self, get, *args):
        """断了一下的，等一会儿再试。前面都好好的、忽然连不上，多半是断了网，等到两分钟；
        一张都还没取到过，多半是这台机器上就连不上图片服务器，不多等"""
        return patient(self.should_stop, get, *args, waits=() if self._broken else (2, 5, 10, 20, 30, 60) if self._got else (2, 5), tell=self._tell)

    def _picture(self, name, find, extra=''):
        """一张图存进书里，返回它的路径，没拿到的是空的。同一张只存一份。find() 给出几个地址，先试前面的。
        连着 3 张连不上，这一章剩下的就不再一张张等了"""
        if name in self._pics or not self._tries:
            return self._pics.get(name, '')
        self._pics[name] = ''
        try:
            for url in filter(None, find()):
                try:
                    data, ext = self._fetch(self.client.image, url)
                except (PixivLoginRequired, PixivOffline):
                    raise
                except PixivError:                  # 这个尺寸拿不到，换下一个
                    continue
                self._got, self._broken = True, 0
                if ext in _MEDIA:
                    self._add(f'img/{name}.{ext}', data, _MEDIA[ext], extra)
                    self._pics[name] = f'img/{name}.{ext}'
                    break
        except PixivOffline:
            self._broken += 1
            self._tries = self._tries - 1 if self._got or self._broken < 3 else 0
        return self._pics[name]

    def missing(self):
        """没拿到的，下完以后告诉用户"""
        if not self._lost:
            return '封面没下载下来' if self._no_cover else ''
        return f'封面和 {self._lost} 张插图没下载下来，书里写明了插图的位置' if self._no_cover else f'{self._lost} 张插图没下载下来，书里写明了位置'

    # ------------------------------------------------------------ 目录和书目信息：都写完才知道有哪些
    def end(self):
        order = iter(range(1, 1 << 30))

        def nav(rows):
            return '<ol>' + ''.join(f'<li><a href="{href}">{_xml(title) or "…"}</a>{nav(more) if more else ""}</li>' for title, href, more in rows) + '</ol>'

        def ncx(rows):
            return ''.join(f'<navPoint id="n{(n := next(order))}" playOrder="{n}"><navLabel><text>{_xml(title) or "…"}</text></navLabel>'
                           f'<content src="{href}"/>{ncx(more)}</navPoint>' for title, href, more in rows)
        book, title = f'urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, self.url)}', _xml(self.title)
        self._add('nav.xhtml', _PAGE.format(lang=self.lang, title='目录', body=f'<nav epub:type="toc"><h1>目录</h1>{nav(self._toc)}</nav>'),
                  'application/xhtml+xml', ' properties="nav"')
        self._add('toc.ncx', '<?xml version="1.0" encoding="utf-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
                  f'<head><meta name="dtb:uid" content="{book}"/></head><docTitle><text>{title}</text></docTitle>'
                  f'<navMap>{ncx(self._toc)}</navMap></ncx>\n', 'application/x-dtbncx+xml')
        meta = [f'<dc:identifier id="id">{book}</dc:identifier>', f'<dc:title>{title}</dc:title>', f'<dc:language>{self.lang}</dc:language>',
                f'<dc:source>{_xml(self.url)}</dc:source>',
                f'<meta property="dcterms:modified">{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}</meta>']
        if self.author:
            meta.append(f'<dc:creator>{_xml(self.author)}</dc:creator>')
        meta += [f'<dc:subject>{_xml(tag)}</dc:subject>' for tag in self.tags]
        if self.description:
            meta.append(f'<dc:description>{_xml(self.description)}</dc:description>')
        if self._pics.get('cover'):
            meta.append('<meta name="cover" content="img-cover"/>')
        self._put('book/book.opf', '<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
                  f'unique-identifier="id" xml:lang="{self.lang}">\n<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n' + '\n'.join(meta) +
                  '\n</metadata>\n<manifest>\n' + '\n'.join(self._items) + '\n</manifest>\n<spine toc="toc">\n' +
                  ''.join(f'<itemref idref="{x}"/>\n' for x in self._spine) + '</spine>\n</package>\n')
