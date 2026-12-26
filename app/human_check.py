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
_page, _done, _jar = {}, {}, {}         # 网站: 拦过人的网页，最近的在最后 / 什么时候验证的 / 接过来的 Cookie（没有这一项 = 那次验证不算数了）


def key_of(url):
    """这个网址是哪个网站的。只有上面那两个，别的是空的"""
    try:
        host = urlsplit(url or '').hostname or ''
    except ValueError:
        return ''
    return next((key for key, domains in SITES.items() if any(match(host, d) for d in domains)), '')


def asked(msg, url):
    """解析、下载 url 时的报错 msg 说的是要人机验证 → 哪个网站；说的是别的，是空的"""
    return key_of(url) if '要求人机验证' in (msg or '') else ''


def met(url):
    """网站在这一页要人机验证"""
    if key := key_of(url):
        with _lock:
            _page[key] = (*[u for u in _page.get(key, ()) if u != url][-49:], url)


def refused(url):
    """验证过的那个网页，又要验证了：前面那次不算数了，接过来的也不再带。什么时候验证的还记着，刚验证过又被拦的要换一种说法"""
    met(url)
    with _lock:
        _jar.pop(key_of(url), None)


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
    return time.monotonic() - _done[key] if key in _done else float('inf')


def verified(key):
    """用户刚在这个网站的网页里做过验证，还算数"""
    return key in _jar and _since(key) < _GOOD


def recently(key):
    """刚做过验证：又被拦的话，再做一次多半也没有用"""
    return _since(key) < _SOON


def passed(key, cookies, logged=False):
    """用户在网页里做完了。cookies：那个浏览器里的（http.cookiejar.Cookie），logged：在里面登录着这个网站。
    返回接到了几条。一条都没有（网页没打开）：不算做过"""
    domains = SITES.get(key, ())
    mine = [c for c in cookies if c.name and any(match(c.domain, d) for d in domains) and not c.is_expired()
            and (c.name in VISITOR if logged else not c.name.startswith(_STALE) and not _LOGIN.search(c.name))]
    if key == DOUYIN:
        host = urlsplit(page(key)).hostname or ''
        for name in VISITOR:
            have = sorted((c for c in mine if c.name == name), key=lambda c: not match(host, c.domain.lstrip('.')))
            for d in domains if have else ():
                if not any(match(c.domain, d) for c in have):
                    c = copy.copy(have[0])
                    c.domain, c.path, c.domain_specified, c.domain_initial_dot = '.' + d, '/', True, True
                    mine.append(c)
    if mine or logged and domains:
        with _lock:
            _jar[key], _done[key] = tuple(mine), time.monotonic()
        return len(mine) or 1
    return 0


def cookies(key=''):
    """接过来的、还算数的 Cookie（key：只要这个网站的）"""
    with _lock:
        return tuple(c for k, row in _jar.items() if (not key or k == key) and _since(k) < _GOOD for c in row if not c.is_expired())


def fill(jar):
    """放进这一次请求的 Cookie 里。已经有同名的（登录着的那一份）不动"""
    have = {(c.domain.lstrip('.'), c.name) for c in jar}
    for c in cookies():
        if (c.domain.lstrip('.'), c.name) not in have:
            jar.set_cookie(c)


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
        for key, rows in _jar.items():
            _jar[key] = tuple(c for c in rows if c.name != name or not match(c.domain, domain))
