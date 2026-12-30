"""内置浏览器：独立配置的 Edge / Chrome / Brave + Chrome DevTools 协议（CDP）。

不内嵌浏览器内核（QtWebEngine 会让安装包大 100 MB 以上），而是用电脑上已有的浏览器，
给它一个只属于本软件的配置目录（%APPDATA%\\VideoDownloader\\browser，见 profile_dir），通过 CDP 和它说话：
- 网站登录：在这个浏览器窗口里登录网站，再让浏览器把它自己解密好的 Cookie 交出来
  （新版 Chrome / Edge 的 Cookie 加了密，从外面读不出来；这样就绕开了）。
- 网页资源嗅探：页面真正播放视频时监听网络请求（见 sniffer.py）。

安全约束（调试端口能完全控制浏览器、读出所有 Cookie）：
1. 只用上面那个独立的配置目录，绝不在用户自己的浏览器配置上打开调试端口。
2. 端口用 0（系统随机分配），只监听 127.0.0.1；端口号从配置目录里的 DevToolsActivePort 文件读。
3. 连接时不带 Origin、不经过任何代理。
4. 用完立即关闭浏览器；浏览器进程在软件的 Job 里（proc_job.py），软件怎么退出它都会被结束。
"""
import logging
import json
import os
import re
import subprocess
import threading
import time

from .config import DATA

PROFILE_DIR = os.path.join(DATA, 'browser')
_OWNER = 'vd_browser.txt'           # 配置目录里记着它是哪个浏览器的
# 能用的浏览器（都是 Chromium 内核，开窗口、读 Cookie 的办法一样），排在前面的优先
_KNOWN = (('Edge', 'msedge.exe', r'Microsoft\Edge\Application\msedge.exe'),
          ('Chrome', 'chrome.exe', r'Google\Chrome\Application\chrome.exe'),
          ('Brave', 'brave.exe', r'BraveSoftware\Brave-Browser\Application\brave.exe'))
NAMES = tuple(k[0] for k in _KNOWN)
NOT_FOUND = '没有找到 Edge、Chrome 或 Brave 浏览器'
_BUSY = '内置浏览器没有启动成功（可能上一个还没完全关闭，请稍后再试）'


class BrowserError(RuntimeError):
    pass


# ---------------------------------------------------------------- 找浏览器
def _app_path(exe):
    """注册表 App Paths 里登记的安装位置"""
    try:
        import winreg
    except ImportError:
        return None
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}') as k:
                path = winreg.QueryValue(k, None)
            if path and os.path.isfile(path.strip('"')):
                return path.strip('"')
        except OSError:
            continue
    return None


_prefer = ''                # 设置 → 网络与登录 里选的浏览器（空 = 自动，按 _KNOWN 的顺序）


def prefer(name):
    global _prefer
    _prefer = name if name in NAMES else ''


def installed():
    """电脑上装了哪些：[(名字, 路径)]，优先的在前面。"""
    env = os.environ.get
    roots = [env('ProgramFiles(x86)'), env('ProgramFiles'), env('LOCALAPPDATA')]
    out = []
    for name, exe, rel in _KNOWN:
        path = _app_path(exe) or next((p for p in (os.path.join(r, rel) for r in roots if r) if os.path.isfile(p)), None)
        if path:
            out.append((name, path))
    return out


def find_browser(name=''):
    """要用的浏览器：返回 (路径, 名字)；一个都没有返回 (None, '')。
    name：指定用哪个；不指定用设置里选的。那个没装（卸载了）就用第一个装了的。"""
    have = installed()
    want = name or _prefer
    for n, path in have:
        if n == want:
            return path, n
    return (have[0][1], have[0][0]) if have else (None, '')


def available():
    return os.name == 'nt' and bool(find_browser()[0])


def owner():
    """PROFILE_DIR 这个目录是哪个浏览器的；还没用过返回空的。以前的版本没有记：自动挑的 Edge，没有 Edge 才是 Chrome。"""
    try:
        with open(os.path.join(PROFILE_DIR, _OWNER), encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        pass
    if not os.path.isdir(os.path.join(PROFILE_DIR, 'Default')):
        return ''
    return next((n for n, _ in installed() if n in ('Edge', 'Chrome')), 'Edge')


def profile_dir(name=''):
    """这个浏览器用的配置目录。每个浏览器一个：Cookie 是浏览器自己加密的，换一个浏览器打开同一个目录，
    里面的登录全都读不出来。第一个用的那个浏览器放在 browser（以前只有这一个目录），别的放在 browser-chrome 这样的目录。"""
    name = name or find_browser()[1]
    return PROFILE_DIR if owner() in ('', name) else f'{PROFILE_DIR}-{name.lower()}'


def used(name=''):
    """这个浏览器在我们的配置目录里用过没有（没用过就没有登录信息可读）。"""
    return os.path.isdir(os.path.join(profile_dir(name), 'Default'))


def _make_profile(name):
    path = profile_dir(name)
    os.makedirs(path, exist_ok=True)
    mark = os.path.join(path, _OWNER)
    if not os.path.exists(mark):
        try:
            with open(mark, 'w', encoding='utf-8') as f:
                f.write(name)
        except OSError:
            pass
    return path


def clean_env():
    """给浏览器用的环境变量：系统给本软件加的兼容性设置不传给它，不然 Edge 会自己重开一次"""
    return {k: v for k, v in os.environ.items() if k.upper() != '__COMPAT_LAYER'}


# ---------------------------------------------------------------- CDP 连接
class Cdp:
    """一条 CDP 连接（WebSocket 上的 JSON）：call() 发命令等结果，on() 订阅事件。事件回调在读线程里调用。"""

    def __init__(self, ws_url):
        from websockets.sync.client import connect
        kw = {'max_size': None, 'open_timeout': 10, 'ping_interval': None, 'compression': None}
        try:
            self.ws = connect(ws_url, proxy=None, **kw)        # 本机连接：不走系统代理
        except TypeError:                                       # 旧版 websockets 没有 proxy 参数
            self.ws = connect(ws_url, **kw)
        self._next = 0
        self._lock = threading.Lock()
        self._waiters = {}          # 命令编号 -> [事件, 结果]
        self._handlers = {}         # 事件名 -> [回调(params, session_id)]
        self.closed = False
        threading.Thread(target=self._read, daemon=True, name='cdp-read').start()

    def _read(self):
        try:
            for raw in self.ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if 'id' in msg:
                    w = self._waiters.get(msg['id'])
                    if w:
                        w[1] = msg
                        w[0].set()
                else:
                    for fn in list(self._handlers.get(msg.get('method'), ())):
                        try:
                            fn(msg.get('params') or {}, msg.get('sessionId'))
                        except Exception as fallback:  # noqa: BLE001 - 回调出错不能弄断读线程
                            logging.getLogger(__name__).info('处理浏览器事件失败：%s', type(fallback).__name__)
        except Exception as fallback:  # noqa: BLE001 - 浏览器关了
            logging.getLogger(__name__).info('浏览器连接已断开：%s', type(fallback).__name__)
        self.closed = True
        for w in list(self._waiters.values()):
            w[0].set()

    def call(self, method, params=None, session=None, timeout=15):
        if self.closed:
            raise BrowserError('浏览器已经关闭')
        with self._lock:
            self._next += 1
            cid = self._next
            waiter = [threading.Event(), None]
            self._waiters[cid] = waiter
            msg = {'id': cid, 'method': method, 'params': params or {}}
            if session:
                msg['sessionId'] = session
            try:
                self.ws.send(json.dumps(msg))
            except Exception as e:  # noqa: BLE001
                self._waiters.pop(cid, None)
                raise BrowserError(f'浏览器已经关闭（{e}）') from None
        ok = waiter[0].wait(timeout)
        self._waiters.pop(cid, None)
        res = waiter[1]
        if not ok or res is None:
            raise BrowserError('浏览器已经关闭' if self.closed else f'浏览器没有响应（{method}）')
        if 'error' in res:
            raise BrowserError(f'{method}: {res["error"].get("message")}')
        return res.get('result') or {}

    def on(self, method, fn):
        self._handlers.setdefault(method, []).append(fn)

    def off(self, method, fn):
        try:
            self._handlers.get(method, []).remove(fn)
        except ValueError:
            pass

    def close(self):
        self.closed = True
        try:
            self.ws.close()
        except Exception as fallback:  # noqa: BLE001
            logging.getLogger(__name__).info('关闭浏览器连接失败：%s', type(fallback).__name__)


# ---------------------------------------------------------------- 浏览器进程
class Browser:
    """一个用独立配置目录启动的浏览器进程 + 它的 CDP 连接。name：用哪个浏览器（不写用设置里选的）。
    profile：用别的配置目录（不写用登录的那个）；extra：另外加的启动参数。

    系统给 Edge 加了兼容性设置时（本软件自己的那份也会传给它），它会自己重开一次：最初那个进程（proc）马上退出，
    真的浏览器是另一个。所以启动、关闭都看配置目录有没有人在用，不看 proc 在不在（X-192）"""
    WAIT = 5            # 配置目录正被用着时，启动前最多等几秒
    proc, _folder = None, ''

    def __init__(self, headless=False, url='about:blank', name='', profile='', extra=()):
        exe, self.name = find_browser(name)
        if not exe:
            raise BrowserError(NOT_FOUND)
        if profile:
            os.makedirs(profile, exist_ok=True)
        else:
            profile = _make_profile(self.name)
        self._folder, self._port_file = profile, os.path.join(profile, 'DevToolsActivePort')
        if not self._free(self.WAIT):       # 不等的话，新开的只会把网址交给还没关完的那个就退出
            raise BrowserError(_BUSY)
        try:
            os.remove(self._port_file)      # 上次留下的端口号已经没用了
        except OSError:
            pass
        self.headless = headless
        args = [exe, f'--user-data-dir={profile}',
                '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1',     # 随机端口，只听本机
                '--no-first-run', '--no-default-browser-check', '--disable-background-mode']
        if headless:
            args += ['--headless=new', '--disable-gpu', '--mute-audio']
        if self.name == 'Edge':
            args.append('--edge-skip-compat-layer-relaunch')
        args += [*extra, url]
        # 这个进程在软件的 Job 里：软件退出（包括崩溃）时它跟着结束，不会留下开着调试端口的浏览器
        from .stdio import quiet_popen
        try:
            self.proc = quiet_popen(args, env=clean_env(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.cdp = Cdp(self._wait_ws())
        except Exception as fallback:
            logging.getLogger(__name__).info('内置浏览器没有启动成功：%s', type(fallback).__name__)
            self.kill()
            if isinstance(fallback, BrowserError):
                raise
            raise BrowserError('内置浏览器没有启动成功，请重试') from fallback      # 被安全软件拦着、连不上：用它的地方都只认 BrowserError

    def _wait_ws(self, timeout=20):
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            try:
                with open(self._port_file, encoding='utf-8') as f:
                    lines = f.read().split('\n')
                if len(lines) >= 2 and lines[0].strip().isdigit() and lines[1].strip():
                    return f'ws://127.0.0.1:{int(lines[0])}{lines[1].strip()}'
            except OSError:
                pass
            if self.proc.poll() is not None and time.monotonic() - t0 > 8 and not self._in_use():
                raise BrowserError(_BUSY)       # 进程退出了，也没有重开
            time.sleep(0.1)
        raise BrowserError('内置浏览器启动超时')

    def _in_use(self):
        """有没有浏览器在用这个配置目录：开着时里面有一个删不掉的 lockfile，完全退出了才没有"""
        try:
            os.remove(os.path.join(self._folder, 'lockfile'))
        except FileNotFoundError:
            return False
        except OSError:
            return True
        return False

    def _free(self, wait):
        """等到没有浏览器在用这个配置目录。等到了返回 True"""
        end = time.monotonic() + wait
        while self._in_use():
            if time.monotonic() >= end:
                return False
            time.sleep(.05)
        return True

    @property
    def alive(self):
        return not self.cdp.closed

    def cookies(self):
        """浏览器里的全部 Cookie（已经由浏览器自己解密）：[{name, value, domain, path, expires, secure, httpOnly…}]"""
        return self.cdp.call('Storage.getCookies').get('cookies') or []

    def open_tab(self, url):
        """打开一个新标签页并切到前面，返回 targetId。"""
        tid = self.cdp.call('Target.createTarget', {'url': url}).get('targetId')
        try:
            self.cdp.call('Target.activateTarget', {'targetId': tid})
        except BrowserError:
            pass
        return tid

    def pages(self):
        infos = self.cdp.call('Target.getTargets').get('targetInfos') or []
        return [t for t in infos if t.get('type') == 'page']

    def close(self, wait=4):
        """正常关闭（让浏览器把 Cookie 写回磁盘）；关不掉就强制结束。"""
        try:
            if not self.cdp.closed:
                self.cdp.call('Browser.close', timeout=3)
        except BrowserError:
            pass
        end = time.monotonic() + wait
        self._free(wait)
        try:
            self.proc.wait(timeout=max(0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
        self.kill()

    def kill(self):
        try:
            self.cdp.close()
        except AttributeError:
            pass
        if self.proc and self.proc.poll() is None:
            # 浏览器是多进程的：连它启动的子进程一起结束
            _kill_pid(self.proc.pid, force=True)
        if self._folder and not self._free(.5):         # 自己重开过的：最初那个早就退出了，真的那个还在。当场去认，不能照以前记的进程号去结束
            pid = next((p for p, main in profile_processes(self._folder) if main), 0)
            if pid:
                _kill_pid(pid, force=True)
                self._free(3)
        if self.proc:
            self.proc.poll()        # taskkill 在外部结束进程，收回启动进程的退出状态
        try:
            os.remove(self._port_file)
        except OSError:
            pass


# ---------------------------------------------------------------- 登录用的普通窗口（不带调试端口）
# 带着调试端口（CDP）启动的浏览器会被谷歌、X、TikTok 认成「被程序控制的浏览器」，拒绝登录
# （「此浏览器或应用可能不安全」）。所以登录时用最普通的方式打开浏览器：只指定软件自己的配置目录。
# 这样打开的浏览器会锁住自己的 Cookie 数据库，开着的时候读不了：等用户登录好、关掉窗口（或者点「完成」由软件替他关），
# 再像平时刷新登录那样在后台无界面地启动一下、通过调试端口读出 Cookie（那时没有网页要打开，不影响登录）。
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _kill_pid(pid, force=False):
    """结束浏览器进程。force=False：像点 × 一样正常关闭；True：强制结束，连它启动的子进程一起。"""
    cmd = ['taskkill', '/F', '/T', '/PID', str(pid)] if force else ['taskkill', '/PID', str(pid)]
    subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)


def profile_processes(folder=''):
    """用我们的配置目录（profile_dir，几个浏览器的开头都一样）运行着的浏览器进程：[(进程号, 是不是主进程)]。
    后台打开网页用的（webpage.py，browser-page-…）不算：它没有窗口，自己会关。
    folder：只要正好用这个目录、带着调试端口的主进程，登录用的普通窗口不算。引号不看：自己重开出来的把它写在等号后面。"""
    needle = (folder or PROFILE_DIR).replace("'", "''")
    names = ' OR '.join(f"Name='{k[1]}'" for k in _KNOWN)
    mine = (f"($_.CommandLine.Replace('\"', '') + ' ').Contains('--user-data-dir={needle} ') -and "
            "$_.CommandLine -notmatch '--type=' -and $_.CommandLine.Contains('--remote-debugging-port')") if folder else \
        f"$_.CommandLine.Contains('{needle}') -and -not $_.CommandLine.Contains('{needle}-page-')"
    ps = (f"Get-CimInstance Win32_Process -Filter \"{names}\" | "
          f"Where-Object {{ $_.CommandLine -and {mine} }} | "
          "ForEach-Object { '{0} {1}' -f $_.ProcessId, ($(if ($_.CommandLine -match '--type=') { 0 } else { 1 })) }")
    try:
        out = subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True,
                             timeout=20, creationflags=_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.split('\n'):
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit():
            rows.append((int(parts[0]), parts[1] == '1'))
    return rows


def proxy_arg(proxy):
    """软件里填的代理 → 浏览器认的写法。带着账号密码的给不了：命令行里别的程序都看得见，浏览器也不认。返回空的"""
    proxy = (proxy or '').strip()
    return '' if '@' in proxy else re.sub(r'(?i)^socks5h(?=://)', 'socks5', proxy)


def open_plain(url, name='', app=False, proxy=''):
    """用普通方式（没有调试端口、没有自动化标记）在软件自己的配置里打开一个浏览器窗口。
    app：只有这一个网页，没有地址栏和标签页，看着像软件自己的窗口；窗口标题就是网页的标题（见 plain_titles）。
    proxy：走这个代理（见 proxy_arg），不写就用电脑自己的网络"""
    exe, name = find_browser(name)
    if not exe:
        raise BrowserError(NOT_FOUND)
    close_window()                      # 一个配置目录同一时间只能有一个浏览器：先关掉嗅探 / 刷新开着的
    if profile_processes():
        close_plain()
    from .stdio import quiet_popen
    quiet_popen([exe, f'--user-data-dir={_make_profile(name)}', '--no-first-run', '--no-default-browser-check',
                 '--disable-background-mode', *(['--proxy-server=' + proxy] if proxy else []),
                 *(['--window-size=1000,760', '--app=' + url] if app else [url])])


def plain_open():
    """登录用的浏览器窗口还开着吗。"""
    return any(main for _pid, main in profile_processes())


def _titles(pids):
    """这几个进程看得见的窗口的标题"""
    import ctypes
    from ctypes import wintypes
    user32, out = ctypes.WinDLL('user32'), []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(hwnd, _):
        pid, text = wintypes.DWORD(), ctypes.create_unicode_buffer(300)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd) and user32.GetWindowTextW(hwnd, text, len(text)):
            out.append(text.value)
        return True
    user32.EnumWindows(look, 0)
    return out


def plain_titles(pids=()):
    """open_plain 打开的窗口现在的标题 → (标题, 是哪几个进程)。进程下一次原样传进来，不用再找一遍（找一遍要半秒多）。
    只有进程、没有标题：还没有画出来，或者正在关；都没有：关掉了"""
    titles = _titles(pids) if pids else []
    if not titles:
        pids = [pid for pid, main in profile_processes() if main]
        titles = _titles(pids)
    return titles, pids


def close_plain(timeout=10):
    """关掉登录用的浏览器：先像点窗口的 × 一样正常关闭（这样 Cookie 会写回磁盘），关不掉再强制结束。"""
    procs = profile_processes()
    for pid, main in procs:
        if main:
            _kill_pid(pid)
    t0 = time.monotonic()
    while procs and time.monotonic() - t0 < timeout:
        time.sleep(0.5)
        procs = profile_processes()
    for pid, _main in procs:
        _kill_pid(pid, force=True)
    if procs:
        time.sleep(1)


# ---------------------------------------------------------------- 全局只有一个（同一个配置目录不能同时开两个浏览器）
_lock = threading.RLock()
_window = None          # 用户看得见的那个浏览器窗口（登录 / 嗅探时开着）


def window(url='about:blank', name=''):
    """打开（或者复用已经开着的）浏览器窗口，在新标签页里打开 url。返回 (Browser, targetId)。
    name：用哪个浏览器（不写用设置里选的）；开着的是别的浏览器时先关掉它。"""
    global _window
    with _lock:
        if _window is not None and _window.alive:
            if _window.name == find_browser(name)[1]:
                return _window, _window.open_tab(url)
            _window.close()
        elif _window is not None:
            _window.kill()
        _window = Browser(headless=False, url=url, name=name)
        pages = _window.pages()
        return _window, (pages[0]['targetId'] if pages else None)


def current_window():
    with _lock:
        return _window if _window is not None and _window.alive else None


def close_window():
    """用完关闭浏览器窗口。"""
    global _window
    with _lock:
        b, _window = _window, None
    if b is not None:
        b.close()


def read_cookies(name=''):
    """读出内置浏览器里的全部 Cookie：窗口正开着就直接问它；没开就在后台无界面地启动一下，读完立即退出。
    name：读哪个浏览器的（不写是设置里选的那个）；它已经卸载了、或者从来没用它登录过，返回空的。"""
    with _lock:
        have = find_browser(name)[1]
        if name and have != name:
            return []
        b = current_window()
        if b is not None and b.name == have:
            return b.cookies()
        if not used(have):
            return []
        for attempt in (1, 2):
            try:
                b = Browser(headless=True, name=have)
                break
            except BrowserError:
                if attempt == 2:
                    raise
                time.sleep(1.5)         # 窗口刚关、配置目录的锁还没放开：等一下再试
        try:
            return b.cookies()
        finally:
            b.close(wait=3)


def shutdown(plain=False):
    """软件退出时调用。plain：登录用的普通窗口也关掉（正在登录时退出软件）。"""
    global _window
    with _lock:
        b, _window = _window, None
    if b is not None:
        try:
            b.close(wait=2)
        except Exception as fallback:  # noqa: BLE001
            logging.getLogger(__name__).info('退出时关闭内置浏览器失败：%s', type(fallback).__name__)
            b.kill()
    if plain:
        close_plain(timeout=4)
