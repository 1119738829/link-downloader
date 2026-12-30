"""抖音的下载服务器认不认来源（Referer）：播放入口每次随机转到一台，有一家（v96-hcc）看到来源就回 403；作品网页给的那几台正好相反，没有它才回 403；
别的带不带都给。核实清晰度、下载、只下一段、图文里的实况视频、AI 助手，都经过这一处：不给的就换一种再要，记住哪一台要哪种（WEB-59）"""
import re
import urllib.parse

SOURCE = 'https://www.douyin.com/'
_ENTRY = re.compile(r'https?://(?:[\w-]+\.)*(?:snssdk|amemv|(?:ies)?douyin)\.com/aweme/v1/play', re.I)          # 播放入口：自己不管来源，转去的那台才管
_SERVER = re.compile(r'https?://(?:[\w-]+\.)*(?:douyinvod|365yg|zjcdn)\.com/', re.I)
_wants = {}             # {哪一台: 带不带}


def unmarked(urls):
    """平台在图片模板里写 -water:，在视频入口用 playwm。签名参数不参与判断。"""
    out = []
    for url in urls:
        if not isinstance(url, str) or not url:
            continue
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            continue
        if re.search(r'watermark|-water:|/playwm/', urllib.parse.unquote(parts.path), re.I):
            continue
        if any(key.lower() in ('watermark', 'water_mark') and value.lower() in ('1', 'true', 'yes', 'on')
               for key, value in urllib.parse.parse_qsl(parts.query)):
            continue
        out.append(url)
    return out


def _host(url):
    return urllib.parse.urlsplit(url).hostname or ''


def wants(url, given=True):
    """问这个地址，该不该带来源。入口一律不带，转去的那台说不定看到就不给；带签名的那个（www.douyin.com）没有来源就不给。given：没问过的，照原来写的"""
    return _host(url) == 'www.douyin.com' if _ENTRY.match(url) else _wants.get(_host(url), given)


def headers(url, given):
    """问这个地址用的请求头：given 里别的照旧，来源该带的带上、不该带的去掉"""
    mine = {k: v for k, v in given.items() if k.lower() != 'referer'}
    had = next((v for k, v in given.items() if k.lower() == 'referer'), '')
    return {**mine, 'Referer': had or SOURCE} if wants(url, bool(had)) else mine


def media(url):
    """是不是抖音的视频文件"""
    return bool(_ENTRY.match(url) or _SERVER.match(url) or _host(url) in _wants)


def wrap(send, stopped=lambda: False):
    """send(请求) 外面包一层。回 403 的，换一种向转到的那台再要一次，不回头问入口：入口问得多了要人机验证。还不给，照头一次的说（多半是地址过期了）。
    来源写着别家的不管：汽水音乐的歌也放在这几台上，要的是它自己的。stopped()：用户已经点了取消，就不再要"""
    from yt_dlp.networking.exceptions import HTTPError, RequestError

    def dressed(req, url, want=None):
        new = req.copy()
        new.url = url
        if want is None:
            want = wants(url, 'Referer' in req.headers)
        if want:
            new.headers['Referer'] = SOURCE
        else:
            new.headers.pop('Referer', None)
        return new, want

    def ask(req):
        url = getattr(req, 'url', '')
        if not media(url) or not _ENTRY.match(url) and req.headers.get('Referer', SOURCE) != SOURCE:
            return send(req)
        new, want = dressed(req, url)
        try:
            r = send(new)
        except HTTPError as e:
            if e.status != 403 or _ENTRY.match(at := e.response.url) or stopped():
                raise
            new, want = dressed(req, at, not want)
            try:
                r = send(new)
            except RequestError as again:
                if isinstance(again, HTTPError):
                    again.close()
                raise e from None           # 头一次的不能先关：拿到的人还要读它写了什么
            e.close()
        if not _ENTRY.match(r.url):
            _wants[_host(r.url)] = want
        return r
    return ask
