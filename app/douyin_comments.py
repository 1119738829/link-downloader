"""抖音作品的评论。

在后台打开作品网页（电脑上是浏览器，手机上是系统的网页组件），网页自己一页一页加载评论，这里只看它加载到了什么、像人一样往下滚。
楼中楼也是：在网页里一层一层点「展开 N 条回复」「展开更多」，要真的点（鼠标、手指），用脚本点的抖音不理。没登录的点了也不给。
不拼请求、不算签名。
碰到要登录、人机验证、访问太频繁就停下，已经拿到的照样给。"""
import json
import math
import os
import random
import re
import tempfile
import threading
import time
import uuid
from urllib.parse import parse_qs, urlparse

from . import comments, douyin_posts, human_check
from .login_check import SITES

_LIST, _REPLY, _EMOJI = '/aweme/v1/web/comment/list/', '/aweme/v1/web/comment/list/reply/', '/aweme/v1/web/emoji/list'
_WATCH = _LIST, _REPLY, _EMOJI
_REST = 2, 4            # 点开一层以后停几秒再点下一层：回复查得比主评论严，点得太快很快就会被要求验证
_WHY = {
    'login': '抖音要登录才给看{}，在{}里登录抖音再抓一次',
    'verify': '抖音要求人机验证，已经停下。点「去验证」自己做一下再抓，或者过一个小时左右再试',
    'limit': '抖音说访问太频繁，已经停下。过一会儿再试',
    'blank': '抖音返回了空白，可能是访问太多被限制了，已经停下。过一会儿再试',
    'timeout': '抖音的网页没有继续给评论，过一会儿再试',
    'replies': '抖音的网页没有继续给楼中楼的回复，过一会儿再试',
    'covered': '抖音的网页上一直有别的窗口挡着，楼中楼的回复点不开，过一会儿再试',
    'stale': '抖音没有继续给评论，多半是登录过期了：在{1}里重新登录一次再抓',
    'failed': '抖音这次没有给出评论，过一会儿再试',
}
_busy = threading.Lock()        # 一次只抓一个作品：几个网页一起翻，很快就会被要求验证


class Blocked(Exception):
    """网页不给评论了：args[0] 是 _WHY 里的一个"""


class NoPage(RuntimeError):
    """打不开网页，再试也一样：电脑上没有浏览器，或者手机的网页组件太旧"""


class _PhoneTab:
    """手机上的作品网页（PageFetcher.kt），用起来和电脑上的 webpage.PostsTab 一样。
    网页请求到了什么，手机的网页组件不往外说，由 OBSERVE 在网页里记着，这里一份一份取"""
    def __init__(self, url, cookies, watch):
        self.phone, self.id, self.got = douyin_posts.phone, uuid.uuid4().hex, ''
        if not self.phone.openPosts(self.id, url, OBSERVE.replace('__WATCH__', json.dumps(watch)), douyin_posts.login_lines(cookies)):
            raise (NoPage if self.phone.tooOld() else RuntimeError)('抓抖音的评论要用手机系统的网页组件（Android System WebView），请更新它再试')

    def next(self, timeout):
        # 上一次取到的是哪一份也告诉网页，它才扔掉：网页一时没有回话，那一份下次还在
        raw = self.readPosts('', TAKE % json.dumps(self.got))
        if not raw:
            time.sleep(timeout)
            return None
        self.got, url, status, body = json.loads(raw)
        return url, status, body

    def readPosts(self, _key, script):
        return self.phone.readPosts(self.id, script)

    def press(self, x, y, width, height):
        """手指点一下。网页组件里的一格和屏幕上的一格不一样大，告诉它在整个窗口的什么位置"""
        self.phone.pressPosts(self.id, x / width, y / height)

    def closePosts(self, _key):
        self.phone.closePosts(self.id)


def open_tab(url, cookies, watch=_WATCH):
    """在后台打开抖音的一个网页。watch：想看它请求到的哪几种内容（网址里的路径）"""
    if douyin_posts.phone is not None:
        return _PhoneTab(url, cookies, watch)
    from . import browser, webpage
    if not browser.find_browser()[0]:
        raise NoPage(browser.NOT_FOUND)
    return webpage.PostsTab(url, cookies, watch=watch)


def _judge(status, body):
    """网页拿到的一份评论 → 内容。抖音没给的时候抛出原因"""
    if status in (401, 403, 429):
        raise Blocked({401: 'login', 403: 'verify', 429: 'limit'}[status])
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise Blocked('blank')
    code, msg = data.get('status_code'), str(data.get('status_msg') or '')
    if code:
        raise Blocked('login' if code == 8 or '登录' in msg else 'verify' if code == 2154 or '验证' in msg else
                      'limit' if '频繁' in msg else 'failed')
    if 'comments' not in data and 'has_more' not in data:       # 只有一个 status_code：也是不给
        raise Blocked('blank')
    return data


def _emoji(body):
    """抖音自己的表情：[微笑] → 图片地址。看不懂的就不要，文字里照样写着 [微笑]"""
    try:
        rows = json.loads(body or '').get('emoji_list') or []
    except (ValueError, AttributeError):
        return {}
    out = {}
    for r in rows:
        try:
            out[r['display_name']] = r['emoji_url']['url_list'][0]
        except (KeyError, IndexError, TypeError):
            pass
    return out


def pages(tab, aid, sleep, emoji, act=lambda: None):
    """网页加载到一页评论就给一页：(从第几条开始, 内容)。不给了抛 Blocked。sleep 会被「停止」打断。act：往下滚之前叫一声，网页这就要去问了。
    内容没留住的（网页那边来不及取）给一个空页：少那几条，但从哪里开始还是知道的"""
    due, tries = time.monotonic() + 6, 0        # 到这个时候还没有新的一页，就往下滚一次
    while True:
        sleep(0)
        got = tab.next(0.5)
        now = time.monotonic()
        if got:
            url, status, body = got
            url = urlparse(url)
            args = parse_qs(url.query)
            if url.path.endswith(_EMOJI):
                emoji.update(_emoji(body))
            elif url.path.endswith(_LIST) and args.get('aweme_id', [aid]) == [aid]:
                yield args.get('cursor', ['0'])[0], {'has_more': 1} if body is None else _judge(status, body)
                due, tries = now + random.uniform(1.5, 2.5), 0      # 像人在看：停一下再往下滚
        elif tab.readPosts('', CAPTCHA):
            raise Blocked('verify')
        elif now >= due:
            if tries == 4:
                raise Blocked('timeout')
            # 直接跳的，每次都先退一点：新的一页加载好以后常常还停在最底下，再跳一次等于没动
            glide = douyin_posts.glide()
            act()
            tab.readPosts('', SCROLL % (glide, 400 if tries or glide == 'instant' else 0))
            tries += 1
            due = now + 6


def _unfold(tab, cid, sleep, again=0, act=lambda: None):
    """在网页里点一下这条主评论下面的「展开 N 条回复」「展开更多」。again：没看到要点的，隔一会儿再看几次（网页说还有，可能还没画出来）。
    点了返回空的。没有要点的（都展开了、网页里没有这条）返回 None。没点成的返回原因：covered 一直被别的窗口挡着，replies 网页不回话"""
    rested, left, layers = False, 6, 0
    while left:
        left -= 1
        if left < 2 and tab.readPosts('', CAPTCHA):
            raise Blocked('verify')
        at, nap = tab.readPosts('', UNFOLD % (json.dumps(cid), int(left < 2))), .4      # 看不见的，这一下先滚过去；等了几次还被别的盖着，把那一层藏起来
        if at == 'null':
            if not again:
                return None
            again, left = again - 1, left + 1
        elif at:                                                # 空的：手机的网页一时没有回话，再问
            *spot, ready, block, hid = json.loads(at)
            if block == 'login' or block and rested:
                raise Blocked(block)
            if rested and ready:
                act()
                tab.press(*spot)
                return ''
            if hid and layers < 5:                              # 底下可能还盖着一层：多看一次
                layers, left = layers + 1, left + 1
            if not rested:
                rested, nap = True, random.uniform(*_REST)
        sleep(nap)
    return 'covered' if rested else 'replies'


def _answer(tab, cid, sleep, emoji):
    """点了以后网页要到的那一批回复。十秒没有动静返回 None"""
    left = 10
    while left > 0:
        start = time.monotonic()
        sleep(0)
        got = tab.next(0.5)
        if got:
            url, status, body = got
            url = urlparse(url)
            if url.path.endswith(_EMOJI):
                emoji.update(_emoji(body))
            elif url.path.endswith(_REPLY) and parse_qs(url.query).get('comment_id') == [cid]:
                return {'has_more': 1} if body is None else _judge(status, body)        # 没留住的：只少这几条
        elif tab.readPosts('', CAPTCHA):
            raise Blocked('verify')
        left -= min(time.monotonic() - start, 4)        # 手机切到后台，网页和这里会一起停住：停住的那段不算
    return None


def threads(tab, tops, want_of, sleep, emoji, act=lambda: None):
    """把每条主评论下面的回复一层一层点开，网页要到一批就给一批：(主评论的编号, 回复, '')。act：点之前叫一声，见 pages。
    这一层没点开的，最后那个是原因：covered 被别的窗口挡着，replies 没有动静。不给了抛 Blocked"""
    silent, pressed = [], 0
    for c in tops:
        cid, want, seen, empty, more = str(c['cid']), want_of(c), set(), 0, 0
        while len(seen) < want and empty < 3:
            miss = _unfold(tab, cid, sleep, more, act)
            if miss is None:
                break
            pressed += not miss
            data = None if miss else _answer(tab, cid, sleep, emoji)
            if data is None:
                silent.append(miss or 'replies')
                yield cid, [], silent[-1]
                if len(silent) == 3:            # 一层点不开也许是那一条的事，连着几层都没有动静就是不给了
                    raise Blocked('replies' if 'replies' in silent else 'covered')
                break
            silent, page = [], [r for r in data.get('comments') or [] if r.get('cid')]
            new = {str(r['cid']) for r in page} - seen
            seen |= new
            empty = 0 if new else empty + 1     # 夹着空的一批、没留住的一批：网页说还有就接着点。总是给那几条的也算空的
            yield cid, page, ''
            if not data.get('has_more'):
                break
            more = 3
    if not pressed and len(tops) > 2:           # 一个「展开」都没有找到：网页改了。就一两条的，多半是那几条回复被删了
        raise Blocked('replies')


def _clicks(n):
    """看 n 条回复大约要点几下：头一下给三条，往后一下十条"""
    return 1 + max(0, math.ceil((n - 3) / 10)) if n > 0 else 0


def _left(sec):
    """大约还要多久，写在进度里。很快就好的不说"""
    return f'大约还要 {comments.about(sec)}，随时可以「停止并保存」' if sec >= 90 else ''


class _Book:
    """一页一页攒起来的评论，重复的只算一次。
    图文的网页会先要后面的一页，点开「评论」以后才从头要：从头那一页来之前的先放一边（early），不然先后就乱了"""
    def __init__(self):
        self.rows, self.early, self.begun, self.end, self.idle = {}, {}, False, False, 0

    def add(self, start, data):
        self.begun = self.begun or start == '0'
        rows = self.rows if self.begun else self.early
        before = len(rows)
        for c in data.get('comments') or []:
            if c.get('cid'):
                rows.setdefault(c['cid'], c)
        # 抖音一页常常只给一两条，连着几页一条都没有也正常。一直说还有，却走了很远都没有新的，才算给不出来了
        self.idle = self.idle + 1 if len(rows) == before else 0
        self.end = self.begun and not data.get('has_more') or self.idle == 20

    def top(self, want):
        """前 want 条，0 = 全部。没翻到底的话，先放一边的那些也算上"""
        return list((self.rows | self.early).values())[:want or None]


def _picture(img):
    """评论里的一张图。只用原图：抖音给的小图只有 248 宽，截图上的字看不清"""
    big = img.get('origin_url') or img.get('medium_url') or {}
    urls = [u for u in big.get('url_list') or [] if isinstance(u, str) and u.startswith('http')]
    # 图片服务器偶尔不出数据，过一会儿又好了：几个地址都不行，头一个再试一次
    return urls and {'url': urls[0], 'urls': [*urls, urls[0]], 'w': big.get('width') or 0, 'h': big.get('height') or 0, 'kb': 0}


def _to_jpg(data, width=0):
    """转成 JPG；width：太宽的缩到这么宽。用户传的是 HEIC 时，抖音给的每个大小都是 HEIC，浏览器不认"""
    with tempfile.TemporaryDirectory(prefix='vd_pic_') as d:
        src, out = os.path.join(d, 'a'), os.path.join(d, 'a.jpg')
        with open(src, 'wb') as f:
            f.write(data)
        if douyin_posts.phone is None:
            _ffmpeg_jpg(src, out, width)
        elif not douyin_posts.phone.toJpeg(src, out, width):
            raise OSError('手机解不开这张图')
        with open(out, 'rb') as f:
            return f.read()


def _ffmpeg_jpg(src, out, width):
    from .config import ffmpeg_executable
    from .ffmpeg_runner import run_ffmpeg
    run_ffmpeg([ffmpeg_executable(), '-v', 'error', '-i', src,
                *(['-vf', f"scale='min({width},iw)':-2"] if width else []), '-frames:v', '1', '-q:v', '5' if width else '2', out])


def _comment(c, emoji):
    user = c.get('user') or {}
    text = c.get('text') or ''
    pics = [p for p in (_picture(i) for i in c.get('image_list') or [] if isinstance(i, dict)) if p]
    sticker = (c.get('sticker') or {}).get('static_url')            # 表情包：当成图片。有的本来就会动，照样存
    if sticker:
        pics += [p for p in [_picture({'origin_url': sticker})] if p]
    return comments.Fetcher.blank(
        id=str(c['cid']), uid=user.get('sec_uid') or '', name=user.get('nickname') or '',
        avatar=((user.get('avatar_thumb') or {}).get('url_list') or [''])[0], up=c.get('label_type') == 1,
        pinned=(c.get('stick_position') or 0) > 0, verified=bool(user.get('custom_verify') or user.get('enterprise_verify_reason')),
        text=text if text or pics else '（没有文字，可能是语音或视频评论）',
        emotes={k: emoji[k] for k in re.findall(r'\[[^\[\]\n]{1,24}\]', text) if k in emoji}, pics=pics,
        like=c.get('digg_count') or 0, time=c.get('create_time') or 0, ip=c.get('ip_label') or '',
        up_like=bool(c.get('is_author_digged')), rcount=c.get('reply_comment_total') or 0)


def _replies(top, raw, emoji, most):
    """一条主评论下面的回复：从早到晚排，写明回复的是谁。来回的几条串成一段对话（网页里能「查看对话」）"""
    rows = {}
    for r in sorted(raw[:most], key=lambda r: (r.get('create_time') or 0, len(str(r['cid'])), str(r['cid']))):
        c, to = _comment(r, emoji), str(r.get('reply_to_reply_id') or 0)
        c.update(root=top['id'], parent=top['id'])
        if to != '0':                           # 回复的是这一层里的另一条
            c.update(parent=to, reply_to=r.get('reply_to_username') or '')
        c['dialog'] = rows[to]['dialog'] if to in rows else c['id']
        rows[c['id']] = c
    return list(rows.values())


def _verify_at(msg, url):
    """报错说的是要人机验证的话，是哪个网页要的"""
    key = human_check.asked(msg, url)
    return human_check.page(key, url) if key else ''


def _work(url, settings):
    """链接 → (作品的情况, 抖音的登录信息, 它是什么时候拿的)。和解析时走的是同一条路：不用登录的分享页"""
    from . import core
    from .config import Settings
    from .extractors import DouyinShareIE, _look_around
    _look_around()                          # 换了网络以后先点的是抓评论，没有解析别的
    core.site_cookies_fresh(url)
    with core.new_ydl(core.base_options(settings or Settings(), core._Logger())) as ydl:
        ie = ydl.get_info_extractor(DouyinShareIE.ie_key())
        try:
            aid, page, _ = ie._land(url)
            if not aid:
                raise comments.CommentError('这个抖音链接不是作品，抓不了评论', fatal=True)
            item = ie._fetch_item(aid, page)
        except comments.CommentError:
            raise
        except Exception as e:  # noqa: BLE001
            msg = core.friendly_error(e)[0]
            raise comments.CommentError(msg, verify=_verify_at(msg, url)) from None
        images = item.get('images')
        author = item.get('author') or {}
        cover = (ie._image(images[0]) or {}).get('url') if images else ie._cover(item.get('video') or {})
        meta = {'platform': '抖音', 'video_id': aid, 'aid': None, 'bvid': '', 'title': ie._title(item, aid),
                'owner': author.get('nickname') or '', 'owner_mid': author.get('sec_uid') or '', 'cover': cover or '',
                'pubdate': item.get('create_time') or 0, 'reply_total': (item.get('statistics') or {}).get('comment_count'),
                'url': f'https://www.douyin.com/{"note" if images else "video"}/{aid}'}
        return meta, ydl.cookiejar.get_cookies_for_url(meta['url']), ydl.cookiejar.filled       # 排队的时候用户才做完验证的，已经换上新的了（human_check.sent）


def fetch(f, url):
    """f：comments.Fetcher（选项、进度、停止都用它的）。返回 comments.Result"""
    if douyin_posts.phone is None:
        from . import webpage
        if not webpage.available():
            raise comments.CommentError('抓抖音的评论要用电脑上的浏览器（Edge 或 Chrome），这台电脑上没有找到')
    if not _busy.acquire(blocking=False):
        raise comments.CommentError('正在抓另一个抖音作品的评论，等它抓完再来')
    try:
        return _fetch(f, url)
    finally:
        _busy.release()


def _fetch(f, url):
    from .extractors import _douyin_pace
    f._report(stage='start')
    meta, cookies, took = f._ask(lambda u: _work(u, f.settings), url)       # 网络卡住时点了停止：不等它
    if meta['reply_total'] == 0:                # 没有评论的作品，网页不会去要评论，等也等不来
        raise comments.CommentError('这个作品还没有评论', fatal=True)
    meta['reply_total'] = meta['reply_total'] or 0
    f.s.headers['Referer'], f.to_jpg = 'https://www.douyin.com/', _to_jpg        # 下载图片、头像时用
    want, emoji, rows = f.opts.max_main, {}, []
    most = {'all': None, 'limit': max(1, f.opts.sub_limit), 'none': 0}[f.opts.sub_mode]
    login = any(c.name in SITES['douyin.com'][2] and c.value for c in cookies)
    result = comments.Result(meta=meta, comments=rows, options=f.opts, fetched_at=time.time())
    f._report(stage='main', main_target=want, main_total=meta['reply_total'])
    tab, book, subs, shut, why = None, _Book(), {}, {}, ''          # shut：哪几条的回复没点开，为什么

    def count(c):
        n = c.get('reply_comment_total') or 0
        return n if most is None else min(n, most)

    def lacking(tops):
        """网页说还有、却不给了：没登录的、登录过期的，抖音只给看一两页。都拿到了的不算"""
        have = len(tops) + sum(c.get('reply_comment_total') or 0 for c in tops)
        return (not tops or have < meta['reply_total']) and (not login or len(tops) < 30)

    def act():
        nonlocal asked
        asked = time.monotonic()                # 最近一次有回话、让网页接着去问是什么时候：说要验证的，是这以后问出去的
    asked = 0.0
    try:
        _douyin_pace.wait(page=True)
        f._sleep(0)                             # 排队的时候点了停止：不用再打开网页
        act()
        tab = open_tab(meta['url'], cookies)
        try:
            for start, data in pages(tab, meta['video_id'], f._sleep, emoji, act):
                act()
                meta['reply_total'] = data.get('total') or meta['reply_total']
                book.add(start, data)
                n = len(book.rows)
                f._report(main=min(n, want or n), main_total=meta['reply_total'])
                if book.end or want and n >= want:
                    break
        except Blocked as e:
            why = e.args[0]
            if why != 'timeout' or not login:       # 一直说还有、却不给了：是有折叠的，还是登录过期，点开回复才知道
                raise
        # 主评论到头了，再从上往下一层一层看回复
        tops = [c for c in book.top(want) if count(c)] if login else []
        if tops:
            goal, after, clicks = {str(c['cid']): count(c) for c in tops}, {}, 0         # after：看完这一条，后面的还要点几下
            for cid in reversed(goal):
                after[cid] = clicks
                clicks += _clicks(goal[cid])
            each, at = 4.5, time.monotonic()                        # 点一下先算四五秒，再照真的快慢改
            f._report(stage='sub', sub_target=sum(goal.values()), left=_left(clicks * each))
            for cid, page, miss in threads(tab, tops, count, f._sleep, emoji, act):
                subs.setdefault(cid, {}).update((str(r['cid']), r) for r in page)
                if miss:
                    shut[cid] = miss
                now = asked = time.monotonic()
                each, at = each + (min(now - at, 15) - each) / 20, now
                clicks = after[cid] + (0 if miss else _clicks(goal[cid] - len(subs[cid])))
                f._report(sub=sum(min(len(v), goal[k]) for k, v in subs.items()), left=_left(clicks * each))
    except comments.Canceled:
        result.stopped = '已停止'
    except Blocked as e:
        why = e.args[0]
        if why == 'verify' and human_check.refused(meta['url'], asked, took):        # 说太频繁、空白的不算：排着解析的会跟着停住，「去验证」打开又没有东西可点
            _douyin_pace.blocked = time.monotonic() + _douyin_pace.REST
    except Exception as e:  # noqa: BLE001 - 浏览器打不开、中途关了；解析那边刚碰到验证
        if not book.rows and not book.early:
            raise comments.CommentError(str(e) or '后台的网页没有打开', verify=_verify_at(str(e), meta['url'])) from None
        result.stopped = '后台的网页中途关了'
    finally:
        if tab:
            tab.closePosts('')
    tops = book.top(want)
    rows += [_comment(c, emoji) for c in tops]
    for c in rows:
        c['replies'] = _replies(c, list(subs.get(c['id'], {}).values()), emoji, most)
        c['up_reply'] = any(r['up'] for r in c['replies'])
    total, replies, due, got = meta['reply_total'], sum(c['rcount'] for c in rows), sum(map(count, tops)), result.n_sub
    if why == 'timeout' and rows and len(rows) + replies >= total:      # 都拿到了，只是网页还说有
        why = ''
    elif why == 'login' or why in ('timeout', 'replies') and lacking(tops) and not got and 'covered' not in shut.values():
        why = 'stale' if login else 'login'
    result.need_login, result.verify = why in ('login', 'stale'), meta['url'] if why == 'verify' else ''
    if why:
        where = ' 设置 → 网络与登录 ' if douyin_posts.phone is None else '输入框左边「+」→「网站登录信息」'
        result.stopped = _WHY[why].format('后面的' if rows else '评论', where)
    if not rows:
        if result.stopped:
            raise comments.CommentError('已停止，还没抓到评论' if result.stopped == '已停止' else result.stopped,
                                        need_login=result.need_login, verify=result.verify)
        raise comments.CommentError(f'抖音显示有 {total:,} 条评论，但网页没有给出来' if total else '这个作品没有能看的评论')
    if most == 0 and replies:
        result.notes.append(f'这些评论下面还有 {replies:,} 条回复，这次没有抓：「楼中楼」选的是不要')
    if got < due and not result.stopped:
        result.need_login = not login
        gone = any(count(c) > len(subs.get(str(c['cid']), ())) for c in tops if str(c['cid']) not in shut)
        lost = [f'有 {len(shut)} 条评论下面的没有点开，过一会儿再抓一次'] * bool(shut) + \
            [('别的' if shut else '少的那些') + '多半是被删掉、折叠的'] * gone
        result.notes.append(f'这些评论下面标着 {replies:,} 条回复，抖音' + (f'的网页给了 {got:,} 条：' + '；'.join(lost) if login else '要登录才给看'))
    if not result.stopped and (not want or len(rows) < want) and len(rows) + replies < total:
        result.notes.append(f'抖音显示有 {total:,} 条评论，网页给到这里就没有了：少的那些多半是被抖音折叠、隐藏的。每次给的不一样多，过一会儿再抓可能会多一些')
    return result


# 是不是弹出了人机验证。装着它的那个框平时可能就在网页里，空的、藏着的不算；标题要整个说的就是它，作品的标题里也可能有这几个字
CAPTCHA = r"""(() => {
  const shown = n => {
    const r = n.getBoundingClientRect();
    return r.width > 50 && r.height > 50 && r.right > 0 && r.bottom > 0 && getComputedStyle(n).visibility !== 'hidden';
  };
  return /^.{0,8}安全验证.{0,4}$|验证码中间页/.test(document.title) ||
    [...document.querySelectorAll('#captcha_container *,iframe[src*="captcha"],iframe[src*="verifycenter"]')].some(shown) ? 'yes' : '';
})()"""

# 往下看：评论区滚到最底下，网页就会加载下一页。图文的评论收在旁边「评论(12)」那一栏里，看不见的话先点开。
# %s：怎么滚；%d：先退回去一点再往下滚（已经在最底下的话，不动一动网页不会再加载）
SCROLL = r"""(back => {
  const shown = css => [...document.querySelectorAll(css)].filter(n => n.getClientRects().length);
  let at = shown('[data-e2e="comment-item"]').pop() || shown('[data-e2e="comment-list"]').pop();
  if (!at) {
    const tab = shown('div,span,li,a,button').filter(n => n.children.length < 4 && n.textContent.length < 14 && /^\s*评论\s*[(（]/.test(n.textContent)).pop();
    if (tab) return tab.click();
  }
  while (at && !(at.scrollHeight > at.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(at).overflowY))) at = at.parentElement;
  at = at || document.scrollingElement;
  at.scrollTop -= back;
  setTimeout(() => at.scrollTo({top: at.scrollHeight, behavior: '%s'}), 60);
})(%d)"""

# 楼中楼：这条主评论下面的「展开 N 条回复」「展开更多」在看得见的那一块的什么位置，
# [左, 上, 宽, 高, 能不能点了, 盖着它的是什么（login 登录窗口，verify 要验证，别的是空的）, 这一下藏掉了一层没有]。看不见的先滚过去。没有要点的是 null。
# %s：主评论的编号。网页给每条评论的「…」都标着它的编号，楼里的回复也是一条评论，自己有自己的编号。
# %d：盖着它的别的弹窗要不要藏起来（只藏，不替用户点）。要登录、要验证的不能藏：那是网站在问人，得停下来
# 手机的网页组件里，网页比窗口宽时 innerWidth、innerHeight 比看得见的大，看得见的也不一定从左上角开始：照它们算，会点到别处去（X-190）
UNFOLD = r"""((id, hide) => {
  const mark = document.getElementById('tooltip_' + id), item = mark && mark.closest('[data-e2e="comment-item"]');
  const b = item && [...item.querySelectorAll('button')].find(n => /^\s*展开\s*(更多|\d.*回复)/.test(n.textContent) && n.getClientRects().length);
  if (!b) return 'null';
  const v = window.visualViewport || {offsetLeft: 0, offsetTop: 0, width: innerWidth, height: innerHeight};
  const middle = n => { const r = n.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; };
  const seen = ([x, y]) => x > v.offsetLeft && y > v.offsetTop && x < v.offsetLeft + v.width && y < v.offsetTop + v.height;
  const spots = [b, ...b.querySelectorAll('*')].map(middle).filter(seen);       // 按钮和评论一样宽，正中间看不见时点它的字
  const spot = spots.find(([x, y]) => b.contains(document.elementFromPoint(x, y)));
  let block = '', hid = false;
  if (!spot) {
    let over = null;
    for (let n = spots.length ? document.elementFromPoint(...spots[0]) : null; n && !n.contains(b); n = n.parentElement) over = n;
    if (over) {
      const text = (over.innerText || '').slice(0, 300), shown = [over, ...over.querySelectorAll('*')].filter(n => n.getClientRects().length > 0);
      const asks = n => /captcha|verify/i.test(n.tagName === 'IFRAME' ? n.id + n.src : n.id) ||
        /captcha|(second|ui)[-_]verify/i.test(n.getAttribute('class'));         // 类名只带 verify 的多半是「已认证」的小图标
      if (!/保存登录/.test(text) && shown.some(n => /login/i.test(n.id))) block = 'login';
      else if (/(安全|身份|人机|图形|滑块)验证|请完成.{0,8}验证|拖动.{0,8}(滑块|拼图)/.test(text) || shown.some(asks)) block = 'verify';
      else if (hide) { over.style.setProperty('display', 'none', 'important'); hid = true; }
    }
    b.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
  }
  const [x, y] = spot || middle(b);
  return JSON.stringify([x - v.offsetLeft, y - v.offsetTop, v.width, v.height, !!spot, block, hid]);
})(%s, %d)"""

# 手机上用，网页打开前先放进去：想看的那几种（__WATCH__），网页自己请求到了就抄一份放在 __ldSeen 里，等外面来取。不改请求，也不自己发请求
OBSERVE = r"""(() => {
  if (top !== self || window.__ldSeen) return;
  const seen = window.__ldSeen = [];
  let n = 0;
  const wanted = url => {
    try { const u = new URL(url, location.href); return /(^|\.)douyin\.com$/.test(u.hostname) && __WATCH__.includes(u.pathname); } catch (_) { return false; }
  };
  const keep = (url, status, body) => seen.push([performance.timeOrigin + '-' + n++, url, status, body]);
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function(...args) {
    this.addEventListener('load', () => {
      if (!wanted(this.responseURL)) return;
      const kind = this.responseType;
      keep(this.responseURL, this.status, !kind || kind === 'text' ? this.responseText : kind === 'json' ? JSON.stringify(this.response) : null);
    }, {once: true});
    return send.apply(this, args);
  };
  const ask = window.fetch;
  window.fetch = function(...args) {
    const answer = ask.apply(this, args);
    answer.then(r => { if (wanted(r.url)) r.clone().text().then(t => keep(r.url, r.status, t), () => keep(r.url, r.status, null)); }, () => {});
    return answer;
  };
})()"""

# 手机上用：取最早的一份。%s：上一次取到的是哪一份，外面收好了，可以扔了
TAKE = """(got => {
  const seen = window.__ldSeen || [];
  if (seen.length && seen[0][0] === got) seen.shift();
  return seen.length ? JSON.stringify(seen[0]) : '';
})(%s)"""
