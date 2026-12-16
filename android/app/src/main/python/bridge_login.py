"""网站登录与状态。"""
import json
import os
import re
import time

from app import login_check as _sites


# ---------------------------------------------------------------- B站登录（App 内网页登录后，把 cookies 交给这里）

def save_bilibili_cookies(cookie_header):
    """cookie_header：WebView 里 CookieManager.getCookie() 得到的 'a=1; b=2' 字符串。返回 bili_status()。"""
    from app import bilibili
    pairs = [p.split('=', 1) for p in cookie_header.split(';') if '=' in p]
    if not any(k.strip() == 'SESSDATA' for k, _ in pairs):
        return json.dumps({'logged_in': False, 'error': '没有拿到登录信息，请确认已经登录成功'}, ensure_ascii=False)
    expires = int(time.time()) + 180 * 86400       # WebView 不提供过期时间：按半年记，真正失效时会提示重新登录
    bilibili.save_cookies([bilibili._make_cookie(k.strip(), v.strip(), expires) for k, v in pairs])
    bilibili._save_meta({'login_type': 'webview', 'login_time': time.time()})
    return bili_status()


def bili_status():
    """{logged_in, name, vip, vip_label} 或 {logged_in: false, expired?}"""
    from app import bilibili
    if not bilibili.is_logged_in():
        return json.dumps({'logged_in': False}, ensure_ascii=False)
    try:
        info = bilibili.account_info()
    except Exception as e:  # noqa: BLE001 - 网络问题时先当作已登录
        return json.dumps({'logged_in': True, 'offline': True, 'error': str(e)[:100]}, ensure_ascii=False)
    if not info:
        return json.dumps({'logged_in': False, 'expired': True}, ensure_ascii=False)
    return json.dumps({'logged_in': True, **info}, ensure_ascii=False)


def bili_logout():
    from app import bilibili
    bilibili.logout()
    return bili_status()


# ---------------------------------------------------------------- B站扫码登录（长效登录：电视端扫码，约 180 天）
# 手机无法扫自己屏幕上的码：二维码可以保存到相册，再用 B站 App「扫一扫 → 相册」识别。


def qr_start(out_png):
    """生成新的登录二维码，图片写到 out_png。"""
    import segno
    from app import bilibili
    bridge._qr_login = bilibili.TvQrLogin()
    try:
        url = bridge._qr_login.generate()
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': f'获取二维码失败：{e}'}, ensure_ascii=False)
    segno.make(url, error='m').save(out_png, scale=12, border=4, dark='#1e1b4b')
    return json.dumps({'ok': True}, ensure_ascii=False)


def qr_poll():
    """{status: waiting / scanned / expired / success / error, ...账号信息}"""
    if bridge._qr_login is None:
        return json.dumps({'status': 'error', 'msg': '还没有生成二维码'}, ensure_ascii=False)
    try:
        status, msg = bridge._qr_login.poll()
    except Exception as e:  # noqa: BLE001 - 网络抖动：下次再查
        return json.dumps({'status': 'error', 'msg': str(e)[:100]}, ensure_ascii=False)
    res = {'status': status, 'msg': msg}
    if status == 'success':
        res.update(json.loads(bili_status()))
    return json.dumps(res, ensure_ascii=False)


# ---------------------------------------------------------------- 网站登录信息（导入电脑浏览器导出的 cookies.txt）
# 很多网站在 App 里没法直接登录（谷歌禁止内嵌网页登录，TikTok 等需要验证码），
# 所以在电脑浏览器登录后用扩展导出 cookies，再导入到手机。每个网站存一个文件：cookies/<网站>.txt，
# 解析核心会自动读取 cookies 文件夹里的所有文件（和电脑版同一机制）。

_YT_DOMAINS = ('youtube.com', 'google.com')
_YT_LOGIN_NAMES = {'SID', 'SAPISID', 'LOGIN_INFO', '__Secure-1PSID', '__Secure-3PSID', '__Secure-1PAPISID',
                   '__Secure-3PAPISID'}
# 这些域名只是登录的「附属」（YouTube 的登录 cookie 在 google.com 上），不单独算一个网站
_AUX_DOMAINS = {'google.com', 'gstatic.com', 'googleusercontent.com'}
_SITE_NAMES = {key: site[0] for key, site in _sites.SITES.items()}
_SITE_NAMES.update({'twitter.com': 'X', 'kuaishou.com': '快手'})


def _site_of(domain):
    return _sites.host_key(domain)


def _site_label(site):
    return _SITE_NAMES.get(site, site)


def _cookie_files():
    """已保存登录信息的网站（cookies/<网站>.bin，加密保存）。旧版本留下的明文 .txt 在这里顺便加密掉。"""
    bridge._core._encrypt_plain_cookies()
    return bridge._core.cookie_file_names()


def _cookie_path(name):
    return os.path.join(bridge._core.COOKIE_DIR, name + '.bin')


def _yt_cookie_count():
    """有没有导入过 YouTube 登录信息（报错提示用）"""
    names = _cookie_files()
    return 1 if 'youtube.com' in names or 'youtube' in names else 0


def _login_saved(key):
    return bridge._core.login_saved(key) or key == 'youtube.com' and bool(_yt_cookie_count())


def _print(_level, text):
    print(text)             # 进系统日志（只在手机本地）


def logins_check(force=False):
    """每个保存过登录信息的网站，登录还有没有效（带着登录信息去问网站，见 login_check.py）→ {文件名: {state, text}}"""
    from app import login_check
    key_of = {n: login_check.key_of(f'https://{"youtube.com" if n == "youtube" else n}/') for n in _cookie_files()}
    if not key_of:
        return '{}'
    res = {r.key: r for r in login_check.check_all(list(dict.fromkeys(key_of.values())), bridge._settings(), _login_saved, bool(force), bridge._print)}
    return json.dumps({n: {'state': res[k].state, 'text': res[k].text} for n, k in key_of.items() if k in res}, ensure_ascii=False)


def login_test(site):
    """刚登录完 / 刚导入一个网站：登录成功没有 → {state, text, offline}"""
    from app import login_check
    r = login_check.check(login_check.key_of(f'https://{site}/'), bridge._settings(), True, True, bridge._print)
    return json.dumps({'state': r.state, 'text': r.text, 'offline': r.offline, 'detail': r.detail}, ensure_ascii=False)


def _save_site(site, cookies):
    """旧版按最后两段域名存放。先确认新文件写好，再只移除旧文件里同一站的记录。"""
    from app import secure_store
    secure_store.save_cookies(_cookie_path(site), cookies)
    old_names = {alias for alias, target in _sites.ALIASES.items() if target == site}
    if site.count('.') > 1:
        old_names.add('.'.join(site.split('.')[-2:]))
    for name in old_names - {site}:
        if not re.fullmatch(r'[\w.-]+', name):
            continue
        path = _cookie_path(name)
        old = secure_store.load_cookies(path)
        keep = [c for c in old if _site_of(c.domain) != site]
        if len(keep) != len(old):
            secure_store.save_cookies(path, keep)


def cookies_import(src_path):
    """导入用户选的 cookies 文件（任意网站）。返回 cookies_status()（含 imported：这次导入的网站）或 {error}"""
    import collections
    from app import secure_store
    try:
        with open(src_path, 'rb') as fp:
            cookies = secure_store.parse_cookies(fp.read().decode('utf-8-sig', 'replace'))
    except Exception:  # noqa: BLE001
        return json.dumps({'error': '这不是有效的 cookies 文件：请用浏览器扩展「Get cookies.txt LOCALLY」导出'},
                          ensure_ascii=False)
    if not cookies:
        return json.dumps({'error': '文件里没有 cookies：请在要下载的网站页面上点扩展导出'}, ensure_ascii=False)
    by_site = collections.defaultdict(list)
    for c in cookies:
        by_site[_site_of(c.domain)].append(c)
    # 附属域名（google.com）归到 YouTube；文件里只有附属域名时也按 YouTube 处理
    aux = [c for site in list(by_site) if site in _AUX_DOMAINS for c in by_site.pop(site)]
    if aux:
        by_site['youtube.com'].extend(aux)
    # 认得的网站、却没有「已登录」的那条 Cookie：是没登录就导出的，存下来没有用，还会盖掉原来好的登录信息
    from app import login_check
    logins = [k for k, _ in login_check.sites_in(cookies)]
    key_of = {site: login_check.key_of(f'https://{site}/') for site in by_site}
    empty = [site for site in by_site if key_of[site] in login_check.SITES and key_of[site] not in logins]
    for site in empty:
        by_site.pop(site)
    if not by_site:
        name = '、'.join(dict.fromkeys(login_check.name_of(key_of[s]) for s in empty))
        return json.dumps({'error': f'没有导入：文件里没有 {name} 的登录信息，多半是没登录就导出了。先在电脑浏览器里登录 {name}，再导出一次'},
                          ensure_ascii=False)
    for site, items in by_site.items():
        _save_site(site, items)
    if 'youtube.com' in by_site:                                   # 旧版本只存 YouTube 的文件名
        secure_store.remove(_cookie_path('youtube'))
        secure_store.forget(_cookie_path('youtube'))
    res = json.loads(cookies_status())
    res['imported'] = [_site_label(s) for s in sorted(by_site, key=lambda x: -len(by_site[x]))]
    return json.dumps(res, ensure_ascii=False)


def site_cookies_save(site, cookies_json):
    """App 里网页登录后保存这个网站的 Cookie。site：主域名（如 tiktok.com）；
    cookies_json：{域名: {名字: 值}}（WebView 的 CookieManager 只给名字和值）。返回 cookies_status() 或 {error}。"""
    import http.cookiejar
    try:
        by_domain = json.loads(cookies_json)
    except ValueError:
        return json.dumps({'error': '登录信息格式不对'}, ensure_ascii=False)
    expires = int(time.time()) + 180 * 86400        # 不知道真正的过期时间：按半年记，失效时解析会提示重新登录
    cookies = []
    for domain, pairs in by_domain.items():
        d = '.' + domain.lstrip('.')
        for name, value in (pairs or {}).items():
            cookies.append(http.cookiejar.Cookie(0, name, value, None, False, d, True, True, '/', True, True, expires,
                                                 False, None, None, {}))
    if not cookies:
        return json.dumps({'error': '没有拿到登录信息，请确认已经登录成功'}, ensure_ascii=False)
    site = re.sub(r'[^\w.-]+', '_', site)[:80] or 'site'
    _save_site(site, cookies)
    return cookies_status()


def _login_expires(site, jar):
    """这个登录什么时候过期（秒，0 = 看不出来）。只看表示「已登录」的那几个 Cookie：网站还会放半小时就过期的统计、防刷 Cookie，
    以前按最早过期的那个算，登录明明有效，设置里也写「已过期」（小红书，用户 2026-12-12 发现）。
    不认识的网站不知道看哪个（登录可能存在没写期限的 Cookie 里）：别的全部过期一个月了才算"""
    from app import login_check
    key = login_check.key_of(f'https://{site}/')            # twitter.com 就是 x.com
    names = _YT_LOGIN_NAMES if key == 'youtube.com' else login_check.SITES[key][2] if key in login_check.SITES else None
    pick = min if key == 'youtube.com' else max
    end = pick((c.expires for c in jar if (c.expires or 0) > 0 and (names is None or c.name in names)), default=0)
    return end + 30 * 86400 if end and names is None else end


def cookies_status():
    """{sites: [{site, name, count, age_days, expires}]}；expires：登录什么时候过期（秒，0 表示看不出来）"""
    from app import secure_store
    sites = []
    for name in _cookie_files():
        path = _cookie_path(name)
        site = 'youtube.com' if name == 'youtube' else name
        jar = secure_store.load_cookies(path)
        if not jar:
            continue
        try:
            age = int((time.time() - os.path.getmtime(path)) // 86400)
        except OSError:
            age = 0
        sites.append({'site': name, 'name': _site_label(site), 'count': len(jar), 'age_days': age,
                      'expires': _login_expires(site, jar)})
    return json.dumps({'sites': sites}, ensure_ascii=False)


def cookies_clear(site=''):
    """清除某个网站的登录信息（site 为空：全部清除）"""
    from app import secure_store
    for name in _cookie_files():
        if site and name != site:
            continue
        secure_store.remove(_cookie_path(name))
        secure_store.forget(_cookie_path(name))
    return cookies_status()


# 定义完成后再取共享入口，单独导入本模块也不会拿到一半的定义。
import android_bridge as bridge  # noqa: E402
