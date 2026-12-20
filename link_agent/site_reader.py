"""只把 yt-dlp 用作指定站点的元数据解析器。由本机策略执行所有请求。"""
import io
import re
from urllib.parse import urlsplit

from yt_dlp import YoutubeDL
from yt_dlp.networking import Request, Response
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import DownloadError, ExtractorError

from .network import ACCESS_DENIED, LOGIN
from .runtime import Problem

NO_INFO = '站点没有返回可核实的作品。请提供单个公开作品的完整分享链接。'
MAX_PAGE = 5 * 1024 * 1024


class Quiet:
    def debug(self, *args, **kwargs):
        pass

    warning = error = info = debug


class Reader(YoutubeDL):
    def __init__(self, inspector):
        self.network = inspector.net
        self.last_issue = None
        super().__init__({
            'quiet': True, 'logger': Quiet(), 'no_warnings': True, 'noprogress': True,
            'simulate': True, 'skip_download': True, 'noplaylist': True, 'playlistend': 12,
            'cachedir': False, 'proxy': '', 'extract_flat': 'in_playlist', 'extractor_retries': 0,
            'socket_timeout': 7, 'ignore_no_formats_error': True,
            'js_runtimes': {}, 'remote_components': set(),
            'ffmpeg_location': str(inspector.runtime.home / '.disabled'),
        }, auto_init=False)

    def urlopen(self, req):
        if isinstance(req, str):
            req = Request(req)
        if not isinstance(req, Request):
            raise Problem('request', NO_INFO)
        host = self.network.valid(req.url).hostname
        if req.method == 'POST':
            # 只有内置提取器对已知站点读公开数据时需要提交查询。
            if (not isinstance(req.data, bytes) or len(req.data) > 256 * 1024
                    or host not in ('www.youtube.com', 'youtubei.googleapis.com', 'music.youtube.com',
                                    'www.instagram.com', 'i.instagram.com', 'api.x.com',
                                    'api.twitter.com', 'www.tiktok.com')):
                raise Problem('method', NO_INFO)
        elif req.data is not None:
            raise Problem('method', NO_INFO)
        span = req.headers.get('Range', '')
        # 不把页面、插件或解析器提供的 Cookie、Authorization、代理、证书选项转给网络层。
        with self.network.open(req.url, referer=req.headers.get('Referer', ''), span=span,
                               method=req.method, data=req.data, headers=req.headers,
                               raw_status=True, metadata_limit=MAX_PAGE) as (r, final):
            if r.status in ACCESS_DENIED:
                self.last_issue = Problem('access', ACCESS_DENIED[r.status])
                raise self.last_issue
            cap = 256 * 1024 if r.status >= 400 else MAX_PAGE
            data = b'' if req.method == 'HEAD' else self.network.read(r, cap, prefix=bool(span))
            headers = {name: value for name, value in r.getheaders()
                       if name.lower() in ('content-type', 'content-length', 'content-range',
                                           'last-modified', 'accept-ranges', 'etag')}
            response = Response(io.BytesIO(data), final, headers, r.status, r.reason)
            if not 200 <= r.status < 300:
                raise HTTPError(response)
            if (r.getheader('Content-Type', '').startswith('text/html') and re.search(
                    r'验证码中间页|请先登录|人机验证|<title>[^<]*(?:安全验证|sign in|login|captcha)',
                    data[:8192].decode('utf-8', errors='ignore'), re.I)):
                self.last_issue = Problem('access', LOGIN)
                raise self.last_issue
            return response

    def get_info_extractor(self, ie_key):
        if ie_key not in self._ies:
            raise Problem('unsupported', NO_INFO)
        return super().get_info_extractor(ie_key)

    def read(self, url, cls):
        self.last_issue = None
        instance = cls()
        self.add_info_extractor(instance)
        try:
            return instance.extract(url)
        except Problem:
            raise
        except (ExtractorError, DownloadError) as exc:
            if self.last_issue:
                raise self.last_issue
            if re.search(r'log.?in|sign.?in|cookies?|captcha|private|登录|验证|私密', str(exc), re.I):
                raise Problem('access', LOGIN) from None
            if re.search(r'\bdrm\b|protected|加密', str(exc), re.I):
                raise Problem('protected', '站点提供的媒体受保护，已停止处理。') from None
            if '编号与链接不符' in str(exc):
                raise Problem('mismatch', '网站返回的作品编号与链接不符，已停止。') from None
            if 'youtu' in (urlsplit(url).hostname or ''):
                raise Problem('site', 'YouTube 未提供可验证的公开格式。助手不启用外部脚本或账号。') from None
            raise Problem('site', NO_INFO) from None
