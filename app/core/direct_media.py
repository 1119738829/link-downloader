"""只在用户点复制后，匿名核对当前清晰度的单文件。地址不进历史和日志。"""
import http.client
import ipaddress
import re
import socket
import time
from urllib.parse import urlsplit


_BLOCK = ('has_drm', 'is_live', 'is_private', 'requires_login', 'cookies', 'http_cookies', 'fragments',
          'manifest_url', 'fragment_base_url', 'requested_fragments', 'extra_param_to_segment_url', 'http_post_data')
_HEADERS = {'accept', 'accept-encoding', 'accept-language', 'user-agent', 'sec-fetch-mode', 'connection'}
_PRIVATE = re.compile(r'(?:^|[-_/.])(?:auth|secret|expires?|signed?|sig|signature|token|private|key|access|session|'
                      r'policy|secure|hmac|jwt|part|segment|fragment|chunk)(?:$|[-_/.0-9])|[a-f0-9]{24}|[a-z0-9_-]{36}', re.I)


def _format(info, opt):
    if not opt or opt.kind not in ('video', 'audio') or opt.convert or len(opt.streams) != 1:
        return
    fid = opt.streams[0][0]
    if not fid or fid != opt.format:
        return
    matches = [f for f in info.get('formats') or [info] if f.get('format_id') == fid]
    if len(matches) != 1:
        return
    f = matches[0]
    for source in (info, f):
        if any(source.get(k) for k in _BLOCK) or source.get('availability') not in (None, 'public'):
            return
        if any(k.lower() not in _HEADERS for k in (source.get('http_headers') or {})):
            return
    if f.get('protocol') not in (None, 'http', 'https') or f.get('acodec') == 'none':
        return
    if (f.get('vcodec') == 'none') != (opt.kind == 'audio'):
        return
    url = f.get('url') or ''
    if not re.fullmatch(r'https?://[a-zA-Z0-9.-]+/[a-zA-Z0-9._/-]+', url):
        return
    u = urlsplit(url)
    host = u.hostname or ''
    if not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,24}', host) or host.endswith(('.local', '.internal', '.localhost')):
        return
    if _PRIVATE.search(u.path) or '..' in u.path:
        return
    ext = u.path.rsplit('.', 1)[-1].lower()
    if ext not in (('m4a', 'mp3') if opt.kind == 'audio' else ('mp4', 'webm')) or f.get('ext') != ext:
        return
    return f


def candidate(info, opt):
    """可在菜单中提供检查入口。这里不发请求。"""
    return bool(_format(info, opt))


def _connection(u):
    # 只连接本次核对过的公网地址。保留原主机名用于 HTTPS 证书检查。
    cls = http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection
    conn = cls(u.hostname, timeout=4)
    addresses = socket.getaddrinfo(u.hostname, conn.port, type=socket.SOCK_STREAM)
    ip = ipaddress.ip_address(addresses[0][4][0])
    if not ip.is_global or ip.is_multicast:
        raise ValueError()
    sock = socket.create_connection((str(ip), conn.port), timeout=4)
    try:
        if u.scheme == 'https':
            import ssl
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=u.hostname)
        conn.sock = sock
        return conn
    except Exception:
        sock.close()
        raise


def _tracks(data):
    # 常见 MP4 的 moov 在开头。只看完整的盒子，避免把网页里的关键词当成音视频。
    pos = 0
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], 'big')
        if length < 8 or pos + length > len(data):
            break
        key = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + length]
        if key in (b'moov', b'trak', b'mdia'):
            yield from _tracks(body)
        elif key == b'hdlr':
            yield body[8:12]
        pos += length


def _matches(f, mime, data):
    ext = f['ext']
    if ext == 'mp3':
        return mime == 'audio/mpeg' and (data.startswith(b'ID3') or data[:1] == b'\xff' and data[1] & 224 == 224)
    known = f.get('vcodec') not in ('none', 'unknown', None, '') and f.get('acodec') not in ('none', 'unknown', None, '')
    if ext == 'webm':
        return mime == 'video/webm' and known and data.startswith(b'\x1a\x45\xdf\xa3')
    if data[4:8] != b'ftyp':
        return False
    tracks = set(_tracks(data))
    if ext == 'm4a':
        return mime in ('audio/mp4', 'audio/x-m4a') and b'soun' in tracks and b'vide' not in tracks
    return mime == 'video/mp4' and ({b'soun', b'vide'} <= tracks or not tracks and known and b'mdat' in data)


def verify(info, opt):
    """不跟跳转，不带浏览器状态。失败只返回空串，异常原文可能含地址。"""
    try:
        f = _format(info, opt)
        if not f:
            return ''
        u = urlsplit(f['url'])
        conn = _connection(u)
        try:
            conn.request('GET', u.path)
            with conn.getresponse() as r:
                if r.status != 200 or r.getheader('Set-Cookie') or r.getheader('Content-Range'):
                    return ''
                if re.search('private|no-store', r.getheader('Cache-Control', ''), re.I):
                    return ''
                size = int(r.getheader('Content-Length', '0'))
                if size < 64 or f.get('filesize') and f['filesize'] != size:
                    return ''
                end = time.monotonic() + 4
                data = bytearray()
                count = min(size, 65536)
                while len(data) < count:
                    part = r.read1(count - len(data))
                    if not part or time.monotonic() > end:
                        return ''
                    data.extend(part)
                if _matches(f, r.headers.get_content_type(), bytes(data)):
                    return f['url']
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        pass
    return ''
