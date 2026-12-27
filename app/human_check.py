"""人机验证放进软件里，由用户自己点（X-197）。两端共用。

网站觉得这个网络要得太多时，给的是「验证码中间页」：要真人点一下、拖一下。软件不替人点，也不绕过去，只做三件事：
记住拦人的是哪个网页；把那个真网页打开给用户（电脑上是单独的浏览器窗口，手机上就在软件里）；做完以后，把网站发给访客的 Cookie 接过来，
后面的请求带着它。带着还被拦的，照实说。

接过来的只放在内存里，关掉软件就没有了；过了一个小时、又被拦了，就不再带。没有专门解析器的网站不走这里，和登录一样存下来（login_ui.py、SiteLoginActivity.kt）。"""
import copy
import re
import threading
import time
from urllib.parse import urlsplit

from .login_check import match

DOUYIN = 'douyin.com'
# 网站: 它的网页分在哪几个域名上
SITES = {DOUYIN: (DOUYIN, 'iesdouyin.com', 'snssdk.com'),
         'kuaishou.com': ('kuaishou.com', 'gifshow.com', 'chenzhongtech.com', 'kuaishouapp.com')}
# 抖音给每个访客的编号，几个域名上是同一个人：缺的用刚验证过的那个域名上的补。登录着的只接这两条，别的里面有登录，不能带到本来不带登录的请求里
VISITOR = 'ttwid', 's_v_web_id'
_STALE = '__ac_', 'msToken'             # 网站随时换新的，存下来的马上就过时
# 像是登录的一条都不接：快手没有专门的登录标志，在网页里顺手登录了也认不出来
_LOGIN = re.compile(r'(?i)^(b?userid|passtoken|sessionid\w*|s?sid_\w+|uid_tt\w*|passport_\w+)$|_(st|ph)$')
_GOOD, _SOON = 3600, 600                # 验证过一次，多久里算数；多久里又被拦，要说「刚才验证过了」
_lock = threading.Lock()
# 网站: 拦过人的网页，最近的在最后 / (什么时候验证的, 在哪个域名上) / {域名: 接过来的 Cookie}（没有这个域名 = 在那里不算数了）
_page, _done, _jar = {}, {}, {}
_moved = float('-inf')                  # 什么时候换的网络


def _domain(key, url):
    """这个网址在这个网站的哪个域名上，都不是的是空的"""
    try:
        host = urlsplit(url or '').hostname or ''
    except ValueError:
        return ''
    return next((d for d in SITES.get(key, ()) if match(host, d)), '')


def key_of(url):
    """这个网址是哪个网站的。只有上面那两个，别的是空的"""
    return next((key for key in SITES if _domain(key, url)), '')


def asked(msg, url):
    """解析、下载 url 时的报错 msg 说的是要人机验证 → 哪个网站；说的是别的，是空的"""
    return key_of(url) if '要求人机验证' in (msg or '') else ''


def met(url):
    """网站在这一页要人机验证"""
    if key := key_of(url):
        with _lock:
            _page[key] = (*[u for u in _page.get(key, ()) if u != url][-49:], url)


def before(url, sent, took=None):
    """sent 那时候问出去的，后来用户才做完验证、换了网络：回话说要验证，说的是之前的事，不算。
    took：带着的 Cookie 是什么时候拿的。网页一直开着、隔一阵子才往下翻一页的，比 sent 早；不写就是一样。
    抖音的播放入口有的在别的域名上（amemv.com），不往那里带 Cookie，验证过没有照抖音的算"""
    done = _done.get(key_of(url) or DOUYIN, (float('-inf'),))[0]
    return sent is not None and (_moved > sent or done > (sent if took is None else took))


def refused(url, sent=None, took=None):
    """这个网页又要验证了：在那里的访客不算数了，接过来的不再带，抄到别的域名上的也是同一个。别的域名上是另一个访客的照样用：
    手机上在分享页做完，主站的网页用的还是以前的编号，那里拦着，不等于分享页也不认。什么时候验证的还记着，刚验证过又被拦的要换一种说法。
    sent、took：什么时候问出去的，见 before。做完验证、换网络以前就问的不算，返回 False"""
    if before(url, sent, took):
        return False
    met(url)
    key = key_of(url)
    with _lock:
        mine = dict(_jar.pop(key, ()))
        bad = {(c.name, c.value) for c in mine.pop(_domain(key, url), ())}
        mine = {d: tuple(c for c in row if (c.name, c.value) not in bad) for d, row in mine.items()}
        if any(mine.values()):
            _jar[key] = {d: row for d, row in mine.items() if row}
    return True


def drop(key=''):
    """用户清除了这个网站的登录（不给 key：全部）：在网页里做过的验证也一起不要了"""
    with _lock:
        for x in (_jar, _done):
            x.pop(key, None) if key else x.clear()


def page(key, default=''):
    """要验证的是哪个网页。default 自己就是拦过人的，用它（点哪张卡片的「去验证」，打开的就是哪一张的）；不然是最近拦人的那个，没有记下来的还是 default"""
    seen = _page.get(key) or (default,)
    return default if default in seen else seen[-1]


def _since(key):
    return time.monotonic() - _done[key][0] if key in _done else float('inf')


def verified(key):
    """用户刚在这个网站的网页里做过验证，主站的网页还认"""
    return key in _jar.get(key, ()) and _since(key) < _GOOD


def recently(key, url=''):
    """刚做过验证：又被拦的话，再做一次多半也没有用。换过网络的不算，在这里还没做过。url：只算在这个网页的域名上做的（手机上分享页、主站的网页各要做一次；
    电脑的浏览器打开分享页会自己转到主站，做一次就够）"""
    return _since(key) < _SOON and _done[key][0] >= _moved and (not url or _done[key][1] in ('', _domain(key, url)))


def moved():
    """换了网络：刚才是在原来那个网络上做的，在这里又被拦不能说「刚才验证过了」。接过来的 Cookie 照样用，能用多久也不变"""
    global _moved
    _moved = time.monotonic()


def passed(key, cookies, logged=False, at=''):
    """用户在网页里做完了。cookies：那个浏览器里的（http.cookiejar.Cookie），logged：在里面登录着这个网站，at：打开的是哪个网页。
    返回接到了几条。一条都没有（网页没打开）：不算做过"""
    domains, at = SITES.get(key, ()), _domain(key, at or page(key))
    mine = [c for c in cookies if c.name and any(match(c.domain, d) for d in domains) and not c.is_expired()
            and (c.name in VISITOR if logged else not c.name.startswith(_STALE) and not _LOGIN.search(c.name))]
    if key == DOUYIN:
        for name in VISITOR:
            have = sorted((c for c in mine if c.name == name), key=lambda c: not match(c.domain, at))
            for d in domains if have else ():
                if not any(match(c.domain, d) for c in have):
                    c = copy.copy(have[0])
                    c.domain, c.path, c.domain_specified, c.domain_initial_dot = '.' + d, '/', True, True
                    mine.append(c)
    if mine or logged and domains:
        with _lock:
            _jar[key] = {d: tuple(c for c in mine if match(c.domain, d)) for d in domains}
            _done[key] = time.monotonic(), at
        return len(mine) or 1
    return 0


def cookies(key=''):
    """接过来的、还算数的 Cookie（key：只要这个网站的）"""
    with _lock:
        return tuple(c for k, mine in _jar.items() if (not key or k == key) and _since(k) < _GOOD for row in mine.values() for c in row if not c.is_expired())


def fill(jar):
    """放进这一次请求的 Cookie 里。登录着的那一份里也有访客编号，是登录那时候的：用刚验证过的，网页里登录和它本来就是一起用的。别的同名的不动。
    只放上次放过以后又验证过的那个网站的：另一个网站这段时间里可能自己又给换了新的。
    jar.ours：动过哪几条，它们不能写回用户自己的 cookies.txt；又验证过一次的，换的也是这几条"""
    now, last, places = time.monotonic(), getattr(jar, 'filled', float('-inf')), SITES[DOUYIN]
    ours = [c for key, (at, _) in tuple(_done.items()) if at >= last for c in cookies(key)]
    fresh = {(c.name, d) for c in ours for d in places if c.name in VISITOR and match(c.domain, d)}
    again = {(c.domain, c.path, c.name) for c in ours} & getattr(jar, 'ours', set())
    with jar._cookies_lock:             # 解析进行到一半也会来放（见 sent），几个线程用着同一份
        old = [c for c in jar if (c.domain, c.path, c.name) in again or any((c.name, d) in fresh and match(c.domain, d) for d in places)]
        for c in old:
            jar.clear(c.domain, c.path, c.name)
        have = {(c.domain.lstrip('.'), c.name) for c in jar}
        new = [c for c in ours if (c.domain.lstrip('.'), c.name) not in have]
        for c in new:
            jar.set_cookie(c)
        jar.filled, jar.ours = now, getattr(jar, 'ours', set()) | {(c.domain, c.path, c.name) for c in (*old, *new)}


def sent(jar):
    """这就要去问了，返回现在是什么时候（before、refused 要用）。排着等名额的时候用户把验证做完了的，先换上新的：
    不然带着旧的去问，白问一次不说，被拦了还算到刚做好的头上"""
    if any(at >= getattr(jar, 'filled', 0) for at, _ in tuple(_done.values())):
        fill(jar)
    return time.monotonic()


def leave(jar):
    """从这一次请求的 Cookie 里拿出来"""
    ours = {(c.domain, c.path, c.name, c.value) for c in cookies()}
    for c in [c for c in jar if (c.domain, c.path, c.name, c.value) in ours]:
        jar.clear(c.domain, c.path, c.name)


def strip(info):
    """解析结果里不留 Cookie：yt-dlp 会把和视频地址同域名的抄进每个格式里，以后下载时又拿出来，盖掉那时候的（后来又验证过、换了登录）。
    抖音、快手的每次都照当时的重新带；别的网站，有的要靠解析时领到的那几条才下得了，不动"""
    if key_of(info.get('webpage_url')):
        for f in (info, *(info.get('formats') or ()), *(info.get('requested_formats') or ())):
            f.pop('cookies', None)
    return info


def forget(domain, name):
    """这个域名上的这一条不管用：不再带"""
    with _lock:
        for key, mine in _jar.items():
            _jar[key] = {d: tuple(c for c in row if c.name != name or not match(c.domain, domain)) for d, row in mine.items()}
