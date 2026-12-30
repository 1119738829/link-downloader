"""快手实况补全。只供两端首页主动解析和设置使用，不挂到通用提取器、下载器或恢复流程上。"""
import json
import os
import re
import threading
import time
from functools import lru_cache
from urllib.parse import urlsplit

from . import config, fsutil, ks_live, ks_request, secure_store


DEFAULT_ENDPOINT = 'https://api.bugpk.com/api/ksjx'
_ROUTE_REVISION = 1
_refreshing = threading.Lock()
_next_check = 0.
_LOCK = threading.Lock()
_SLOTS = threading.BoundedSemaphore(2)
_limited = ('', 0.)
_EMPTY = ('', False)
_SHARE = re.compile(
    r'https://(?:(?:v\.kuaishou(?:app)?\.com|(?:www\.)?kuaishou\.com/f)/[a-zA-Z0-9_-]{1,128}'
    r'|(?:www\.)?kuaishou\.com/short-video/[a-zA-Z0-9_-]{1,128}'
    r'|(?:v\.m\.chenzhongtech\.com|[mc]\.kuaishou\.com|m\.gifshow\.com)/fw/photo/[a-zA-Z0-9_-]{1,128})')


def may_contain_share(text):
    # 这里只决定要不要读取设置。发送前还会核实完整 URL 和解析到的平台。
    return bool(_SHARE.search(text or ''))


def _path():
    # 与可导入的普通设置隔离。授权仅在当前设备、当前用户下生效。
    return os.path.join(config.DATA, 'ks-live.bin')


def _route(data):
    """只接受已知服务的免登录 HTTPS 路径，不允许配置改变请求协议或注入其他网站。"""
    if (not isinstance(data, dict) or set(data) != {'schema', 'revision', 'endpoint'}
            or type(data['schema']) is not int or data['schema'] != 1
            or type(data['revision']) is not int or not 1 <= data['revision'] < 2**31):
        raise ValueError
    address = ks_request.normalize_endpoint(data['endpoint'])
    target = urlsplit(address)
    if target.hostname not in ks_request.PROVIDER_HOSTS or target.port or target.path == '/':
        raise ValueError
    return data['revision'], address


def _route_file():
    return os.path.join(config.DATA, 'ks-route.json')


def _cached_route():
    try:
        with open(_route_file(), 'rb') as f:
            raw = f.read(4097)
        if len(raw) > 4096:
            raise ValueError
        data = json.loads(raw)
        revision, url = _route(data)
        if revision > _ROUTE_REVISION:
            return revision, url
    except (OSError, TypeError, ValueError, RecursionError):
        pass
    return _ROUTE_REVISION, DEFAULT_ENDPOINT


@lru_cache(maxsize=1)
def _startup_route(folder):
    # 本次运行固定地址，防止批次中途、确认弹窗打开期间临时切换目标。
    return _cached_route()[1]


def default_endpoint():
    return _startup_route(config.DATA)


def _enabled_default():
    return load() == (default_endpoint(), True)


def _check_route():
    global _next_check
    if not _refreshing.acquire(blocking=False):
        return
    try:
        if not _enabled_default():
            return
        _next_check = time.monotonic() + 1800
        path = _route_file()
        if os.path.isfile(path) and 0 <= time.time() - os.path.getmtime(path) < 6 * 3600:
            _next_check = time.monotonic() + 6 * 3600 - (time.time() - os.path.getmtime(path))
            return
        data = json.loads(ks_request.fetch_route())
        revision, endpoint = _route(data)
        current, url = _cached_route()
        if revision < current or (revision == current and endpoint != url) or not _enabled_default():
            return
        os.makedirs(config.DATA, exist_ok=True)
        with fsutil.atomic_writer(path, binary=True, unique=True) as out:
            out.write(json.dumps(data).encode('utf8'))
        _next_check = time.monotonic() + 6 * 3600
    except Exception:  # noqa: BLE001 - 无网、证书失败、错误配置都继续使用原地址
        pass
    finally:
        _refreshing.release()


def _refresh_route():
    if time.monotonic() >= _next_check and not _refreshing.locked():
        threading.Thread(target=_check_route, daemon=True, name='ks-route').start()


@lru_cache(maxsize=1)
def _decode(blob):
    if not blob.startswith(secure_store.MAGIC) or len(blob) > 16384:
        return _EMPTY
    data = json.loads(secure_store.unprotect(blob))
    if (not isinstance(data, dict) or data.get('type') != 'ks-live-v1'
            or type(data.get('auto')) is not bool):
        return _EMPTY
    if data.get('builtin') is True:
        return None, data['auto']
    return ks_request.normalize_endpoint(data.get('endpoint')), data['auto']


def load() -> tuple[str, bool]:
    """读取本机单独保存的地址和授权。损坏、迁移或解密失败一律视为未开启。"""
    with _LOCK:
        try:
            with open(_path(), 'rb') as file:
                blob = file.read(16385)
        except FileNotFoundError:
            return default_endpoint(), True
        except OSError:
            return _EMPTY
        try:
            endpoint, enabled = _decode(blob)
            return default_endpoint() if endpoint is None else endpoint, enabled
        except Exception:  # noqa: BLE001 - 包括安卓 Keystore 错误，不能因此影响正常解析
            return _EMPTY


def save(endpoint: str, auto: bool) -> tuple[str, bool]:
    """调用方已取得对这个地址的明确选择。清除无需旧密钥，写入失败保留原设置。"""
    global _limited
    if type(auto) is not bool:
        raise ValueError('请确认是否开启自动补全。')
    if endpoint != '' or auto:
        endpoint = ks_request.normalize_endpoint(endpoint)
    with _LOCK:
        try:
            if endpoint:
                if not secure_store.available():
                    raise OSError
                data = {'type': 'ks-live-v1', 'endpoint': endpoint, 'auto': auto, 'builtin': endpoint == default_endpoint()}
                blob = secure_store.protect(json.dumps(data).encode('utf-8'))
                if not blob.startswith(secure_store.MAGIC):
                    raise OSError
            else:
                # 无记录表示新安装。显式清除保留停用标记，密钥失效时也能关闭。
                blob = b'off'
            os.makedirs(config.DATA, exist_ok=True)
            with fsutil.atomic_writer(_path(), binary=True, unique=True) as out:
                out.write(blob)
        except Exception:  # noqa: BLE001 - 不把文件路径、设备错误或地址带进提示
            raise ValueError('无法保存快手实况设置，原设置未变。') from None
        _decode.cache_clear()
        _limited = ('', 0.)
    return endpoint, auto


def automatic(info, original_url, endpoint, stopped=None):
    """endpoint 必须来自用户提交这批链接时的自动授权。返回结果、补入数量及仅供本次卡片显示的提示。"""
    global _limited
    unchanged = (info, 0, '')
    if (not endpoint or not isinstance(original_url, str) or not info or info.get('extractor_key') != 'KuaishouShare'
            or info.get('is_private') or info.get('availability') not in (None, '', 'public')
            or info.get('vd_ks_supplemented') or not any(
                not (p.get('live') or {}).get('url') for p in info.get('vd_gallery') or ())):
        return unchanged
    # 仅提交用户输入的公开作品。其他站点的跳转、个人主页和 URL 中的附加参数都不得发出。
    original = re.split(r'[?#]', original_url.strip(), maxsplit=1)[0].removesuffix('/')
    if not _SHARE.fullmatch(original):
        return unchanged
    if '/short-video/' in original and original.rsplit('/', 1)[1] not in (info.get('id'), info.get('vd_source_id')):
        return unchanged

    def revoked():
        return (stopped and stopped()) or load() != (endpoint, True)

    def cooling():
        limited, until = _limited
        return endpoint == limited and time.monotonic() < until

    limit_message = '接口请求过于频繁，请稍后再试。'

    def failed(message):
        if cooling():
            message = limit_message
        return unchanged if revoked() else (info, 0, '自动补全未成功。' + message)

    if revoked():
        return unchanged
    while not _SLOTS.acquire(timeout=0.15):
        if revoked():
            return unchanged
    try:
        share = ks_live.source_url(info, original)
        if endpoint == default_endpoint() and not revoked():
            _refresh_route()
        for attempt in range(2):
            if revoked():
                return unchanged
            if cooling():
                return failed(limit_message)
            try:
                result, added = ks_live.supplement(info, endpoint, share, stopped=lambda: revoked() or cooling())
                return unchanged if revoked() else (result, added, '')
            except ks_request.TransientError as exc:
                if attempt or revoked():
                    return failed(str(exc))
                # 仅重试短暂网络错误和明确的服务故障。排队或等待期间仍可撤回授权。
                for _ in range(10):
                    time.sleep(0.15)
                    if revoked():
                        return unchanged
    except ks_request.RateLimited as exc:
        if revoked():
            return unchanged
        with _LOCK:
            _limited = (endpoint, time.monotonic() + 60)
        return failed(str(exc))
    except ks_live.NoClips:
        return unchanged
    except ValueError as exc:
        return failed(str(exc))
    except Exception:  # noqa: BLE001 - 自动补全失败不能令原卡片解析失败
        return failed('请在卡片上手动重试。')
    finally:
        _SLOTS.release()
