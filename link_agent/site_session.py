"""一次提取、一个平台的 HTTP 会话。普通网页、下载、FFmpeg 都没有此能力。"""
import http.cookiejar
import re
from urllib.request import Request

# 登录域和访客域分开。短链、图片、播放器、CDN 不在登录目标中。
PORTALS = {
    '哔哩哔哩': ('bilibili.com', 'www.bilibili.com', 'api.bilibili.com'),
    'YouTube': ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com'),
    'X': ('x.com', 'api.x.com', 'twitter.com', 'api.twitter.com'),
    '抖音': ('douyin.com', 'www.douyin.com', 'm.douyin.com'),
    '小红书': ('xiaohongshu.com', 'www.xiaohongshu.com'),
    '快手': ('kuaishou.com', 'www.kuaishou.com'),
    'TikTok': ('tiktok.com', 'www.tiktok.com'),
    'Instagram': ('instagram.com', 'www.instagram.com', 'i.instagram.com'),
    'Reddit': ('reddit.com', 'www.reddit.com', 'old.reddit.com'),
    'Vimeo': ('vimeo.com', 'www.vimeo.com'),
}
VISITORS = {
    '抖音': ('iesdouyin.com', 'www.iesdouyin.com', 'm.iesdouyin.com'),
    '快手': ('gifshow.com', 'm.gifshow.com'),
}
MEDIA_ORIGINS = {
    '哔哩哔哩': 'https://www.bilibili.com/',
    '抖音': 'https://www.douyin.com/',
    '小红书': 'https://www.xiaohongshu.com/',
    '快手': 'https://www.kuaishou.com/',
    'YouTube': 'https://www.youtube.com/',
    'X': 'https://x.com/',
}


def media_headers(origin):
    """探测和正式读取使用相同的内置参数，禁用用户登录和页面自带请求头。"""
    if origin not in MEDIA_ORIGINS.values():
        return {}
    from app.extractors import DESKTOP_UA, MOBILE_UA

    return {'User-Agent': MOBILE_UA if origin == MEDIA_ORIGINS['抖音'] else DESKTOP_UA}


def x_query(u):
    return ((u.hostname in ('api.x.com', 'api.twitter.com') and u.path == '/1.1/guest/activate.json')
            or (u.hostname in ('x.com', 'twitter.com') and
                re.fullmatch(r'/i/api/graphql/[\w-]{1,128}/TweetResultByRestId', u.path)))


def youtube_query(u):
    return (u.hostname in PORTALS['YouTube']
            and u.path in ('/youtubei/v1/player', '/youtubei/v1/next'))


class Policy(http.cookiejar.DefaultCookiePolicy):
    def __init__(self, hosts):
        super().__init__(strict_ns_domain=self.DomainStrictNonDomain)
        self.hosts = hosts

    def set_ok(self, cookie, request):
        return (cookie.domain.lstrip('.') in self.hosts and len(cookie.name) <= 256
                and len(cookie.value or '') <= 8192 and super().set_ok(cookie, request))


def safe_value(value):
    return isinstance(value, str) and re.fullmatch(r'[\x20-\x7e]{1,8192}', value)


class SiteSession:
    def __init__(self, site, jar):
        self.site = site
        self.hosts = PORTALS.get(site, ()) + VISITORS.get(site, ())
        self.jar = jar
        jar.set_policy(Policy(self.hosts))

    def scoped(self, u):
        return u.scheme == 'https' and u.hostname in self.hosts

    def receive(self, u, response):
        # 先接收再处理重定向。不能把响应头复制给提取结果或 MCP。
        if self.scoped(u) and len(self.jar) < 256 and response.getheader('Set-Cookie'):
            self.jar.extract_cookies(response, Request(u.geturl()))

    def headers(self, u, source, first):
        result = {}
        if safe_value(source.get('User-Agent')):
            result['User-Agent'] = source['User-Agent']
        if source.get('Sec-Fetch-Mode') == 'navigate':
            result['Sec-Fetch-Mode'] = 'navigate'
        if not self.scoped(u):
            return result
        # 每跳重新按 HTTPS、域、路径、过期时间选择。绝不沿用上一跳的请求头。
        value = self.jar.get_cookie_header(u.geturl())
        if value and re.fullmatch(r'[\x20-\x7e]{1,32768}', value):
            result['Cookie'] = value
        if not first:
            return result
        allowed = ()
        if self.site == 'X' and x_query(u):
            allowed = ('Authorization', 'X-Csrf-Token', 'X-Guest-Token', 'X-Twitter-Auth-Type',
                       'X-Twitter-Client-Language', 'X-Twitter-Active-User')
        elif self.site == '哔哩哔哩' and source.get('Origin') == 'https://www.bilibili.com':
            result['Origin'] = source['Origin']
        elif self.site == 'YouTube' and youtube_query(u):
            allowed = ('X-Youtube-Client-Name', 'X-Youtube-Client-Version', 'X-Goog-Visitor-Id',
                       'X-Youtube-Bootstrap-Logged-In', 'X-Goog-AuthUser', 'X-Goog-PageId', 'Authorization')
            for key in ('Origin', 'X-Origin'):
                if source.get(key) == 'https://' + u.hostname:
                    result[key] = source[key]
        for key in allowed:
            if safe_value(source.get(key)):
                result[key] = source[key]
        return result
