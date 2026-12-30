"""只负责一次匿名 HTTPS 查询。由上层核对逐条授权或用户选定的自动补全范围。"""
import http.client
import ipaddress
import re
import socket
import ssl
import sys
import threading
import time
from concurrent.futures import Future
from contextlib import closing, suppress
from urllib.parse import urlencode, urlsplit


# 服务商公告的免费接口限额为每秒一次。手动和自动共用同一时钟。
PROVIDER_HOSTS = ('api.bugpk.com', 'api.bugpk.cn')
_ticket = threading.Lock()
_next_send = 0.
_LIMIT = 2 * 1024 * 1024
_TIMEOUT = 18
_ENDPOINT = re.compile(
    r'https://((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63})'
    r'(?::([0-9]{1,5}))?(/[a-z0-9._~/-]*)?', re.ASCII | re.I)
_SHORT = re.compile(r'(?i:https://(v\.kuaishou(?:app)?\.com))/([a-zA-Z0-9_-]{1,128}/?)', re.ASCII)
_POST = re.compile(r'(?i:https://(?:www\.)?kuaishou\.com)/short-video/([a-zA-Z0-9_-]{1,128})/?', re.ASCII)
_LOCAL = ('.local', '.localhost', '.localdomain', '.internal', '.lan', '.home.arpa', '.onion')
_NAT64 = ipaddress.ip_network('64:ff9b::/96')


def normalize_endpoint(endpoint: str) -> str:
    """只接受地址本身，拒绝账号、查询参数、片段和附加文案。不联网。"""
    endpoint = endpoint.strip(' ') if isinstance(endpoint, str) and len(endpoint) <= 2048 else ''
    match = _ENDPOINT.fullmatch(endpoint)
    error = '请填写公开的 HTTPS 接口地址，不含账号、参数或片段。'
    if not match:
        raise ValueError(error)
    host, port, path = match.groups()
    host, port, path = host.lower(), int(port or 443), path or '/'
    if (len(host) > 253 or host.endswith(_LOCAL) or not 1 <= port <= 65535 or '//' in path
            or any(part in ('.', '..') for part in path.split('/'))):
        raise ValueError(error)
    return 'https://' + host + (f':{port}' if port != 443 else '') + path


def validate(endpoint: str, share: str) -> tuple[str, str]:
    endpoint = normalize_endpoint(endpoint)
    share = share.strip(' ') if isinstance(share, str) and len(share) <= 256 else ''
    short = _SHORT.fullmatch(share)
    if short:
        return endpoint, f'https://{short[1].lower()}/{short[2]}'
    post = _POST.fullmatch(share)
    if post:
        return endpoint, 'https://www.kuaishou.com/short-video/' + post[1]
    raise ValueError('请使用不含参数的快手短链接或作品链接。')


class TransientError(ValueError):
    """只允许已开启自动模式的请求重试一次。"""


class RateLimited(ValueError):
    """当前服务提示请求过于频繁，暂缓自动查询。"""


class _Error(Exception):
    """只携带可以显示给用户的固定消息。"""


def _public(ip):
    if ip.version == 6:
        if ip.ipv4_mapped:
            return _public(ip.ipv4_mapped)
        if ip in _NAT64:
            return _public(ipaddress.IPv4Address(int(ip) & 0xffffffff))
        if ip.is_site_local or ip.sixtofour or ip.teredo:
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def _addresses(host, port):
    # 套接字超时不约束系统 DNS。后台线程只做一次查询，即使超时返回也无法发送分享链接。
    result = Future()

    def resolve():
        try:
            result.set_result(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except Exception as exc:
            result.set_exception(exc)

    threading.Thread(target=resolve, daemon=True).start()
    addresses = []
    for family, _, _, _, address in result.result(timeout=5):
        ip = ipaddress.ip_address(address[0])
        if (family != (socket.AF_INET if ip.version == 4 else socket.AF_INET6) or '%' in address[0]
                or (len(address) > 3 and address[3]) or not _public(ip)):
            raise _Error('该接口指向非公网地址，已停止请求。')
        target = (family, str(ip))
        if target not in addresses:
            addresses.append(target)
    if not addresses:
        raise _Error('无法解析接口域名。')
    return addresses


def _context():
    # TLS 客户端默认要求有效证书并核对主机名，不读取 SSLKEYLOGFILE。
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if sys.platform == 'android' or hasattr(sys, 'getandroidapilevel'):
        # Chaquopy 的 OpenSSL 不一定能找到系统根证书。直接读随 requests 安装的 CA 数据。
        from pkgutil import get_data
        try:
            pem = get_data('certifi', 'cacert.pem')
            if pem:
                context.load_verify_locations(cadata=pem.decode('ascii'))
                return context
        except (ImportError, OSError, ValueError):
            pass
    context.load_default_certs()
    return context


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _connect(host, port, deadline, context):
    # 全部地址先校验，再直接连接数字 IP。仅 TCP 未连上时才试下一个地址。
    addresses = _addresses(host, port)
    for family, ip in addresses:
        with closing(socket.socket(family, socket.SOCK_STREAM)) as raw:
            raw.settimeout(min(5, _remaining(deadline)))
            try:
                raw.connect((ip, port))
            except OSError:
                if (family, ip) == addresses[-1]:
                    raise
                continue
            raw.settimeout(_remaining(deadline))
            return context.wrap_socket(raw, server_hostname=host)


def _body(response):
    if 300 <= response.status < 400:
        raise _Error('接口要求跳转，已停止请求。请填写最终接口地址。')
    if response.status == 429:
        raise RateLimited('接口请求过于频繁（429），请稍后再试。')
    if response.status in (401, 403):
        raise _Error(f'接口拒绝访问（{response.status}），请检查接口是否免登录。')
    if response.status == 404:
        raise _Error('找不到接口（404），请核对地址。')
    if response.status in (408, 500, 502, 503, 504) and not response.getheader('Retry-After'):
        raise TransientError(f'接口暂时不可用（{response.status}），请稍后再试。')
    if response.status != 200:
        raise _Error(f'接口未成功返回结果（{response.status}），请检查地址或稍后再试。')
    length = response.getheader('Content-Length')
    transfer = response.getheader('Transfer-Encoding', '').lower()
    if (response.getheader('Content-Encoding', 'identity').lower() != 'identity'
            or (transfer and (transfer != 'chunked' or length is not None))
            or (length is not None and not re.fullmatch('[0-9]+', length))):
        raise _Error('接口响应格式不受支持。')
    if length is not None and int(length) > _LIMIT:
        raise _Error('接口响应超过 2 MiB，已停止读取。')
    # 分批读，避免大量极小的 chunk 在 HTTPResponse 中同时驻留。
    data = bytearray()
    while len(data) <= _LIMIT:
        chunk = response.read(min(65536, _LIMIT + 1 - len(data)))
        if not chunk:
            break
        data.extend(chunk)
    if len(data) > _LIMIT:
        raise _Error('接口响应超过 2 MiB，已停止读取。')
    if length is not None and len(data) != int(length):
        raise _Error('接口响应不完整，请稍后再试。')
    return data.decode('utf-8-sig')


def _pace(host, stopped):
    global _next_send
    if host not in PROVIDER_HOSTS:
        return
    while True:
        if stopped and stopped():
            raise _Error('已取消实况查询。')
        with _ticket:
            now = time.monotonic()
            delay = _next_send - now
            if delay <= 0:
                _next_send = now + 1.05
                return
        time.sleep(min(delay, .1))


def fetch_route():
    """只向项目仓库请求一份小的纯数据文件。无作品参数、Cookie、授权头或重定向。"""
    from .app_update import REPO
    host = 'raw.githubusercontent.com'
    context = _context()
    deadline = time.monotonic() + 8
    # 当前预览分支保留期间在该分支维护。合入主线并清理分支后继续从 main 读取。
    for branch in ('codex/2.9.9', 'main'):
        path = f'/{REPO}/refs/heads/{branch}/services/kuaishou.json'
        with closing(_connect(host, 443, deadline, context)) as tls:
            timer = threading.Timer(_remaining(deadline), _shutdown, (tls,))
            timer.daemon = True
            timer.start()
            try:
                with closing(http.client.HTTPSConnection(host, context=context)) as conn:
                    conn.auto_open = False
                    conn.sock = tls
                    conn.request('GET', path, headers={'Accept': 'application/json', 'Accept-Encoding': 'identity',
                                                       'Connection': 'close'})
                    with conn.getresponse() as response:
                        if response.status == 404:
                            continue
                        if response.status != 200:
                            break
                        data = response.read(4097)
                        if len(data) > 4096 or response.length:
                            break
                        return data.decode('utf-8-sig')
            finally:
                timer.cancel()
    raise ValueError('未能读取项目的快手接口配置。')


def _shutdown(tls):
    with suppress(OSError):
        tls.shutdown(socket.SHUT_RDWR)


def _request(endpoint, share, stopped=None):
    url = urlsplit(endpoint)
    host, port = url.hostname, url.port or 443
    deadline = time.monotonic() + _TIMEOUT
    context = _context()
    with closing(_connect(host, port, deadline, context)) as tls:
        # 即使服务端一直零星发送数据，也要按总时限结束。
        timer = threading.Timer(_remaining(deadline), _shutdown, (tls,))
        timer.daemon = True
        timer.start()
        try:
            with closing(http.client.HTTPSConnection(host, port, context=context)) as conn:
                conn.set_debuglevel(0)
                conn.auto_open = False  # 禁止连接断开后按主机名重新解析
                conn.sock = tls
                _pace(host, stopped)
                # DNS 和 TLS 握手期间也可能已撤销授权。发送作品链接前最后核对一次。
                if stopped and stopped():
                    raise _Error('已取消实况查询。')
                _remaining(deadline)
                conn.request('GET', url.path + '?' + urlencode({'url': share}),
                             headers={'Accept': 'application/json', 'Accept-Encoding': 'identity', 'Connection': 'close'})
                with conn.getresponse() as response:
                    return _body(response)
        finally:
            timer.cancel()
            _remaining(deadline)


def query(endpoint: str, share: str, *, stopped=None) -> str:
    """一次匿名请求。只返回 UTF-8 文本，响应内容和底层错误不可写进提示。"""
    endpoint, share = validate(endpoint, share)
    try:
        return _request(endpoint, share, stopped)
    except (TransientError, RateLimited):
        raise
    except _Error as exc:
        message = str(exc)
    except TimeoutError:
        raise TransientError('接口请求超时，请稍后再试。') from None
    except ssl.SSLError:
        message = '接口安全连接失败，请检查证书和域名。'
    except (ConnectionError, http.client.IncompleteRead):
        raise TransientError('接口连接中断，请稍后再试。') from None
    except socket.gaierror:
        message = '无法解析接口域名，请检查地址和网络。'
    except UnicodeDecodeError:
        message = '接口未返回有效的 UTF-8 文本。'
    except Exception:
        message = '无法访问接口，请检查地址和网络。'
    raise ValueError(message)
