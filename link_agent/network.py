"""解析和下载共用的出站策略。手工跳转，每一跳直连核对过的地址。"""
import contextlib
import http.client
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from .runtime import Problem

MAX_URL = 8192
REDIRECTS = (301, 302, 303, 307, 308)
LOGIN = '网站要求登录、人工验证或拒绝了访问。请在浏览器自行确认权限，助手不会使用登录资料。'
UNSAFE = '只支持公开的 HTTP(S) 媒体，已拒绝不安全的地址或跳转。'
NETWORK = '无法连接媒体服务器，请检查网络或重新解析。'
NO_MEDIA = '没有找到可验证的音视频或图片。动态网页可能需要登录或在网页中操作。'


def public_ip(value):
    address = ipaddress.ip_address(value)
    if address.version == 6:
        if address.ipv4_mapped:
            return public_ip(str(address.ipv4_mapped))
        # 不接受过渡、隧道及本地范围地址。
        if (address.sixtofour or address.teredo or address.is_site_local
                or address in ipaddress.ip_network('64:ff9b::/96')
                or address in ipaddress.ip_network('64:ff9b:1::/48')):
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


def validate(url, sample_origin=''):
    if not isinstance(url, str) or not 1 <= len(url) <= MAX_URL or re.search(r'[\x00-\x20\x7f\\]', url):
        raise Problem('blocked_url', UNSAFE)
    try:
        u = urlsplit(url)
        host = (u.hostname or '').encode('idna').decode('ascii').lower().rstrip('.')
        port = u.port
    except (ValueError, UnicodeError):
        raise Problem('blocked_url', UNSAFE) from None
    if u.scheme not in ('http', 'https') or not host or '@' in u.netloc or '%' in u.netloc:
        raise Problem('blocked_url', UNSAFE)
    if sample_origin and f'{u.scheme}://{u.netloc}' == sample_origin:
        return u
    if port is not None and port != (443 if u.scheme == 'https' else 80):
        raise Problem('blocked_url', UNSAFE)
    if host in ('localhost', 'localhost.localdomain') or host.endswith(('.localhost', '.local', '.internal', '.lan')):
        raise Problem('blocked_url', UNSAFE)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if ('.' not in host or not re.fullmatch(r'[a-z0-9.-]+', host)
                or re.fullmatch(r'(?:0x[a-f0-9]+|[0-9]+)(?:\.(?:0x[a-f0-9]+|[0-9]+))*', host)):
            raise Problem('blocked_url', UNSAFE) from None
    else:
        if not public_ip(str(ip)):
            raise Problem('blocked_url', UNSAFE)
    return u._replace(netloc=f'[{host}]' if ':' in host else host)


def origin_referer(url):
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, '/', '', ''))


class Network:
    def __init__(self, runtime, *, check=None, timeout=12, limit=100):
        self.sample_origin = runtime.sample_origin
        self.check = check or (lambda: None)
        self.timeout = timeout
        self.limit = limit
        self.ssl = None

    def valid(self, url):
        return validate(url, self.sample_origin)

    def connection(self, u):
        port = u.port or (443 if u.scheme == 'https' else 80)
        host = u.hostname
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        sample = f'{u.scheme}://{u.netloc}' == self.sample_origin
        if not addresses or not all(public_ip(a[4][0]) or (sample and a[4][0] == '127.0.0.1') for a in addresses):
            raise Problem('blocked_url', UNSAFE)
        # 保留 HTTP Host 和 TLS SNI。socket.connect 使用数字地址，不二次按域名解析。
        for family, socktype, proto, _, endpoint in addresses[:4]:
            self.check()
            sock = socket.socket(family, socktype, proto)
            try:
                sock.settimeout(self.timeout)
                sock.connect(endpoint)
                if u.scheme == 'https':
                    if self.ssl is None:
                        self.ssl = ssl.create_default_context()
                    sock = self.ssl.wrap_socket(sock, server_hostname=host)
                conn = http.client.HTTPConnection(host, port=port, timeout=self.timeout)
                conn.sock = sock
                return conn
            except OSError:
                sock.close()
        raise Problem('network', NETWORK)

    @contextlib.contextmanager
    def open(self, url, *, referer='', span='', method='GET', data=None, headers=None, raw_status=False):
        if method not in ('GET', 'HEAD', 'POST') or (method == 'POST' and not isinstance(data, bytes)):
            raise Problem('method', '不支持这个站点的请求方式。')
        sent = {'User-Agent': 'LinkDownloader/1.0', 'Accept': '*/*', 'Accept-Encoding': 'identity',
                'Connection': 'close'}
        for key, value in (headers or {}).items():
            name = key.title()
            if name in ('Accept', 'Content-Type', 'Accept-Language') and isinstance(value, str):
                sent[name] = value
        if referer:
            sent['Referer'] = origin_referer(self.valid(referer).geturl())
        if span:
            if not re.fullmatch(r'bytes=\d+-\d*', span):
                raise Problem('range', '不支持这个媒体区间。')
            sent['Range'] = span
        for _ in range(6):
            self.check()
            self.limit -= 1
            if self.limit < 0:
                raise Problem('too_many', '页面请求过多，请提供具体作品或媒体链接。')
            u = self.valid(url)
            target = quote(urlunsplit(('', '', u.path or '/', u.query, '')), safe='/%:@?&=,+;!$()~*[]-._')
            conn = None
            try:
                conn = self.connection(u)
                conn.request(method, target, body=data, headers=sent)
                response = conn.getresponse()
            except Problem:
                if conn:
                    conn.close()
                raise
            except (OSError, http.client.HTTPException, ValueError, UnicodeError):
                if conn:
                    conn.close()
                raise Problem('network', NETWORK) from None
            with contextlib.closing(conn), response:
                if response.status in REDIRECTS:
                    location = response.getheader('Location', '')
                    if not location or (method == 'POST' and response.status in (307, 308)):
                        raise Problem('redirect', '重定向无效或不受支持。')
                    url = urljoin(url, location)
                    if u.scheme == 'https' and urlsplit(url).scheme != 'https':
                        raise Problem('blocked_url', UNSAFE)
                    if method == 'POST':
                        method, data = 'GET', None
                        sent.pop('Content-Type', None)
                    continue
                if not raw_status:
                    if response.status in (401, 403, 407, 429, 451):
                        raise Problem('access', LOGIN)
                    if response.status not in (200, 206):
                        raise Problem('http', f'媒体服务器返回 HTTP {int(response.status)}，请尝试重新解析。')
                if response.getheader('Content-Encoding', 'identity').lower() not in ('', 'identity'):
                    raise Problem('encoding', '媒体服务器使用了不支持的压缩方式。')
                yield response, u.geturl()
                return
        raise Problem('redirect', '链接跳转次数过多。')

    def read(self, response, limit, *, prefix=False):
        chunks = bytearray()
        deadline = time.monotonic() + self.timeout * 2
        while len(chunks) < limit + (not prefix):
            self.check()
            if time.monotonic() > deadline:
                raise Problem('timeout', '读取媒体信息超时。')
            block = response.read(min(65536, limit + (not prefix) - len(chunks)))
            if not block:
                break
            chunks.extend(block)
        if len(chunks) > limit:
            raise Problem('too_large', '页面或媒体清单过大，请提供更具体的链接。')
        return bytes(chunks)
