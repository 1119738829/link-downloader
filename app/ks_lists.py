"""快手主页。用分享页核对作者和公开范围，用官网的作品栏、公开收藏栏翻页。
短剧标题只用来挑选待核对的作品，归属由该作品分享页的 serialId 决定。
"""
import datetime
import json
import re
import threading
import time
import urllib.parse
import uuid
from collections import Counter

from . import fastdl, human_check, ks_catalog, ks_web, login_check, pacing

PROFILE = (r'(?:(?:www\.|live\.)?kuaishou\.com/profile/|'
           r'(?:[cm]\.kuaishou\.com|m\.gifshow\.com|v\.m\.chenzhongtech\.com)/fw/user/)'
           r'([A-Za-z0-9_-]{1,64})/?(?=[?#]|$)')
PROFILE_URL = re.compile(r'^https?://' + PROFILE)
HOME = 'https://www.kuaishou.com/profile/'
WORK = ks_catalog.WORK
phone = None
_lock = threading.RLock()
_sessions = {}
_IDLE = 300
_MESSAGES = {
    'private': '快手主页为私密账号或内容不可见',
    'hidden': '这个快手主页未公开收藏',
    'empty': '快手主页没有更多公开作品',
    'login': '快手主页需要登录，请在「网站登录」里登录快手后重新解析',
    'limit': '快手主页提示访问频繁，已停止读取，请稍后重新解析',
    'verify': '快手主页要求人机验证，已停止读取',
    'server': '快手主页提示服务器异常，请稍后重新解析',
    'forbidden': '快手主页拒绝了这次访问，已停止读取，请稍后重新解析',
    'timeout': '快手主页未返回更多作品，请稍后重新解析',
    'expired': '快手主页已关闭，需要继续时请重新解析',
    'failed': '快手主页暂时无法读取，请检查快手登录或稍后重新解析',
    'repeated': '快手主页重复返回了同一页，已停止读取',
}


def challenge(html):
    """普通直播站跳转页也会加载验证组件。只认验证页面、跳转指令或实际展示的提示。"""
    if not html or 'window.INIT_STATE' in html:
        return False
    if re.fullmatch(r'\s*<script\b[^>]*\bsrc=["\x27][^"\x27]*captcha\.js(?:\?[^"\x27]*)?["\x27][^>]*>\s*(?:</script>)?\s*',
                    html, re.I):
        return True
    if re.search(r'<iframe\b[^>]*\bsrc\s*=\s*["\'][^"\']*captcha|'
                 r'(?:window\.)?location(?:\.href)?\s*=\s*["\'][^"\']*captcha', html, re.I):
        return True
    visible = re.sub(r'<(script|style)\b[^>]*>.*?</\1\s*>|<!--.*?-->', '', html, flags=re.I | re.S)
    return bool(re.search(r'\bcaptcha\b|安全验证|人机验证|验证码中间页|拖动滑块|请完成下列验证',
                          re.sub(r'<[^>]*>', ' ', visible), re.I))


def profile_id(url):
    m = PROFILE_URL.match(url or '')
    return m[1] if m else ''


def _id(value):
    return value if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', value) else ''


def _text(value):
    return ' '.join(value.split()) if isinstance(value, str) else ''


_EPISODE = r'第\s*[零〇一二三四五六七八九十百千\d]{1,8}\s*(?:集(?!体)|[话話](?![题題])|回(?![合忆憶]))'
_MARKER = re.compile(_EPISODE)
_PREFIX = re.compile(r'^[（(【\[]?' + _EPISODE + r'[）)】\]]?[\s:：|｜、，\-]*')
_NAMED = re.compile(r'《([^《》]+)》')
_EDITION = re.compile(r'第[零〇一二三四五六七八九十百千\d]+[季部篇]|番外|外传|续集|前传')
_ENDING = re.compile(r'(?:[\s:：|｜、，\-（(【\[]|(?<=》))(?:大结局|完结(?:篇)?|最终[集话話回]|最后一集|收官)'
                     r'(?:[（(]?[上中下][）)]?)?[）)】\]。!！~～]*$')


def _caption(title):
    """仅筛选待核对的作品。集号和归属仍以快手的剧集资料为准。"""
    name, leading = _PREFIX.subn('', title.partition('#')[0].strip() or title)
    # “第1话《剧名》 本话标题”保留完整剧名。不能吞掉季号、另一部剧名或剧名中的“第几集”。
    quoted = _NAMED.search(name)
    start = quoted.end() if quoted else 0
    rest = name[start:]
    if quoted and quoted.start() and not (leading or _MARKER.search(rest) or _ENDING.search(name)):
        return name
    if quoted and '《' in rest:
        return name
    if quoted and leading and rest.startswith(' ') and not _EDITION.match(rest.lstrip()):
        return quoted[1].strip()
    name = name[:start] + _MARKER.split(rest, maxsplit=1)[0].rstrip(' :：|｜、，(（【[-')
    name = _ENDING.sub('', name).rstrip(' :：|｜、，(（【[-')
    return quoted[1].strip() if quoted and len(name) == start else name


def _number(n):
    return int(n) if re.fullmatch(r'[0-9]{1,9}', str(n)) else 0


def _date(stamp):
    if type(stamp) is int and 0 < stamp < 10**13:
        zone = datetime.timezone(datetime.timedelta(hours=8))
        return datetime.datetime.fromtimestamp(stamp / 1000, zone).date().isoformat()
    return ''


def _cover(value):
    if isinstance(value, str) and re.match(r'https://[\w.-]+\.(?:kwimgs|yximgs|kuaishou)\.com/', value, re.I):
        return value
    return ''


def _dict(obj):
    return obj if isinstance(obj, dict) else {}


def _hidden(photo):
    return any(photo.get(k) for k in ('isAd', 'isPrivate', 'isDeleted', 'disableSensitivePhoto', 'isProhibited'))


def _paid(photo):
    return any(photo.get(k) in (True, '1', 'true') for k in ('needPay', 'isPaid', 'isPreview', 'isEncrypted'))


def series_info(photo, serial):
    serial = _dict(serial)
    sid, uid, title = _id(serial.get('serialId')), _id(photo.get('userEid')), _text(serial.get('title'))
    if _hidden(photo) or not (uid and sid and title and serial.get('valid') is True and serial.get('show') is True):
        return None
    message = _text(serial.get('msg'))
    m = re.search(r'共\s*(\d{1,5})\s*集', message)
    result = dict(id=sid, uid=uid, title=title, total=int(m[1]) if m else 0)
    index = re.search(r'第\s*(\d{1,5})\s*集', message)
    no = _number(serial.get('episodeNumber')) or (int(index[1]) if index else 0)
    if no and (not result['total'] or no <= result['total']):
        result['episode'] = no
    if _paid(photo):
        result['paid'] = True
    if date := _date(photo.get('timestamp')):
        result['date'] = date
    if (caption := _text(photo.get('caption'))) and caption != title:
        result['caption'] = caption
    return result


def _mobile_item(row):
    share = row.get('share_info')
    ids = urllib.parse.parse_qs(share.lstrip('?'), keep_blank_values=True).get('photoId', []) if isinstance(share, str) else []
    if len(ids) != 1 or not _id(ids[0]) or _hidden(row):
        return None
    cover = next((v.get('url') for v in row.get('coverUrls') or [] if isinstance(v, dict)), '')
    kind = str(row.get('photoType') or '')
    return dict(id=ids[0], author=row.get('userEid'), title=row.get('caption'), cover=cover,
                image='ATLAS' in kind or kind == 'SINGLE_PICTURE', time=row.get('timestamp'),
                duration=row.get('duration'), paid=_paid(row))


def profile(uid, state):
    """手机分享会同时给分享者和目标作者两份资料。只接收与路径相符的一份。"""
    result = dict(uid=uid, name='', avatar='', total=0, public=None, items={})
    values = [_dict(v) for v in _dict(state).values()]
    for row in values:
        p = _dict(row.get('userProfile'))
        user = _dict(p.get('profile'))
        eid = _id(user.get('eid'))
        if not eid or uid not in (eid, user.get('kwaiId'), str(user.get('user_id') or '')):
            continue
        permissions = _dict(p.get('userSettingOption'))
        if str(permissions.get('privacy_user', '0')) != '0':
            raise RuntimeError(_MESSAGES['private'])
        result.update(uid=eid, name=_text(user.get('user_name')), avatar=_cover(user.get('headurl')),
                      total=_number(_dict(p.get('ownerCount')).get('photo_public')),
                      public=p.get('showPhotoCollectTab') is True and str(permissions.get('not_public_collect')) == '0')
        for page in values:
            for item in page.get('feeds') or []:
                if _dict(item).get('userEid') == eid and (short := _mobile_item(item)):
                    result['items'][short['id']] = short
        break
    return result


def _rows(uid, items, fav=False):
    rows = {}
    for item in items:
        aid = _id(_dict(item).get('id'))
        author = _id(_dict(item).get('author'))
        if not aid or aid in rows or not author or not fav and author != uid:
            continue
        image, stamp, duration = bool(item.get('image')), item.get('time'), item.get('duration')
        rows[aid] = dict(id=aid, url=WORK + aid, title=_text(item.get('title')) or ('图文' if image else '视频') + ' ' + aid,
                         date=_date(stamp), image=image, duration=duration / 1000 if type(duration) is int and duration > 0 and not image else None,
                         thumbnail=_cover(item.get('cover')))
        if item.get('paid'):
            rows[aid]['paid'] = True
    return list(rows.values())


def _cookies(cookies):
    return [c for c in cookies or () if (c.domain.lstrip('.') == 'www.kuaishou.com'
            or c.domain_specified and c.domain.lstrip('.') == 'kuaishou.com') and c.name and c.value
            and not c.is_expired() and not re.search(r'[\r\n;]', c.name + c.value + (c.path or '/'))]


def login_lines(cookies):
    """对 www.kuaishou.com 设置主机专用 Cookie。不能将登录传给分享站或手机网页。"""
    names = login_check.SITES['kuaishou.com'][2]
    rows = sorted(_cookies(cookies), key=lambda c: c.name not in names)
    if not rows or rows[0].name not in names:
        return ''
    return '\n'.join(f'{c.name}={c.value}; Path={c.path or "/"}; Secure' +
                     ('; HttpOnly' if c.has_nonstandard_attr('HttpOnly') else '') for c in rows)


def _login(uid, settings):
    from . import core
    with core.new_ydl(core.base_options(settings, core._Logger())) as ydl:
        return _cookies(ydl.cookiejar.get_cookies_for_url(HOME + uid))


def _before_read():
    from .extractors import _kuaishou_pace, _look_around
    _look_around()
    _kuaishou_pace.wait()


def _inspect(aid, proxy=None):
    """只取公开手机分享页。没有明示剧集关联时，不能按片名补集。"""
    from yt_dlp import YoutubeDL
    from yt_dlp.networking import Request
    from .extractors import KuaishouShareIE, _kuaishou_pace
    _before_read()
    opts = dict(quiet=True, no_warnings=True, cachedir=False, proxy=proxy)
    with YoutubeDL(opts, auto_init=False) as ydl:
        ie = KuaishouShareIE(ydl)
        url = f'https://m.gifshow.com/fw/photo/{aid}'
        sent = human_check.sent(ydl.cookiejar)
        page = ie._download_webpage(Request(url, extensions={'timeout': 8}), aid, '核对快手短剧信息',
                                    headers=ie._MOBILE_HEADERS)
        if challenge(page):
            _kuaishou_pace.captcha(url, sent)
        photo = ie._mobile_data(aid, page)
        if not photo and 'window.INIT_STATE' not in page:
            raise RuntimeError('快手没有返回该集资料')
        return (photo or {}).get('ks_series')


class _Session:
    """同一作者的短剧共用已翻过的公开作品。缓存中不留请求参数、登录信息或原始页面。"""
    def __init__(self, author, cookies, fav=False):
        self.uid, self.key, self.fav = author['uid'], uuid.uuid4().hex, fav
        self.author = author
        self.pages, self.checked, self.series = [], {}, {}
        self.groups, self.titles = set(), set()
        self.lock = threading.RLock()
        self.tab = self.timer = None
        self.stopped = ''
        self.opened = time.monotonic()
        self.last_page = self.last_start = self.opened
        self.last_check = None
        self.skipped = 0
        _before_read()
        url = HOME + self.uid
        try:
            if phone is None:
                from . import webpage
                self.tab = webpage.PostsTab(url, _cookies(cookies), ks_web.OBSERVE)
            elif phone.openPosts(self.key, url, ks_web.OBSERVE, login_lines(cookies)):
                self.tab = phone
        except fastdl.Cancelled:
            raise
        except Exception:
            pass
        with _lock:
            old = _sessions.pop(next(iter(_sessions))) if len(_sessions) >= 4 else None
            _sessions[self.key] = self
        if old:
            old.close()
        self.touch()

    def touch(self):
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(_IDLE, _expire, args=(self.key,))
        self.timer.daemon = True
        self.timer.start()

    def close(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self.release()

    def release(self):
        tab, self.tab = self.tab, None
        if tab:
            tab.closePosts(self.key)

    def poll(self, n, series=False):
        if not self.tab:
            return {'block': 'failed'}
        if n > 1:
            _before_read()
            # 连翻几十页时给官网留出间隔。用户查看列表、核对候选花过的时间也计入。
            earliest = self.last_start + 1.5 if series else self.last_page + (3 if n <= 5 else 9)
            gap = earliest - time.monotonic()
            if gap > 0:
                pacing.wait(gap)
        self.last_start = time.monotonic()
        js = (ks_web.POLL.replace('__UID__', json.dumps(self.uid)).replace('__PAGE__', str(n))
              .replace('__FAV__', json.dumps(self.fav)))
        remaining = 18
        while remaining > 0:
            pacing.check()
            before = time.monotonic()
            try:
                raw = self.tab.readPosts(self.key, js)
                if raw and isinstance(data := json.loads(raw), dict):
                    return data
            except fastdl.Cancelled:
                raise
            except Exception:
                return {'block': 'failed'}
            pacing.wait(.25)
            remaining -= min(4, time.monotonic() - before)
        return {'block': 'timeout'}

    def page(self, n, series=False):
        """翻页停止时允许调用方拿同一页重试。目录翻页也可以利用这些页面。"""
        with self.lock:
            self.touch()
            if 1 <= n <= len(self.pages):
                return self.pages[n - 1]
            if n != len(self.pages) + 1 or n > 1 and not self.pages[-1]['more']:
                return {'rows': [], 'block': 'expired', 'more': False}
            # 官网一页可能只有广告或下架作品。只在明示还有下一页且权限正常时有限地向后读。
            for skip in range(3):
                asked = time.monotonic()
                data = self.poll(n + self.skipped + skip, series)
                self.last_page = time.monotonic()
                block = data.get('block')
                if self.fav and not block and data.get('public') is not True:
                    block = 'hidden'
                if block or data.get('items') or not data.get('more'):
                    break
            else:
                block = 'repeated'
            self.skipped += skip
            if block == 'verify' and human_check.refused(HOME + self.uid, asked, self.opened):
                from .extractors import _kuaishou_pace
                _kuaishou_pace.blocked = time.monotonic() + _kuaishou_pace.REST
            items = data.get('items') or []
            preview = False
            if n == 1 and not self.fav:
                user = self.author
                user['name'] = user['name'] or _text(data.get('name'))
                user['avatar'] = user['avatar'] or _cover(data.get('avatar'))
                if not items and block in ('failed', 'timeout', 'login', 'server') and user['items']:
                    # 匿名桌面页有时只返回错误。手机分享页明示的公开作品和入口仍然可用。
                    items = list(user['items'].values())
                    preview, block = block, ''
                else:
                    user['public'] = user.get('public') is not False and data.get('public') is True
                for item in items:
                    if mobile := user['items'].get(_dict(item).get('id')):
                        item['image'] = mobile['image']
                        item['paid'] = mobile['paid'] or item.get('paid')
                user['items'].clear()
            rows = [] if block in ('private', 'hidden', 'verify', 'limit', 'forbidden') else _rows(self.uid, items, self.fav)
            more = bool(rows and data.get('more') and not block and not preview)
            page = dict(rows=rows, more=more, block=block or ('' if rows else 'empty'))
            if preview:
                reason = (_MESSAGES['server'] if preview == 'server' else
                          '查看更多请在「网站登录」中登录快手后重新解析')
                page['hint'] = f'快手分享页展示了 {len(rows)} 个公开作品。{reason}'
            self.pages.append(page)
            if not more:
                self.release()
            return page

    def check(self, aid, proxy):
        if aid not in self.checked and not self.stopped:
            try:
                # 单集连续核对按请求开始时间限速，网页响应和用户停留时间不用再等一遍。
                if self.last_check is not None:
                    gap = self.last_check + .8 - time.monotonic()
                    if gap > 0:
                        pacing.wait(gap)
                self.last_check = time.monotonic()
                info = pacing.request(lambda: _inspect(aid, proxy))
                self.checked[aid] = info if info and info['uid'] == self.uid else None
            except fastdl.Cancelled:
                raise
            except Exception as exc:
                status = getattr(getattr(exc, 'cause', None), 'status', None)
                if human_check.asked(str(exc), HOME):
                    self.stopped = 'verify'
                elif status in (404, 410):
                    self.checked[aid] = None
                else:
                    self.stopped = {401: 'login', 403: 'forbidden', 429: 'limit'}.get(status, 'failed')
        return self.checked.get(aid)

    def discover(self, page, proxy):
        """同名作品连续出现时用一条分享页确认对应剧名和剧号。打开选集后再核对其余作品。"""
        if 'sources' not in page:
            items = [e for e in page['rows'] if not e['image'] and not e.get('paid')]
            counts = Counter(_caption(e['title']) for e in items)
            found, checks, groups = {}, 0, set()
            for e in items:
                title = _caption(e['title'])
                # 同一作者可能隔天重发同名短剧。作品文案相同，手机页给的剧名和编号却不同。
                group = title, e['date']
                if self.stopped or checks >= 3:
                    break
                if (not title or counts[title] < 2 and title not in self.titles and not _MARKER.search(e['title'])
                        or group in self.groups or group in groups):
                    continue
                checks += 1
                info = self.check(e['id'], proxy)
                if info:
                    groups.add(group)
                if info and 'ksseries:' + info['id'] not in self.series:
                    source = _source(info, e['id'], self.key)
                    found.setdefault(source['key'], source)
            # 一整页被接受后才记下分组。中途取消时，先前核实过的作品可从 checked 重放。
            self.groups.update(groups)
            self.titles.update(counts)
            self.series.update(found)
            page['sources'] = list(found.values())
        return page['sources']


def _expire(key):
    with _lock:
        session = _sessions.pop(key, None)
    if session:
        session.close()


def close_all():
    with _lock:
        keys = list(_sessions)
    for key in keys:
        _expire(key)


def _session(uid, session, fav=False):
    with _lock:
        page = _sessions.get(session)
    if page and (not uid or page.uid == uid) and page.fav == fav:
        return page
    return None


def _cursor(session, n, total, note='', block=''):
    gate = human_check.page('kuaishou.com', HOME + session.uid) if block == 'verify' else ''
    return dict(session=session.key, next=n, total=total, note=note, verify=gate)


def _page(session, n, seen, proxy):
    with session.lock:
        page = session.page(n)
        rows = [e for e in page['rows'] if e['url'] not in seen]
        sources = [] if page['block'] or session.fav else session.discover(page, proxy)
        block = page['block'] or session.stopped
        total, count = session.author['total'], len(rows) + len(seen)
        more = page['more'] and not block
        note = _MESSAGES.get(block, _MESSAGES['failed']) if block else page.get('hint', '')
        if session.fav and block == 'empty':
            note = '已读完公开收藏' if seen else '暂无公开收藏'
        if not rows and not block:
            note, more = _MESSAGES['repeated'], False
        if not note and not more and total > count:
            note = f'快手主页标注 {total} 个作品，网页仅返回 {count} 个可见作品'
        cursor = _cursor(session, n + 1 if more else 0, total, note, block)
        if sources:
            cursor['sources'] = sources
        return rows, cursor


def first(author, cookies, proxy=None):
    session = _Session(author, cookies)
    try:
        rows, state = _page(session, 1, set(), proxy)
    except Exception:
        _expire(session.key)
        raise
    if not rows:
        _expire(session.key)
        if author['public'] is not True or session.pages[0]['block'] != 'empty':
            raise RuntimeError(state['note'])
        state.update(total=0, next=0, note='暂无公开作品，可切换到公开收藏')
    sources = []
    if author['public']:
        uid = author['uid']
        sources.append(dict(key='ksfav:' + uid, uid=uid, kind='收藏夹', title='公开收藏', label='公开收藏', count=0))
    sources.extend(state.pop('sources', []))
    known = {s['key'] for s in sources}
    for info in ks_catalog.for_author(author['uid']):
        local = _source(info, info['ids'][0], '')
        if local['key'] not in known:
            local.update(label='本机选集 · ' + info['title'], local_catalog=True)
            sources.append(local)
    return rows, state, sources


def _source(info, video_id, session):
    label = '短剧 · ' + info['title']
    if date := info.get('date'):
        label += ' · ' + date
    return dict(key='ksseries:' + info['id'], uid=info['uid'], title=info['title'], label=label,
                kind='短剧', count=info.get('total') or 0, video_id=video_id, session=session)


def _progress(total, count, numbered=None):
    if numbered is not None and numbered < count:
        if numbered:
            known = f'有集号 {numbered} / {total} 集' if total else f'已有 {numbered} 个集号，快手未标明总集数'
            return f'{known}，另有 {count - numbered} 个作品未标明集号'
        head = f'共 {total} 集' if total else '快手未标明总集数'
        note = f'{head}，已核对 {count} 个作品'
        if total > count:
            note += f'，至少还有 {total - count} 集未核对'
        return note + f'。{count - numbered} 个作品未标明集号'
    note = f'共 {total} 集，已核对 {count} 集' if total else f'已核对 {count} 集，快手未标明总集数'
    if total and count < total:
        note += f'，还有 {total - count} 集未核对'
    return note


def _episode(entry, info):
    result = dict(entry)
    if no := _number(info.get('episode')):
        result['no'] = no
    if info.get('paid'):
        result['paid'] = True
    return result


def _seed(session, source, video_id, info):
    """点开即显示已确认的这一集。用户选择继续才核对其余集数。"""
    entry = next((e for p in session.pages for e in p['rows'] if e['id'] == video_id), None) if session else None
    entry = _episode(entry or dict(id=video_id, url=WORK + video_id, title=source['title']), info)
    total = info.get('total') or 0
    source['count'] = total
    note = _progress(total, 1, int(bool(entry.get('no'))))
    if total == 1:
        return [entry], dict(total=1, next=0, note=note)
    state = _cursor(session, 2, total, note + '。可快速查找或读取剩余全部')
    state.update(page=1, offset=0, numbered=int(bool(entry.get('no'))))
    state['source'] = source['key']
    # 只在当前会话里保留候选作品。跳过的同名重发会在抵达目标日期后再核实，避免查数百条才出现第一集。
    session.series[source['key']] = dict(source, date=info.get('date') or entry.get('date') or '',
                                         caption=info.get('caption') or entry['title'], later={}, days={})
    return [entry], state


def _priority(later, days):
    """已命中的日期优先。其余日期各取一条，未命中的同日作品保留到最后回查。"""
    matches, samples = [], {}
    for entry in later.values():
        date = entry['date']
        if days.get(date):
            matches.append(entry)
        elif date not in days:
            samples.setdefault(date, entry)
    return matches + [samples[d] for d in sorted(samples)]


def _episodes(session, source, cursor, seen, proxy):
    """一批最多发出五次新核对。取消时重放上一批，不跳页也不重复请求。"""
    sid, total = source['key'].partition(':')[2], cursor.get('total', source.get('count')) or 0
    titles = {_caption(source['title']), _caption(source['caption'])}
    day, later, days = source['date'], source['later'], source['days']
    n, offset = cursor.get('page', 1), cursor.get('offset', 0)
    with session.lock:
        # 把上次的行与网页页码配对，避免取消后因候选已缓存而读过上一批的边界。
        token = (source['key'], cursor, frozenset(seen))
        if (last := source.get('last_batch')) and last[0] == token:
            _, previous, state = last
            return [dict(e) for e in previous], dict(state)
        page = session.page(n, series=True)
        phase = cursor.get('phase', 'seek')
        if phase == 'review':
            items = _priority(later, days) if page['more'] or len(later) > 5 else []
            if not items:
                items = list(later.values())
        else:
            items = page['rows']
        rows, checked = [], 0
        # 只以界面已经接受的作品计算集号。停止、再读同一批时，查过但未展示的作品仍可返回。
        numbers = {_number((session.checked.get(url[len(WORK):]) or {}).get('episode'))
                   for url in seen if url.startswith(WORK)}
        numbers.discard(0)
        highest = max(numbers, default=0)

        def full():
            # 无集号的同剧作品可供选择，但不能顶替一种已知编号体系中尚缺的集号。
            return total and (len(numbers) == total and highest == total if numbers else len(seen) + len(rows) >= total)
        # 官网最后一次翻页有时用空列表表示结束。仍可核对先前留出的公开条目，访问受限时则立即停止。
        end = '' if page['block'] == 'empty' else page['block']
        for entry in items[offset:]:
            if checked >= 5 or session.stopped or end or full():
                break
            offset += 1
            if entry['url'] in seen or entry['image']:
                continue
            fresh = entry['id'] not in session.checked
            if fresh:
                if _caption(entry['title']) not in titles:
                    continue
                date = entry['date']
                # 分享的那天直接核对。较新的重发先留出，其他日期先试一条，避免同名作品挤占翻页时间。
                if (phase != 'review' and day and date and date != day
                        and (phase == 'seek' and date > day or days.get(date) is False)):
                    later[entry['id']] = entry
                    continue
                checked += 1
            info = session.check(entry['id'], proxy)
            if fresh and entry['date'] and not session.stopped:
                days.setdefault(entry['date'], False)
            if not info or info['id'] != sid:
                continue
            days[entry['date']] = True
            total = max(total, info.get('total') or 0)
            if no := _number(info.get('episode')):
                highest = max(highest, no)
                if no in numbers:
                    continue
                numbers.add(no)
            if highest > total:
                total = 0
            rows.append(_episode(entry, info))
        count = len(seen) + len(rows)
        block = session.stopped or end
        partial = offset < len(items)
        reviewed = cursor.get('reviewed', 0)
        if phase == 'review':
            # 每批根据新命中的日期重新排优先级。只在整批成功后移除，取消重读仍能拿到同一批。
            for entry in items[:offset]:
                later.pop(entry['id'], None)
            reviewed += offset
            partial = False
        elif phase == 'seek' and (rows or any(
                e['id'] == source['video_id'] or e['date'] and e['date'] < day and _caption(e['title']) in titles
                for e in items)):
            phase = 'rest'
        # 夹着很多天的重发时，每批抽样后继续翻页。只有命中同剧的日期才连续回查。
        priority = False
        if later and not partial:
            if phase == 'review' and page['more']:
                priority = any(days.get(e['date']) for e in later.values())
            elif phase != 'seek' or not page['more']:
                priority = any(days.get(e['date']) is not False for e in later.values())
        review = priority or bool(later and not page['more'])
        more = bool((page['more'] or partial or review) and not block and not full())
        note = _progress(total, count, len(numbers))
        if not more and count == len(numbers) and 0 < total - count <= 8 and highest <= total:
            missing = '、'.join(str(i) for i in range(1, total + 1) if i not in numbers)
            note += f'（第 {missing} 集）'
        if block:
            scanned = sum(len(p['rows']) for p in session.pages[:n])
            if scanned:
                note += f'。已查看作者的 {scanned} 个作品'
            note += '。' + _MESSAGES.get(block, _MESSAGES['failed'])
        elif more and cursor.get('phase') == 'review':
            note += f'。已回查 {reviewed} / {reviewed + len(later)} 个同名作品'
        elif more:
            scanned = sum(len(p['rows']) for p in session.pages[:n - 1]) + offset
            note += f'。已查看作者的 {scanned} 个作品，可继续读取'
        elif page.get('hint') and (not total or total > count):
            note += '。' + page['hint']
        elif total > count:
            note += '。公开主页中未能核对其余剧集' if page['rows'] or n > 1 else '。作者主页未返回公开作品'
        state = _cursor(session, cursor['next'] + 1 if more else 0, total, note, block)
        state['numbered'] = len(numbers)
        if more:
            state['last_hit'] = n if rows else cursor.get('last_hit', 0)
            if not partial:
                offset = 0
                if review:
                    # 只剩低优先级同名作品时，快速模式允许用户在穷尽回查之前暂停一次。
                    if not priority and not cursor.get('deep') and len(later) > 5:
                        state['quick_pause'] = True
                    state['deep'] = not priority or cursor.get('deep', False)
                    phase = 'review'
                else:
                    if state['last_hit'] and n - state['last_hit'] >= 30:
                        state.update(quick_pause=True, last_hit=n)
                    n += 1
                    if phase == 'review':
                        phase = 'rest'
            state.update(page=n, offset=offset, phase=phase, reviewed=reviewed, source=source['key'])
        source['last_batch'] = token, [dict(e) for e in rows], dict(state)
        return rows, state


def post_page(source, cursor, seen, proxy=None):
    n, key = cursor.get('next'), source.get('key', '')
    if not n:
        return [], cursor
    kind, _, aid = key.partition(':')
    session = _session(source.get('uid'), cursor.get('session'), kind == 'ksfav')
    if not session or cursor.get('source', key) != key:
        prefix = _progress(cursor.get('total'), len(seen), cursor.get('numbered')) + '。' if kind == 'ksseries' else ''
        state = dict(cursor, next=0, note=prefix + _MESSAGES['expired'])
        if not session and kind == 'ksseries' and cursor.get('source') == key and cursor.get('session'):
            state.update(expired=True, note=prefix + '快手主页已关闭，可重开选集继续查找或重新解析')
        return [], state
    if kind == 'ksseries' and cursor.get('source') == key and key in session.series:
        return _episodes(session, session.series[key], cursor, seen, proxy)
    if kind not in ('ks', 'ksfav') or aid != session.uid:
        return [], dict(cursor, next=0, note=_MESSAGES['expired'])
    return _page(session, n, seen, proxy)


def switch(col, key, settings):
    source = next((s for s in col['sources'] if s['key'] == key), None)
    kind, _, aid = key.partition(':')
    uid = _id((source or {}).get('uid')) or _id(aid)
    if not source or not uid or not _id(aid) or kind not in ('ks', 'ksfav', 'ksseries') or kind != 'ksseries' and uid != aid:
        raise RuntimeError('快手主页没有这个列表')
    proxy = settings.proxy.strip() or None
    if kind == 'ksseries':
        if source.get('local_catalog'):
            data = ks_catalog.find(dict(id=aid, uid=uid, total=source.get('count')), source.get('video_id'))
            if not data:
                raise RuntimeError('本机选集清单已变更，请重新解析主页')
            col.update(source=key, entries=ks_catalog.sheet(data)['entries'], posts=None, note=ks_catalog.NOTE)
            return col['entries']
        session = _session(uid, source.get('session') or (col.get('posts') or {}).get('session'))
        if not session:
            session = _Session(profile(uid, {}), _login(uid, settings))
        video_id = _id(source.get('video_id'))
        info = session.check(video_id, proxy) if video_id else None
        if not info or info['id'] != aid:
            raise RuntimeError(_MESSAGES.get(session.stopped, '快手未确认这部短剧的资料，请重新解析主页'))
        if data := ks_catalog.find(info, video_id):
            col.update(source=key, entries=ks_catalog.sheet(data)['entries'], posts=None, note=ks_catalog.NOTE)
            return col['entries']
        rows, cursor = _seed(session, source, video_id, info)
    else:
        session = _Session(profile(uid, {}), _login(uid, settings), fav=kind == 'ksfav')
        rows, cursor = _page(session, 1, set(), proxy)
    if not rows and not cursor['next']:
        raise RuntimeError(cursor['note'] or _MESSAGES['empty'])
    if not cursor['next'] and not source.get('count'):
        source['count'] = len(rows)
    col.update(source=key, entries=rows, posts=cursor if cursor['next'] else None, note=cursor['note'])
    return rows


def load_series(series, video_id, settings):
    uid, title = _id(series.get('uid')), _text(series.get('title'))
    if not uid or not title or not _id(video_id) or not _id(series.get('id')):
        raise RuntimeError('快手短剧资料不完整')
    if data := ks_catalog.find(series, video_id):
        return ks_catalog.sheet(data, video_id)
    session = None
    if series.get('total') != 1:
        session = _Session(profile(uid, {}), _login(uid, settings))
        session.checked[video_id] = series
    source = _source(series, video_id, session.key if session else '')
    rows, cursor = _seed(session, source, video_id, series)
    return dict(kind='短剧', title=title, episodes=source['count'], platform='快手', entries=rows,
                current=0, source=source['key'], sources=[source], posts=cursor if cursor['next'] else None,
                note=cursor['note'])


def reopen(col, settings):
    """重开已经读过的单集。只恢复尚在翻页的网页，保留旧结果，不自动重试受限页面。"""
    video_id = _id(col.get('video_id'))
    if not video_id or not col.get('entries'):
        return
    info = dict(col['ks_series'], total=col.get('episodes') or 0)
    if data := ks_catalog.find(info, video_id):
        col.update(ks_catalog.sheet(data, video_id), source='', sources=[])
        return
    if col.get('local_catalog'):
        col.update(entries=None, current=-1, no=info.get('episode'), local_catalog=False, note='')
        return
    cursor = col.get('posts') or {}
    if not (cursor.get('next') or cursor.get('expired')) or not cursor.get('session') or _session(info['uid'], cursor['session']):
        return
    if col.get('source') != 'ksseries:' + info['id'] or info['total'] == 1:
        return
    # 旧网页的页码不能交给新网页。重读公开主页时，见过的作品由界面传入，按链接与集号去重。
    fresh = load_series(info, video_id, settings)
    if fresh.get('local_catalog'):
        col.update(fresh, source='', sources=[])
        return
    state = fresh['posts']
    session = _session(info['uid'], state['session'])
    if not session:
        return
    for e in col['entries']:
        if (aid := _id(e.get('id'))) and e.get('url') == WORK + aid:
            session.checked[aid] = dict(info, episode=e.get('no') or 0)
    count = len(col['entries'])
    numbered = sum(bool(e.get('no')) for e in col['entries'])
    note = _progress(info['total'], count, numbered) + '。已保留上次结果，继续读取会从主页重新查找'
    state.update(numbered=numbered, note=note)
    col.update(sources=fresh['sources'], posts=state, note=note)
