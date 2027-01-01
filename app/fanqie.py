"""番茄小说网页版。按当前登录的阅读权限保存网页实际展示的章节。"""
import base64
import hashlib
import html
import json
import math
import os
import re
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack, suppress
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

from . import config, fastdl, login_check, pacing, secure_store

DOMAIN = 'fanqienovel.com'
_SITE = 'https://fanqienovel.com'
_ID = re.compile(r'[1-9][0-9]{0,19}')
_LOCKED = '番茄小说网页版尚未开放本章，请登录有阅读权限的账号后再试'
_CHANGED = '番茄小说的目录或可读范围已变化，请重新解析'
# 按两次请求的开始时间计，上一章的网络和写盘时间已包含在内。逐章串行，不预取。
_AUTO_GAP = .30
_not_before = 0.0
# 网页字体 dc027189e0ba4cd，按 U+E3E8 起的码位顺序记录可见字形。空位不转换。
_GLYPHS = (
    'D在主特家军然表场4要只v和·6别还g现儿岁··此象月3出战工相'
    'o男直失世F都平文什VO将真T那当·会立些u是十张学气大爱两命全'
    '后东性通被1它乐接而感车山公了常以何可话先pi叫轻M士w着变尔快'
    'l个说少色里安花远7难师放t报认面道S·克地度I好机U民写把万同'
    '水新没书电吃像斯5为y白几日教看但第加候作上拉住有法r事应位利你'
    '声身国问马女他Y比父xAHNsX边美对所金活回意到z从j知又内因'
    '点Q三定8Rb正或夫向德听更·得告并本q过记L让打f人就者去原满'
    '体做经K走如孩cG给使物·最笑部·员等受k行一条果动光门头见往自'
    '解成处天能于名其发总母的死手入路进心来h时力多开已许d至由很界n'
    '小与Z想代么分生口再妈望次西风种带J·实情才这·E我神格长觉间年'
    '眼无不亲关结0友信下却重己老2音字m呢明之前高PB目太e9起棱她'
    '也W用方子英每理便四数期中C外样a海们任'
)
_TEXT = {0xe3e8 + i: c for i, c in enumerate(_GLYPHS) if c != '·'}
_PRIVATE = re.compile(r'[\ue000-\uf8ff\ufffd]')


class FanqieError(Exception):
    def __init__(self, message, *, verify_page=''):
        super().__init__(message)
        self.verify_page = verify_page


class LoginRequired(FanqieError):
    pass


class _UnknownFont(FanqieError):
    pass


class _RateLimited(FanqieError):
    def __init__(self, seconds):
        self.seconds = math.ceil(seconds)
        super().__init__(f'番茄小说暂时限制了访问频率，请在 {self.seconds} 秒后继续下载')


def _retry_after(value):
    value = (value or '').strip()
    if re.fullmatch(r'[0-9]{1,12}', value):
        return max(1, int(value))
    try:
        return max(1, math.ceil(parsedate_to_datetime(value).timestamp() - time.time()))
    except (ValueError, TypeError, OverflowError, OSError):
        return 30


class ChapterCache:
    """一个任务一份断点。只有完整、核对过的章节才原子写入，任务清单只保留随机编号。"""

    def __init__(self, token='', *, workspace=None):
        self.token = token if re.fullmatch('[a-f0-9]{32}', token) else uuid.uuid4().hex
        # 安卓队列已经分配、校验并清理每个任务的私有工作目录。
        self.folder = Path(workspace, 'chapters') if workspace else Path(config.DATA, 'fanqie-parts', self.token)
        if self.folder.is_symlink():
            raise FanqieError('章节缓存位置已变化，请重新下载')

    def available(self):
        """续传只看文件目录。短文件连最小的分章记录都放不下，其他文件生成时再解密核对。"""
        found = set()
        if self.folder.is_symlink():
            raise FanqieError('章节缓存位置已变化，请重新下载')
        if not self.folder.exists():
            return found
        with os.scandir(self.folder) as files:
            for entry in files:
                if not re.fullmatch(r'[1-9][0-9]{0,19}\.part', entry.name):
                    continue
                if entry.is_symlink():
                    raise FanqieError('章节缓存位置已变化，请重新下载')
                with suppress(FileNotFoundError):
                    if entry.is_file() and entry.stat(follow_symlinks=False).st_size >= 16:
                        found.add(entry.name[:-5])
        return found

    @staticmethod
    def _record(path):
        try:
            return secure_store.read_json(path)
        except Exception as exc:
            # 安卓桥接层会直接抛出 Java 的认证失败异常。只将这一类损坏视为缺失。
            if type(exc).__name__.rsplit('.', 1)[-1] != 'AEADBadTagException':
                raise
            return None

    def metadata(self, book_id, root, settings, check):
        """只在生成 EPUB 时读取。保存失败或中途暂停，下次直接复用已取得的封面和简介。"""
        from .core import sniff_ext
        path = self.folder / 'meta.json'
        if path.is_symlink() or path.with_suffix('.json.tmp').is_symlink():
            raise FanqieError('书籍信息缓存位置已变化，请重新下载')
        record = self._record(path)
        description = _description(root)
        if (isinstance(record, list) and len(record) == 3 and record[0] == book_id
                and isinstance(record[1], str) and isinstance(record[2], str)):
            description = record[1] or description
            try:
                data = base64.b64decode(record[2], validate=True)
            except ValueError:
                data = b''
            ext = sniff_ext(data[:16])
            if ext in _IMAGE_TYPES and len(data) <= _IMAGE_LIMIT:
                if description != record[1]:
                    secure_store.write_json(path, [book_id, description, record[2]])
                return description, (data, ext)
        cover = _cover(root, settings)
        check()
        if cover or description:
            encoded = base64.b64encode(cover[0]).decode('ascii') if cover else ''
            secure_store.write_json(path, [book_id, description, encoded])
        return description, cover

    def read(self, book_id, number, pictures=None):
        path = self.folder / f'{number}.part'
        if path.is_symlink():
            raise FanqieError('章节缓存位置已变化，请重新下载')
        row = self._record(path)
        if not (isinstance(row, list) and len(row) in (4, 5) and row[:2] == [book_id, number]
                and isinstance(row[2], str) and row[2].strip()):
            return None
        if row[3:] == ['', 'txt-image-only']:
            return row[2], ''
        if not isinstance(row[3], str) or not row[3].strip():
            return None
        if len(row) == 5:
            # 带图章连同图片一起缓存，临时网址过期后仍能离线重建。旧的纯文本断点继续可用。
            from .core import sniff_ext
            lines = [line for line in row[3].splitlines() if line.strip()]
            if not isinstance(row[4], list) or not row[4]:
                return None
            restored = {}
            try:
                for i, encoded in row[4]:
                    if (type(i) is not int or not 0 <= i < len(lines) or lines[i] != '［插图］'
                            or i in restored or not isinstance(encoded, str)):
                        return None
                    data = base64.b64decode(encoded, validate=True)
                    ext = sniff_ext(data[:16])
                    if ext not in _IMAGE_TYPES or len(data) > _IMAGE_LIMIT:
                        return None
                    restored[i] = data, ext
            except (ValueError, TypeError):
                return None
            if pictures is not None:
                pictures.update(restored)
        return row[2], row[3]

    def write(self, book_id, number, title, body, pictures=None):
        if any((self.folder / f'{number}.part{suffix}').is_symlink() for suffix in ('', '.tmp')):
            raise FanqieError('章节缓存位置已变化，请重新下载')
        row = [book_id, number, title, body]
        if pictures:
            row.append([[i, base64.b64encode(data).decode('ascii')] for i, (data, _) in pictures.items()])
        elif body == '':
            # 纯插图章导出 TXT 时只留章名，不让它在生成时被误判成未下载。
            row.append('txt-image-only')
        secure_store.write_json(self.folder / f'{number}.part', row)

    def clear(self):
        with suppress(OSError):
            for path in self.folder.iterdir():
                if re.fullmatch(r'(?:[0-9]{1,20}\.part|meta\.json)(?:\.tmp)?', path.name):
                    with suppress(OSError):
                        path.unlink()
            self.folder.rmdir()


def _cookies(path):
    if path is None:
        from . import site_login
        path = site_login.path_of(DOMAIN)
    return secure_store.load_cookies(path)


def _session(settings, cookie_path=None):
    session = requests.Session()
    fastdl.use_proxy(session, settings.proxy)
    cookies = _cookies(cookie_path)
    for cookie in login_check.of_site(DOMAIN, cookies):
        if not cookie.is_expired():
            session.cookies.set_cookie(cookie)
    return session


def _login_identity(cookies):
    return {(c.name, c.value) for c in login_check.login_cookies(DOMAIN, cookies)}


_SHELF = _SITE + '/bookshelf'
_SHELF_INFO = '/reading/bookapi/bookshelf/info/v:version/?aid=1967&iid=0&version_code=57700&update_version_code=57700'
_SHELF_CHANGED = '番茄书架数据不完整，请刷新书架后重试'
_SHELF_EXPIRED = '番茄书架登录已失效，请重新登录番茄小说'
_shelf_lock = threading.Lock()
_shelf_cache = None


def _shelf_account(cookies):
    identity = sorted(_login_identity(cookies))
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest() if identity else ''


def shelf_current(account, *, cookie_path=None):
    """选择前复核本机登录，切换账号或退出后旧书架失效。"""
    return bool(account) and account == _shelf_account(_cookies(cookie_path))


def _shelf_list(session, path, field, ids=None):
    headers = {'Referer': _SHELF, 'Accept': 'application/json, text/plain, */*'}
    if ids is not None:
        headers['Origin'] = _SITE
    try:
        response = session.request('GET' if ids is None else 'POST', _SITE + path, headers=headers,
                                   json=None if ids is None else {'book_ids': ids}, timeout=15, allow_redirects=False)
    except requests.RequestException:
        raise FanqieError('连接番茄书架失败，请检查网络后重试') from None
    status = response.status_code
    if response.headers.get('bdturing-verify'):
        raise FanqieError('番茄小说要求安全验证，请在官网完成验证后刷新书架', verify_page=_SHELF)
    if status in (401, 403) or 300 <= status < 400:
        raise LoginRequired(_SHELF_EXPIRED)
    if status == 429:
        raise FanqieError('番茄小说访问过于频繁，请稍后刷新书架')
    if status != 200:
        raise FanqieError(f'读取番茄书架失败（HTTP {status}），请稍后重试')
    try:
        result = response.json()
    except ValueError:
        raise FanqieError(_SHELF_CHANGED) from None
    if not isinstance(result, dict):
        raise FanqieError(_SHELF_CHANGED)
    if result.get('code') in (-1, 401, 403):
        raise LoginRequired(_SHELF_EXPIRED)
    data = result.get('data')
    if result.get('code') != 0 or not isinstance(data, dict) or field not in data:
        raise FanqieError('无法读取番茄书架，请检查网页登录状态后重试')
    rows = data[field]
    if rows is None and ids is None:
        return []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise FanqieError(_SHELF_CHANGED)
    return rows


def _shelf_books(session):
    # 书架同时记录阅读和听书。保留书架顺序，同一书号优先使用阅读记录的分组。
    entries = {}
    for row in _shelf_list(session, _SHELF_INFO, 'book_shelf_info'):
        number = str(row.get('book_id'))
        if not _ID.fullmatch(number):
            continue
        if number not in entries or str(entries[number].get('book_type')) != '0':
            entries[number] = row
    if not entries:
        return [], 0
    details = _shelf_list(session, '/api/book/simple/info', 'bookList', list(entries))
    if not details:
        raise FanqieError(_SHELF_CHANGED)
    by_id = {str(row.get('book_id')): row for row in details}
    books = []
    for number, entry in entries.items():
        info = by_id.get(number, {})
        if str(entry.get('book_type', info.get('book_type'))) != '0' or str(info.get('genre')) not in ('0', '6'):
            continue
        try:
            visible = json.loads(info['visibility_info'])['2503']['final_platform_visibility']
            if not int(visible):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        title = _line(info, 'book_name')
        if title:
            books.append(dict(title=title, url=f'{_SITE}/page/{number}', group=_line(entry, 'group_name'),
                              cover=_image_url(info.get('thumb_url'))))
    return books, len(entries) - len(books)


def bookshelf(settings, *, cookie_path=None, refresh=False):
    """只在内存保留当前账号的书架，最长六小时，临近封面签名到期时提前刷新。"""
    from .parse_cache import _ends
    global _shelf_cache
    with _shelf_lock, _session(settings, cookie_path) as session:
        account = _shelf_account(session.cookies)
        if not account:
            _shelf_cache = None
            raise LoginRequired('请先登录番茄小说，再打开我的番茄书架')
        now = time.time()
        if _shelf_cache and not refresh:
            until, saved = _shelf_cache
            if saved['account'] == account and now < until:
                return dict(saved, books=[book.copy() for book in saved['books']])
        _shelf_cache = None
        books, skipped = _shelf_books(session)
        if not shelf_current(account, cookie_path=cookie_path):
            raise LoginRequired('番茄小说登录已变化，请重新打开书架')
        until = now + 6 * 3600
        for book in books:
            if expires := _ends(book['cover']):
                until = min(until, expires - 60)
        saved = dict(account=account, books=books, skipped=skipped)
        _shelf_cache = until, saved
        return dict(saved, books=[book.copy() for book in books])


def match(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ('http', 'https') or parts.netloc.lower() not in ('fanqienovel.com', 'www.fanqienovel.com'):
        return None
    m = re.fullmatch(r'/(page|reader)/([1-9][0-9]{0,19})/?', parts.path)
    return m.groups() if m else None


def _missing_page(page, kind, number):
    """只归类，不回显网页片段、账号、Cookie 或正文。"""
    if not page.strip():
        return FanqieError('番茄小说返回空响应，请稍后从断点继续')
    title = re.search(r'<title\b[^>]*>(.*?)</title>', page, re.I | re.S)
    if re.search(r'安全验证|人机验证|访问验证|验证码|请完成验证|verifycenter|滑块验证|captcha[-_.]verify', page, re.I):
        return FanqieError('番茄小说要求安全验证，请打开网页完成验证，再从断点继续',
                           verify_page=f'{_SITE}/{kind}/{number}')
    if title and re.search(r'登录|登陆|sign in', title[1], re.I):
        return LoginRequired('番茄小说返回登录页面，请重新登录后继续')
    if re.search(r'请求过于频繁|访问过于频繁|访问频繁|操作过于频繁|访问受限', page):
        return FanqieError('番茄小说暂时限制访问，请稍后再从断点继续')
    form = '阅读页' if 'muye-reader-content' in page else 'HTML' if '<' in page else '非网页内容'
    return FanqieError(f'番茄小说缺少网页数据（{form}，{len(page)} 字符），请检查网页能否正常打开')


def _read(session, kind, number):
    global _not_before
    pacing.check()
    if kind not in ('reader', 'page') or not _ID.fullmatch(number):
        raise FanqieError(_CHANGED)
    remaining = _not_before - time.monotonic()
    if remaining > 0:
        raise _RateLimited(remaining)
    try:
        response = session.get(f'{_SITE}/{kind}/{number}', timeout=15, allow_redirects=False)
    except requests.RequestException as exc:
        raise FanqieError('连接番茄小说失败，请检查网络后重试') from exc
    if response.status_code in (401, 403):
        raise LoginRequired('番茄小说拒绝了访问，请检查登录状态及网页阅读权限')
    if response.status_code == 429:
        delay = _retry_after(response.headers.get('Retry-After'))
        _not_before = max(_not_before, time.monotonic() + delay)
        raise _RateLimited(delay)
    if response.status_code != 200:
        raise FanqieError(f'番茄小说未返回阅读页面（HTTP {response.status_code}），请稍后重试')
    try:
        page, marker, script = response.content.decode('utf-8').partition('window.__INITIAL_STATE__')
        if not marker:
            raise _missing_page(page, kind, number)
        if not script.lstrip().startswith('='):
            raise FanqieError('番茄小说的网页数据标记已变化，请检查网页登录状态')
        # 会员阅读页的实验配置含裸 undefined。只修正这一字段，正文中的同名文字保持原样。
        payload = script.lstrip()[1:].lstrip().replace('"libra":undefined', '"libra":null')
        state, _ = json.JSONDecoder().raw_decode(payload)
        if kind == 'page':
            row = state['page']
            if str(row['bookId']) != number:
                raise FanqieError(_CHANGED)
            return row, ''
        row = state['reader']['chapterData']
        if not _readable(row):
            raise LoginRequired(_LOCKED)
        if str(row['itemId']) != number or not _ID.fullmatch(str(row['bookId'])):
            raise FanqieError(_CHANGED)
        row['_illustrations'] = {}
        return row, _body(page, row.get('content'), state['common'].get('css') or '', row['_illustrations'])
    except UnicodeDecodeError as exc:
        raise FanqieError('番茄小说的网页编码异常，未保存本章') from exc
    except json.JSONDecodeError as exc:
        reason = '出现未定义字段' if exc.doc.startswith('undefined', exc.pos) else '网页数据不完整或格式已变化'
        raise FanqieError(f'番茄小说{reason}（位置 {exc.pos}），未保存') from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        reason = '目录' if kind == 'page' else '章节'
        raise FanqieError(f'番茄小说网页缺少{reason}信息，请核对登录和网页阅读权限') from exc


def _readable(row):
    return (isinstance(row, dict) and row.get('isChapterLock') is False and row.get('needPay') in (0, '0')
            and row.get('isPaidStory') is False and row.get('isPaidPublication') is False)


# 从可见阅读区顺序读取。作者的插图自带一层 div，不能把它的结束标签当作整章结尾。
_BLOCK = re.compile(
    r'\s*(?:<p>(?P<text>[^<]*)</p>|'
    r'<div data-fanqie-type="image"(?: source="[^"]*")?>\s*'
    r'<p class="picture"(?: group-id="[0-9]+")?>\s*'
    r'<img src="(?P<src>[^"<>]+)"(?: (?:width|height|alt)="[^"<>]*")*\s*/?>\s*</p>\s*'
    r'(?:<p class="pictureDesc"(?: group-id="[0-9]+")?>(?P<caption>[^<]*)</p>\s*)?</div>)')
_END = re.compile(r'\s*</div>')
_IMAGE_TAG = re.compile(r"""<(?:div data-fanqie-type|p class|img src)='[^'"<>]*'(?: [a-z-]+='[^'"<>]*')*(?: alt)?\s*/?>""")


def _image_markup(source):
    """阅读页有时用单引号和无值 alt，章节数据用双引号和空 alt。只统一标签，保留图注和正文。"""
    return _IMAGE_TAG.sub(lambda m: m[0].replace("'", '"').replace(' alt />', ' alt=""/>'), source)


def _body(page, content, css, pictures=None):
    visible = re.search(r'<div class="muye-reader-content\b[^"]*">\s*<div>', page)
    mismatch = '番茄小说网页未显示与本章一致的正文'
    if not visible or not isinstance(content, str) or not content:
        raise FanqieError(mismatch)
    body = _image_markup(page[visible.end():])
    pos = 0
    lines, images = [], {}
    while block := _BLOCK.match(body, pos):
        pos = block.end()
        if block['src']:
            images[len(lines)] = html.unescape(block['src'])
            lines.append('［插图］')
        paragraph = html.unescape(block['text'] or block['caption'] or '').strip()
        if paragraph:
            lines.extend(line for line in paragraph.splitlines() if line.strip())
    if not _END.match(body, pos):
        raise FanqieError('番茄小说正文格式已变化，无法完整保存文字')
    if html.unescape(body[:pos]) != html.unescape(_image_markup(content)).rstrip():
        raise FanqieError(mismatch)
    if pictures is not None:
        pictures.update(images)
    text = '\n\n'.join(lines)
    if not text.strip():
        raise FanqieError('未找到番茄小说正文')
    if _PRIVATE.search(text):
        if '/dc027189e0ba4cd.' in css:
            text = text.translate(_TEXT)
        if _PRIVATE.search(text):
            raise _UnknownFont('番茄小说的网页字体已变化，无法识别部分文字，未保存文件')
    return text


def _chapter(session, number, check):
    """同一章偶尔会缺少可识别的字体信息。只重读一次，并照常核对权限和正文。"""
    try:
        return _read(session, 'reader', number)
    except _UnknownFont:
        pacing.wait(1)
        check()
        return _read(session, 'reader', number)


def _directory(row):
    try:
        chapters = [c for volume in row['chapterListWithVolume'] for c in volume]
        ids = [str(c['itemId']) for c in chapters]
        if (len(ids) != int(row['chapterTotal']) or len(set(ids)) != len(ids)
                or not all(_ID.fullmatch(n) for n in ids)):
            raise FanqieError(_CHANGED)
    except (KeyError, ValueError, TypeError) as exc:
        raise FanqieError(_CHANGED) from exc
    available = []
    for c, number in zip(chapters, ids):
        if not _readable(c):
            break
        available.append(number)
    if not available:
        raise LoginRequired(_LOCKED)
    return available, len(ids)


def _line(row, key):
    return ' '.join(str(row.get(key) or '').split())


def resolve(item, settings, *, cookie_path=None):
    kind, number = item
    with _session(settings, cookie_path) as session:
        row, _ = _chapter(session, number, pacing.check) if kind == 'reader' else _read(session, kind, number)
    series = kind == 'page'
    chapters, total = _directory(row) if series else ([number], 1)
    name = _line(row, 'bookName')
    if not name or not series and not _line(row, 'title'):
        raise FanqieError(_CHANGED)
    title = name if series else name + ' ' + _line(row, 'title')
    if len(chapters) < total:
        title += '（试读）'
    book = dict(kind='series' if series else 'novel', id=number, count=len(chapters), total=total, chapters=chapters)
    return dict(extractor_key='FanqieNovel', id=f'{kind}-{number}', title=title, uploader=_line(row, 'author'),
                webpage_url=f'{_SITE}/{kind}/{number}', vd_novel=book)


_IMAGE_TYPES = ('jpg', 'png', 'gif', 'webp')
_IMAGE_LIMIT = 8 * 1024 * 1024


def _image_url(url):
    if not isinstance(url, str):
        return ''
    if url.startswith('http://'):
        url = 'https://' + url[7:]
    try:
        parts = urlsplit(url)
    except ValueError:
        return ''
    if parts.scheme == 'https' and re.fullmatch(r'[a-zA-Z0-9.-]+\.(?:byteimg|fqnovelpic|fanqiesdkpic)\.com', parts.netloc, re.I):
        return url
    return ''


def _image(urls, settings):
    """只访问番茄图片域名的 HTTPS 地址。临时链接不写入成品，图片请求不带账号信息。"""
    from .core import sniff_ext
    with requests.Session() as images:
        fastdl.use_proxy(images, settings.proxy)
        for url in dict.fromkeys(map(_image_url, urls)):
            if not url:
                continue
            try:
                with images.get(url, timeout=15, stream=True, allow_redirects=False) as response:
                    if response.status_code != 200:
                        continue
                    data = bytearray()
                    for chunk in response.iter_content(64 * 1024):
                        data.extend(chunk)
                        if len(data) > _IMAGE_LIMIT:
                            break
                    ext = sniff_ext(data[:16])
                    if len(data) <= _IMAGE_LIMIT and ext in _IMAGE_TYPES:
                        return bytes(data), ext
            except (requests.RequestException, ValueError):
                continue
    return None


def _cover(metadata, settings):
    return _image((metadata.get('thumbUrl'), metadata.get('thumbUri')), settings)


def _description(root):
    value = root.get('abstract')
    return value.strip() if isinstance(value, str) else ''


def _parts(row, body, index, ext, settings, check):
    title = _line(row, 'title')
    if not title:
        raise FanqieError(_CHANGED)
    pictures = {}
    sources = row.get('_illustrations', {})
    if ext == 'epub':
        for position, url in sources.items():
            check()
            picture = _image((url,), settings)
            if picture is None:
                raise FanqieError(f'第 {index} 章未保存，未能读取本章插图，请稍后重试')
            pictures[position] = picture
            check()
    elif sources:
        body = '\n\n'.join(line for i, line in enumerate(body.split('\n\n')) if i not in sources)
    return title, body, pictures


def _assemble(stream, ext, info, root, note, entries, front, check, progress):
    """按书目顺序逐章输出，不把整本或全部插图留在内存里。"""
    count = info['vd_novel']['count']
    stage = f'正在生成 {ext.upper()}'
    with ExitStack() as stack:
        epub = None
        if ext == 'epub':
            from .novel_epub import Epub
            metadata, description, cover = front()
            check()
            epub = stack.enter_context(Epub(stream))
            epub.begin_text(info['title'], _line(metadata, 'author'), description, info['webpage_url'], cover, note)
            if not cover:
                note += '，未取得封面'
            if not description:
                note += '，网页未提供简介'
        else:
            header = f"{_line(root, 'bookName')}\n作者：{_line(root, 'author')}\n番茄小说 · {note}\n{info['webpage_url']}\n"
            stream.write(header.encode('utf-8'))
        last = time.monotonic()
        for index, (title, body, pictures) in enumerate(entries, 1):
            if epub:
                epub.text_chapter(index, title, body, pictures)
            else:
                stream.write(f'\n\n{title}\n\n{body}\n'.encode('utf-8'))
            if progress and time.monotonic() - last >= .5:
                progress(count, count, f'{stage} · {index}/{count} 章')
                last = time.monotonic()
            check()
        if epub:
            epub.end()
    return note


def save(settings, info, stream, ext, *, progress=None, should_stop=None, cache=None, cookie_path=None):
    book = info['vd_novel']
    series = book['kind'] == 'series'
    item = ('page' if series else 'reader', book['id'])
    if ext not in ('txt', 'epub') or match(info.get('webpage_url', '')) != item:
        raise FanqieError(_CHANGED)

    def check():
        if should_stop and should_stop():
            raise InterruptedError
        if signed_in and _login_identity(_cookies(cookie_path)) != signed_in:
            raise LoginRequired('番茄小说已退出或切换账号，请重新解析')

    with _session(settings, cookie_path) as session, ExitStack() as stack:
        signed_in = _login_identity(session.cookies)
        check()
        root, body = _read(session, *item) if series else _chapter(session, book['id'], check)
        chapters, total = _directory(root) if series else ([item[1]], 1)
        count = len(chapters)
        old = book.get('chapters') or []
        if (series and count == total and 0 < len(old) == book['count'] == book['total'] < total
                and chapters[:len(old)] == old):
            # 整本目录只在末尾新增了可读章节。旧章节断点仍按原书号和章节号复用。
            book.update(chapters=chapters, count=count, total=total)
        elif chapters != old or count != book['count'] or total != book['total']:
            raise FanqieError(_CHANGED)
        note = f'整本 · 共 {total} 章' if series else '单章'
        if count < total:
            note = f'试读前 {count} 章，共 {total} 章'
        gap = settings.parse_gap or _AUTO_GAP
        slowed = False

        def read_next(index, number):
            nonlocal gap, slowed
            while True:
                while (left := pacing.turn(_SITE, DOMAIN, count, gap)) > 0:
                    pacing.wait(min(left, .2))
                    check()
                try:
                    return _chapter(session, number, check)
                except _RateLimited as exc:
                    # 一次下载最多自动恢复一次。长时间或反复限流时保留断点。
                    if slowed or exc.seconds > 120:
                        raise
                    slowed, gap = True, max(gap, 1)
                    if progress:
                        progress(index - 1, count, f'网站限速，等待 {exc.seconds} 秒后降速继续')
                    while (left := _not_before - time.monotonic()) > 0:
                        if left > 120:
                            raise _RateLimited(left)
                        check()
                        pacing.wait(min(left, .2))
                    check()

        def fetch(index, number):
            check()
            try:
                row, text = read_next(index, number)
            except FanqieError as exc:
                raise FanqieError(f'第 {index} 章未保存，{exc}', verify_page=exc.verify_page) from exc
            check()
            if str(row['bookId']) != book['id']:
                raise FanqieError(_CHANGED)
            parts = _parts(row, text, index, ext, settings, check)
            cache.write(book['id'], number, *parts)
            return parts

        if series:
            if cache is None:
                cache = ChapterCache(workspace=stack.enter_context(tempfile.TemporaryDirectory()))
            available = cache.available()
            previous = 0
            for index, number in enumerate(chapters, 1):
                if number in available:
                    continue
                if progress and index > previous + 1:
                    progress(index - 1, count, f'从第 {index} 章继续')
                fetch(index, number)
                previous = index
                if progress:
                    progress(index, count)
                check()

        def front():
            if series:
                return root, *cache.metadata(book['id'], root, settings, check)
            metadata = _read(session, 'page', str(root['bookId']))[0]
            check()
            return metadata, _description(metadata), _cover(metadata, settings)

        def entries():
            if not series:
                yield _parts(root, body, 1, ext, settings, check)
                return
            for index, number in enumerate(chapters, 1):
                pictures = {}
                saved = cache.read(book['id'], number, pictures)
                if saved and (ext == 'txt' or saved[1]):
                    yield saved[0], saved[1], pictures
                else:
                    # 文件名能命中但内容失效时，只重取这一章，不发布缺章成品。
                    if progress:
                        progress(index - 1, count, f'正在修复第 {index} 章')
                    repaired = fetch(index, number)
                    if progress:
                        progress(count, count, f'正在生成 {ext.upper()}')
                    yield repaired

        if progress:
            progress(count, count, f'正在生成 {ext.upper()}')
        check()
        note = _assemble(stream, ext, info, root, note, entries(), front, check, progress)
        check()
        if series:
            final, _ = _read(session, *item)
            if _directory(final) != (chapters, total):
                raise FanqieError(_CHANGED)
            check()
    return range(count + 1, total + 1), note
