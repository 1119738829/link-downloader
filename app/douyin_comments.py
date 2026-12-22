"""抖音作品的评论（只有电脑版有：手机上的抖音网页只会叫人打开抖音）。

后台浏览器打开作品网页，网页自己一页一页加载评论，这里只看它加载到了什么、像人一样往下滚。不拼请求、不算签名。
碰到要登录、人机验证、访问太频繁就停下，已经拿到的照样给。
楼中楼抖音不给：在这样的网页里点「展开回复」返回空白，所以只知道每条有几条回复。"""
import json
import os
import random
import re
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlparse

from . import comments, webpage

_LIST, _EMOJI = '/aweme/v1/web/comment/list/', '/aweme/v1/web/emoji/list'
_WHY = {
    'login': '抖音要登录才给看评论，请在 设置 → 网络与登录 里登录抖音再试',
    'verify': '抖音要求人机验证，已经停下。过一个小时左右再试',
    'limit': '抖音说访问太频繁，已经停下。过一会儿再试',
    'blank': '抖音返回了空白，可能是访问太多被限制了，已经停下。过一会儿再试',
    'timeout': '抖音的网页没有继续给评论',
    'failed': '抖音这次没有给出评论，过一会儿再试',
}
_busy = threading.Lock()        # 一次只抓一个作品：几个网页一起翻，很快就会被要求验证


class Blocked(Exception):
    """网页不给评论了：args[0] 是 _WHY 里的一个"""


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


def pages(tab, aid, sleep, emoji):
    """网页加载到一页评论就给一页：(从第几条开始, 内容)。不给了抛 Blocked。sleep 会被「停止」打断。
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
            elif args.get('aweme_id', [aid]) == [aid]:
                yield args.get('cursor', ['0'])[0], {'has_more': 1} if body is None else _judge(status, body)
                due, tries = now + random.uniform(1.5, 2.5), 0      # 像人在看：停一下再往下滚
        elif tab.readPosts('', CAPTCHA):
            raise Blocked('verify')
        elif now >= due:
            if tries == 4:
                raise Blocked('timeout')
            tab.readPosts('', SCROLL % (400 if tries else 0))
            tries += 1
            due = now + 6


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


def _picture(img):
    """评论里的一张图。只用原图：抖音给的小图只有 248 宽，截图上的字看不清"""
    big = img.get('origin_url') or img.get('medium_url') or {}
    urls = [u for u in big.get('url_list') or [] if isinstance(u, str) and u.startswith('http')]
    # 图片服务器偶尔不出数据，过一会儿又好了：几个地址都不行，头一个再试一次
    return urls and {'url': urls[0], 'urls': [*urls, urls[0]], 'w': big.get('width') or 0, 'h': big.get('height') or 0, 'kb': 0}


def _to_jpg(data, width=0):
    """转成 JPG；width：太宽的缩到这么宽。用户传的是 HEIC 时，抖音给的每个大小都是 HEIC，浏览器不认"""
    from .config import exe_name, ffmpeg_dir
    from .ffmpeg_runner import run_ffmpeg
    with tempfile.TemporaryDirectory(prefix='vd_pic_') as d:
        src, out = os.path.join(d, 'a'), os.path.join(d, 'a.jpg')
        with open(src, 'wb') as f:
            f.write(data)
        run_ffmpeg([os.path.join(ffmpeg_dir() or '', exe_name('ffmpeg')), '-v', 'error', '-i', src,
                    *(['-vf', f"scale='min({width},iw)':-2"] if width else []), '-frames:v', '1', '-q:v', '5' if width else '2', out])
        with open(out, 'rb') as f:
            return f.read()


def _comment(c, emoji):
    user = c.get('user') or {}
    text = c.get('text') or ''
    pics = [p for p in (_picture(i) for i in c.get('image_list') or [] if isinstance(i, dict)) if p]
    sticker = (c.get('sticker') or {}).get('static_url')            # 表情包：当成图片，不动的那一张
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


def _work(url, settings):
    """链接 → (作品的情况, 抖音的登录信息)。和解析时走的是同一条路：不用登录的分享页"""
    from . import core
    from .config import Settings
    from .extractors import DouyinShareIE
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
            raise comments.CommentError(core.friendly_error(e)[0]) from None
        images = item.get('images')
        author = item.get('author') or {}
        cover = (ie._image(images[0]) or {}).get('url') if images else ie._cover(item.get('video') or {})
        meta = {'platform': '抖音', 'video_id': aid, 'aid': None, 'bvid': '', 'title': ie._title(item, aid),
                'owner': author.get('nickname') or '', 'owner_mid': author.get('sec_uid') or '', 'cover': cover or '',
                'pubdate': item.get('create_time') or 0, 'reply_total': (item.get('statistics') or {}).get('comment_count'),
                'url': f'https://www.douyin.com/{"note" if images else "video"}/{aid}'}
        return meta, ydl.cookiejar.get_cookies_for_url(meta['url'])


def fetch(f, url):
    """f：comments.Fetcher（选项、进度、停止都用它的）。返回 comments.Result"""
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
    from .login_check import SITES
    f._report(stage='start')
    meta, cookies = _work(url, f.settings)
    if meta['reply_total'] == 0:                # 没有评论的作品，网页不会去要评论，等也等不来
        raise comments.CommentError('这个作品还没有评论', fatal=True)
    meta['reply_total'] = meta['reply_total'] or 0
    f.s.headers['Referer'], f.to_jpg = 'https://www.douyin.com/', _to_jpg        # 下载图片、头像时用
    want, emoji, rows = f.opts.max_main, {}, []
    result = comments.Result(meta=meta, comments=rows, options=f.opts, fetched_at=time.time())
    f._report(stage='main', main_target=want, main_total=meta['reply_total'])
    tab, book, why = None, _Book(), ''
    try:
        _douyin_pace.wait()
        f._sleep(0)                             # 排队的时候点了停止：不用再打开网页
        tab = webpage.PostsTab(meta['url'], cookies, watch=(_LIST, _EMOJI))
        for start, data in pages(tab, meta['video_id'], f._sleep, emoji):
            meta['reply_total'] = data.get('total') or meta['reply_total']
            book.add(start, data)
            n = len(book.rows)
            f._report(main=min(n, want or n), main_total=meta['reply_total'])
            if book.end or want and n >= want:
                break
    except comments.Canceled:
        result.stopped = '已停止'
    except Blocked as e:
        why = e.args[0]
        if why in ('verify', 'limit', 'blank'):
            _douyin_pace.blocked = time.monotonic() + _douyin_pace.REST
    except Exception as e:  # noqa: BLE001 - 浏览器打不开、中途关了；解析那边刚碰到验证
        if not book.rows and not book.early:
            raise comments.CommentError(str(e) or '后台浏览器没有打开') from None
        result.stopped = '后台浏览器中途关了'
    finally:
        if tab:
            tab.closePosts('')
    raw = list((book.rows | book.early).values())           # 没翻到底的话，先放一边的那些也算上
    rows += [_comment(c, emoji) for c in raw[:want or None]]
    login = any(c.name in SITES['douyin.com'][2] and c.value for c in cookies)
    if why == 'timeout' and not login:
        why = 'login'
    if why:
        result.stopped = '抖音要登录才给看后面的，登录后再抓一次' if why == 'login' and rows else _WHY[why]
    total = meta['reply_total']
    if not rows:
        if result.stopped:
            raise comments.CommentError('已停止，还没抓到评论' if result.stopped == '已停止' else result.stopped)
        raise comments.CommentError(f'抖音显示有 {total:,} 条评论，但网页没有给出来' if total else '这个作品没有能看的评论')
    replies = sum(c['rcount'] for c in rows)
    if replies:
        result.notes.append(f'这些评论下面一共有 {replies:,} 条回复：抖音的网页不给看内容，只有条数')
    if not result.stopped and (not want or len(rows) < want) and len(rows) + replies < total:
        result.notes.append(f'抖音显示有 {total:,} 条评论，网页给到这里就没有了：少的那些多半是被抖音折叠、隐藏的')
    return result


# 是不是弹出了人机验证
CAPTCHA = r"""(() => {
  const n = document.querySelector('#captcha_container iframe,iframe[src*="captcha"]');
  return /安全验证|验证码中间页/.test(document.title) || !!(n && n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden');
})()"""

# 往下看：评论区滚到最底下，网页就会加载下一页。图文的评论收在旁边「评论(12)」那一栏里，看不见的话先点开。
# %d：先退回去一点再往下滚（已经在最底下的话，不动一动网页不会再加载）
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
  setTimeout(() => at.scrollTo({top: at.scrollHeight, behavior: 'smooth'}), 60);
})(%d)"""
