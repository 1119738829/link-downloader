"""仅经用户本机操作授权。每次解析只在内存解开当前站点的登录，不调用桌面版的迁移和续期逻辑。"""
import contextlib
import http.cookiejar
import json
import msvcrt
import os
import re
import stat
import time
from pathlib import Path

from app import login_check, secure_store

from .runtime import Problem, check_local
from .site_session import PORTALS
from .tiktok_media import NAME as PLAYBACK_NAME
from .workspace import MANIFEST, current, replace

LIMIT = 256 * 1024
MAGIC = b'LDA1'
BAD_EXPORT = '请在本机选择单个网站的 Netscape 格式 cookies.txt。不要发到聊天或放入下载对话目录。'
STALE = '没有找到此站点未过期的登录记录。请确认登录后重新导出该网站的文件。'
BROKEN = '无法安全读取本地登录设置。可停用登录后重新设置。'
DOMAIN_SITE = {domain: site for site, domains in PORTALS.items() for domain in domains}


def parse_rows(raw, site=None):
    """只接受窄范围的 Netscape 数据。不放宽域、路径、有效期或 Secure 标记。"""
    if not raw or len(raw) > LIMIT:
        raise Problem('login_file', BAD_EXPORT)
    try:
        lines = raw.decode('utf-8-sig').split('\n')
    except UnicodeError:
        raise Problem('login_file', BAD_EXPORT) from None
    rows = {}
    other = False
    for line in lines:
        line = line.removesuffix('\r')
        http_only = line.startswith('#HttpOnly_')
        if not line.strip() or (line.startswith('#') and not http_only):
            continue
        fields = line.removeprefix('#HttpOnly_').split('\t')
        if len(fields) != 7:
            raise Problem('login_file', BAD_EXPORT)
        domain, include, path, secure, expires, name, value = fields
        domain = domain.lower()
        owner = DOMAIN_SITE.get(domain.removeprefix('.'))
        if not owner or (site and owner != site):
            other = True
            continue
        # 部分浏览器导出匿名的无名记录。绝不把它的值当作请求头字段，也不影响其他有效记录。
        # 短期播放标记只属于签发它的那一次作品请求。绝不从导出文件或原软件导入。
        if not name or owner == 'TikTok' and name == PLAYBACK_NAME:
            continue
        if (include not in ('TRUE', 'FALSE') or secure not in ('TRUE', 'FALSE')
                or domain.startswith('.') and include != 'TRUE'
                or not re.fullmatch(r'/[\x21-\x7e]{0,1023}', path)
                or not re.fullmatch(r'[0-9]{0,11}', expires)
                or not re.fullmatch(r"[!#$%&'*+\-.^_\x60|~0-9A-Za-z]{1,256}", name)
                or not re.fullmatch(r'[\x21-\x3a\x3c-\x7e]{0,8192}', value)
                or name.startswith(('__Host-', '__Secure-')) and secure != 'TRUE'
                or name.startswith('__Host-') and (include != 'FALSE' or path != '/')):
            raise Problem('login_file', BAD_EXPORT)
        expiry = int(expires or '0') or None
        if not value or expiry and expiry <= time.time():
            continue
        if include == 'TRUE' and not domain.startswith('.'):
            domain = '.' + domain
        key = (domain, path, name)
        if key in rows or len(rows) >= 256:
            raise Problem('login_file', BAD_EXPORT)
        rows[key] = http.cookiejar.Cookie(
            0, name, value, None, False, domain, include == 'TRUE', domain.startswith('.'),
            path, True, secure == 'TRUE', expiry, expiry is None, None, None,
            {'HttpOnly': None} if http_only else {})
    owners = {DOMAIN_SITE[d.removeprefix('.')] for d, _, _ in rows}
    if not site and (other or len(owners) > 1):
        raise Problem('login_scope', '请只导出一个支持的网站，不要使用全浏览器或多站点文件。')
    if not owners:
        raise Problem('login_expired', STALE)
    owner = owners.pop()
    primary = PORTALS[owner][0]
    cookies = list(rows.values())
    # 网站决定登录是否有效。只检查已有识别规则的必要标记，避免把纯访客文件报作已登录。
    if primary in login_check.SITES and not login_check.login_cookies(primary, cookies):
        raise Problem('login_expired', STALE)
    if sum(len(c.name) + len(c.value) + 3 for c in cookies) > 32768:
        raise Problem('login_file', BAD_EXPORT)
    return owner, cookies


def read_regular(path, limit):
    check_local(path)
    if not stat.S_ISREG(path.stat().st_mode):
        raise Problem('login_file', BAD_EXPORT)
    with path.open('rb') as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise Problem('login_file', BAD_EXPORT)
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise Problem('login_file', BAD_EXPORT)
    return raw


def read_export(path):
    if (path.suffix.lower() != '.txt' or any(':' in part for part in path.parts[1:])
            or any(part.endswith((' ', '.')) for part in path.parts[1:]) or os.path.isreserved(path)):
        raise Problem('login_file', BAD_EXPORT)
    check_local(path)
    if any((folder / MANIFEST).exists() or (folder / '.mcp.json').exists() for folder in path.parents):
        raise Problem('login_file', BAD_EXPORT)
    return parse_rows(read_regular(path, LIMIT))


def prepare_import(source):
    sources = source if isinstance(source, (list, tuple)) else (source,)
    if not sources or len(sources) > len(PORTALS) or not all(sources):
        raise Problem('login_file', BAD_EXPORT)
    batch = {}
    for number, item in enumerate(sources, 1):
        try:
            site, cookies = read_export(Path(item))
        except (Problem, OSError, ValueError) as exc:
            detail = str(exc) if isinstance(exc, Problem) else BAD_EXPORT
            code = exc.code if isinstance(exc, Problem) else 'login_file'
            raise Problem(code, f'第 {number} 个文件未导入。{detail}本次未更改任何登录。') from None
        if site in batch:
            raise Problem('login_duplicate', f'选中了多个 {site} 文件。请为每个网站选一份，本次未更改任何登录。')
        # 每站独立加密。不保存源路径，整个批次成功后才会一次替换。
        batch[site] = crypt(secure_store.dump_cookies(cookies).encode(), True).hex()
    return batch


def crypt(data, protect):
    if os.name != 'nt':
        raise Problem('platform', '本地登录需要 Windows 用户加密保护。')
    return secure_store.dpapi(data, protect)


def state_path(runtime):
    return check_local(runtime.home / 'private' / 'login.bin')


def settings(data):
    if data is None:
        return {'desktop': '', 'imports': {}}
    try:
        if not data.startswith(MAGIC):
            raise ValueError
        state = json.loads(crypt(data[len(MAGIC):], False))
        if (not isinstance(state, dict) or not isinstance(state.get('desktop'), str)
                or not isinstance(state.get('imports'), dict)
                or any(k not in PORTALS or not isinstance(v, str) for k, v in state['imports'].items())):
            raise ValueError
        return state
    except (ValueError, OSError, TypeError):
        raise Problem('login_settings', BROKEN) from None


@contextlib.contextmanager
def writer(folder):
    check_local(folder).mkdir(parents=True, exist_ok=True)
    with check_local(folder / 'login.lock').open('a+b') as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Problem('login_busy', '另一个本机登录操作正在进行，请稍后重试。') from None
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def change(runtime, action, *, source=None):
    """只有本机管理入口可以调用。替换前解析和加密完整成功，失败保留上一份。"""
    path = state_path(runtime)
    with writer(path.parent):
        old = current(path)
        if action == 'login-off':
            replace(path, old, None)
            return '已停用登录并清除助手导入的副本。原软件、浏览器和原文件保持不变。'
        state = settings(old)
        if action == 'login-share':
            root = check_local(Path(os.environ.get('APPDATA', '')) / 'VideoDownloader')
            if root.is_relative_to(runtime.home) or not root.is_dir():
                raise Problem('login_app', '本机未找到原软件的数据目录。可以单独导入网站登录文件。')
            state['desktop'] = str(root)
            message = '已开启只读复用。下次解析时读取对应网站的登录。单独导入的同站文件优先。'
        elif action == 'login-import':
            batch = prepare_import(source)
            state['imports'].update(batch)
            sites = '、'.join(batch)
            message = f'已加密导入 {sites} 的记录。下次解析生效，登录有效性由网站决定。原文件未删除。'
        elif action == 'login-status':
            share = '已开启' if state['desktop'] else '已关闭'
            sites = '、'.join(sorted(state['imports'])) or '无'
            return f'原软件只读复用{share}。独立导入的网站为 {sites}。不联网检查账号。'
        else:
            raise Problem('login_action', '不支持的本地操作。')
        blob = MAGIC + crypt(json.dumps(state, separators=(',', ':')).encode(), True)
        if len(blob) > 1024 * 1024:
            raise Problem('login_size', '本地登录文件过大，未更改设置。请只导入必要的站点记录。')
        replace(path, old, blob)
        return message


def site_login(runtime, site):
    """不扫描文件夹、不找浏览器、不读取登录续期数据、不回写。无授权时连原目录都不访问。"""
    try:
        state = settings(current(state_path(runtime)))
        if site in state['imports']:
            data = crypt(bytes.fromhex(state['imports'][site]), False)
            return parse_rows(data, site)[1]
        if not state['desktop']:
            return []
        root = check_local(Path(state['desktop']))
        if root.name != 'VideoDownloader':
            raise Problem('login_settings', BROKEN)
        path = root / 'cookies' / f'site_{PORTALS[site][0]}.bin'
        if site == '哔哩哔哩' and check_local(root / 'bilibili.bin').exists():
            path = root / 'bilibili.bin'
        if not check_local(path).exists():
            return []
        data = read_regular(path, LIMIT + 4096)
        if not data.startswith(secure_store.MAGIC):
            raise Problem('login_settings', BROKEN)
        return parse_rows(crypt(data[len(secure_store.MAGIC):], False), site)[1]
    except (OSError, TypeError, ValueError):
        raise Problem('login_settings', BROKEN) from None
