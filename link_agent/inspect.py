"""只读取网页和有限的样本、索引及清单。普通网页保留 <video> 与各自 source 的对应关系。"""
import hashlib
import html
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from .catalog import MAX_IMAGES, MAX_ITEMS, media_item
from .media import IMAGE_TYPES, probe_bytes
from .network import LOGIN, NO_MEDIA, Network
from .runtime import Problem

HEADER = 96 * 1024
MAX_PAGE = 3 * 1024 * 1024


class Page(HTMLParser):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.title = ''
        self.poster = ''
        self.groups = []
        self.images = []
        self.current = None
        self.embeds = []
        self.in_title = False
        self.article = 0

    def handle_starttag(self, tag, pairs):
        a = dict(pairs)
        src = a.get('src') or a.get('data-src')
        if tag == 'title':
            self.in_title = True
        if tag in ('article', 'figure', 'main'):
            self.article += 1
        if tag in ('video', 'audio'):
            self.current = dict(label=a.get('title') or a.get('aria-label'), cover=a.get('poster'), urls=[])
            self.groups.append(self.current)
        if src and tag in ('source', 'video', 'audio') and self.current is not None:
            self.current['urls'].append(src)
        if tag == 'img' and src and (self.article or 'gallery' in (a.get('class') or '')):
            self.images.append(src)
        if tag == 'iframe' and src:
            self.embeds.append(src)
        if tag == 'meta' and a.get('content'):
            prop, value = a.get('property') or a.get('name'), a['content']
            if prop == 'og:title' and not self.title:
                self.title = value
            if prop in ('og:image', 'twitter:image'):
                self.poster = value
            if prop in ('og:video', 'og:video:url', 'og:video:secure_url', 'twitter:player:stream'):
                self.groups.append(dict(label=None, cover=None, urls=[value]))

    def handle_endtag(self, tag):
        if tag == 'title':
            self.in_title = False
        if tag in ('article', 'figure', 'main'):
            self.article = max(0, self.article - 1)
        if tag in ('video', 'audio'):
            self.current = None

    def handle_data(self, data):
        if self.in_title and len(self.title) < 512:
            self.title += data

    def candidates(self, text):
        from app.page_sniff import find_in_html

        seen = set()
        groups = self.groups[:MAX_ITEMS]
        if not any(g['urls'] for g in groups):
            groups = [dict(label=None, cover=None, urls=[u]) for u, *_ in find_in_html(text, self.url)[:MAX_ITEMS]]
        for index, group in enumerate(groups, 1):
            urls = []
            for raw in group['urls'][:12]:
                u = urljoin(self.url, raw)
                if u not in seen:
                    seen.add(u)
                    urls.append(u)
            if urls:
                title = group['label'] or self.title or '网页媒体'
                if len(groups) > 1:
                    title = f'{title} · {index}'
                yield title, urls, group['cover'] or self.poster


def content_size(response):
    value = response.getheader('Content-Range', '').split('/')[-1] if response.status == 206 else response.getheader('Content-Length')
    return int(value) if value and value.isdecimal() and len(value) < 16 else 0


def image_ref(net, url, base):
    if not url or not isinstance(url, str):
        return None
    try:
        return {'url': net.valid(urljoin(base, html.unescape(url))).geturl(), 'referer': base}
    except (Problem, ValueError):
        return None


def verified_image(url, ref, head, size, etag):
    from app.core import sniff_ext

    if sniff_ext(head[:32]) not in IMAGE_TYPES:
        raise Problem('image', '站点返回的不是支持的图片。')
    return dict(url=url, referer=ref, filesize=size, etag=etag or '', head_size=len(head),
                head_sha256=hashlib.sha256(head).hexdigest())


def cover_ref(net, url, base):
    ref = image_ref(net, url, base)
    if ref:
        try:
            with net.open(ref['url'], span='bytes=0-511', referer=base) as (r, final):
                prefix = net.read(r, 512, prefix=True)
                return verified_image(final, base, prefix, content_size(r), r.getheader('ETag'))
        except (Problem, OSError):
            return None
    return None


def direct(runtime, net, url, ref, head, size, etag):
    from app.extractors import mp4_info_range

    prefix = head
    if head[4:8] in (b'ftyp', b'mdat', b'free'):
        extra = mp4_info_range(head, size)
        if extra and extra[1] >= extra[0]:
            start, end = extra
            with net.open(url, referer=ref, span=f'bytes={start}-{end}') as (r, _):
                if r.status == 206 and r.getheader('Content-Range', '').startswith(f'bytes {start}-'):
                    tail = net.read(r, end - start + 1, prefix=True)
                    head = (head if start == len(head) else head[:int.from_bytes(head[:4])]) + tail
    meta = probe_bytes(runtime, head)
    return {**meta, 'url': url, 'referer': ref, 'protocol': urlsplit(url).scheme,
            'format_id': 'direct', 'filesize': size, 'etag': etag or '',
            'head_sha256': hashlib.sha256(prefix).hexdigest(), 'head_size': len(prefix),
            'ext': 'mp4' if meta['vcodec'] != 'none' else 'm4a'}


class Inspector:
    def __init__(self, runtime):
        self.runtime = runtime
        self.net = Network(runtime, timeout=7, limit=85)
        self.warnings = []

    def read(self, url, ref='', *, page=False):
        with self.net.open(url, span=f'bytes=0-{HEADER-1}', referer=ref) as (r, final):
            mime = r.getheader('Content-Type', '').split(';')[0].strip().lower()
            head = self.net.read(r, HEADER, prefix=True)
            etag, size = r.getheader('ETag'), content_size(r)
            if not head:
                raise Problem('empty', NO_MEDIA)
            if (head.lstrip(b'\xef\xbb\xbf \t\r\n').startswith(b'#EXTM3U') or 'dash+xml' in mime
                    or re.search(rb'<MPD[\s>]', head[:2048])):
                from . import segments
                try:
                    if r.status == 206 and (not size or size > len(head)):
                        text, final = segments.get_manifest(self.net, final, ref)
                    else:
                        if r.status == 200:
                            head += self.net.read(r, segments.MAX_MANIFEST - len(head))
                        text = head.decode('utf-8-sig')
                except UnicodeError:
                    raise Problem('manifest', segments.UNSUPPORTED) from None
                return segments.parse(self.runtime, self.net, final, ref, text)
            if mime.startswith(('text/', 'application/xhtml')) or head.lstrip().startswith(b'<'):
                if not page:
                    raise Problem('media', NO_MEDIA)
                if r.status == 206 and (not size or size > len(head)):
                    with self.net.open(final, referer=ref) as (full, _):
                        head = self.net.read(full, MAX_PAGE)
                elif r.status == 200:
                    head += self.net.read(r, MAX_PAGE - len(head))
                try:
                    text = head.decode(r.headers.get_content_charset() or 'utf-8', errors='replace')
                except (LookupError, UnicodeError):
                    text = head.decode('utf-8', errors='replace')
                return self.html(final, text, nested=bool(ref))
            if page and mime.startswith('image/'):
                return [media_item('图片', [], images=[verified_image(final, ref, head, size, etag)])]
        return [direct(self.runtime, self.net, final, ref, head, size, etag)]

    def html(self, url, text, nested):
        page = Page(url)
        page.feed(text)
        items = []
        last = None
        for title, sources, poster in page.candidates(text):
            formats = []
            for src in sources:
                try:
                    parts = self.read(src, url)
                    for source in parts:
                        formats.append(dict(source, format_id=str(len(formats) + 1)))
                except Problem as exc:
                    last = exc
            if formats:
                cover = cover_ref(self.net, poster, url)
                items.append(media_item(title, formats, cover))
        if not items and not nested:
            for raw in page.embeds[:3]:
                inner = urljoin(url, raw)
                if urlsplit(inner).hostname == urlsplit(url).hostname and inner != url:
                    try:
                        items.extend(self.link(inner, url))
                    except Problem as exc:
                        last = exc
        if not items and page.images and not page.groups:
            refs = [image_ref(self.net, raw, url) for raw in dict.fromkeys(page.images)]
            if not all(refs):
                raise Problem('gallery', '图集中包含不受支持的地址，无法可靠地保留原序号。')
            if len(refs) > MAX_IMAGES:
                raise Problem('gallery', '图集超过本地助手一次支持的数量。')
            items.append(media_item(page.title or '网页图集', [], images=refs))
        if not items:
            if last:
                raise last
            if re.search(r'请先登录|安全验证|人机验证|captcha|sign in to (?:continue|view)', text[:20000], re.I):
                raise Problem('access', LOGIN)
            raise Problem('empty', NO_MEDIA)
        return items

    def link(self, url, ref=''):
        from .sites import extract

        self.net.valid(url)
        site_items = extract(self, url)
        if site_items is not None:
            return site_items
        values = self.read(url, ref, page=True)
        if values and 'options' not in values[0]:
            return [media_item('直链媒体', values, platform='直链')]
        return values

    def inspect(self, text):
        from app.core import extract_urls

        if not isinstance(text, str) or len(text) > 16000:
            raise Problem('input', '分享内容过长，请只发送需要解析的链接。')
        urls = extract_urls(text)
        if not 1 <= len(urls) <= 5:
            raise Problem('input', '请提供 1 到 5 个公开媒体链接或包含链接的分享文案。')
        for url in urls:
            self.net.valid(url)
        items = []
        last = None
        for number, url in enumerate(urls, 1):
            try:
                items.extend(self.link(url))
            except Problem as exc:
                last = exc
                self.warnings.append(f'第 {number} 个链接：{exc}')
            if len(items) >= MAX_ITEMS:
                self.warnings.append(f'最多列出前 {MAX_ITEMS} 个作品。')
                break
        if not items:
            raise last or Problem('empty', NO_MEDIA)
        return dict(items=items[:MAX_ITEMS], warnings=self.warnings)
