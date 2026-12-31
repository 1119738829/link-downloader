"""网站登录的界面：用普通的浏览器窗口打开网站的登录页，用户登录好后关掉窗口（或者点「完成」），
软件读出 Cookie 加密保存。网站要人机验证时也是这样，把那个网页打开给用户自己点（VerifyDialog）。
浏览器相关的操作都在后台线程里做，界面不等它。"""
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QLabel

from . import browser, core, explain, human_check, login_check, site_login, ui


_turn = threading.Lock()        # 打开、关掉浏览器窗口，一次只做一件：几个对话框用的是同一个配置目录
_shown = [None]                 # 现在那个窗口是哪个对话框打开的


class _Signals(QObject):
    opened = Signal(str)            # 浏览器打开了（参数是错误信息，空 = 成功）
    polled = Signal(object)         # 登录窗口还开着吗；验证的：窗口现在的标题、浏览器还在不在
    say = Signal(str)               # 做到哪一步了
    saved = Signal(int, bool, str)  # (保存了多少条 Cookie, 有没有「已登录」标志, 错误信息)


class LoginDialog(ui.Dialog):
    """exec() 返回 'ok'（已保存登录信息）/ 'none'（没有检测到登录）/ None（取消）。

    浏览器用最普通的方式打开（不带调试端口），网站看到的就是一个正常的浏览器，谷歌、X、TikTok 都能登录。
    这样打开的浏览器开着时读不了它的 Cookie，所以：用户登录好后关掉浏览器窗口（或者点「完成」，由软件替他正常关闭），
    软件再在后台无界面地读出 Cookie、加密保存，然后问一下网站认不认（login_check.py）：结果在 self.login 里。"""
    scrim_closes = False        # 登录到一半，不小心点到对话框外面不要取消
    TITLE, NOTE = '登录 {}', '登录信息加密保存在本机。'
    WAIT, READ = '等待登录…（登录好以后关掉浏览器窗口，或者点「完成」）', '正在关闭浏览器、读取登录信息…'
    LATER = 4000                # 浏览器刚启动时进程还在交接，等一下再开始看它在不在
    EVERY = 2000

    def __init__(self, host, site, settings, using=''):
        self.browser = browser.find_browser(using)[1]        # 不写用设置里选的；从打开窗口到读登录信息都用它
        name = self.browser or '浏览器'
        super().__init__(host, self.TITLE.format(site.name), width=500)
        self.site, self.settings, self.login = site, settings, None
        self._explain(site, name)
        self.status = QLabel('正在打开浏览器…')
        self.status.setObjectName('dialogSub')
        self.status.setWordWrap(True)
        self.body.addSpacing(6)
        self.body.addWidget(self.status)
        note = QLabel(f'这个 {name} 窗口用的是本软件自己的配置，和你平时用的浏览器互不影响。{self.NOTE}{self._others()}')
        note.setObjectName('dialogSub')
        note.setWordWrap(True)
        self.body.addWidget(note)
        self.cancel_btn = self.add_button('取消')
        self.done_btn = self.add_button('完成', 'done', 'primary')
        self.done_btn.clicked.disconnect()
        self.done_btn.clicked.connect(self._done)
        self.cancel_btn.clicked.disconnect()
        self.cancel_btn.clicked.connect(self._cancel)
        self.done_btn.setEnabled(False)
        self.sig = _Signals()
        self.sig.opened.connect(self._on_opened)
        self.sig.polled.connect(self._on_polled)
        self.sig.say.connect(self._say)
        self.sig.saved.connect(self._on_saved)
        self._busy = False
        self._saving = False
        self._ended = False
        self._mark = object()
        self._timer = QTimer(self)
        self._timer.setInterval(self.EVERY)
        self._timer.timeout.connect(self._poll)
        self.closed.connect(self._on_closed)
        threading.Thread(target=self._open, daemon=True).start()

    def _others(self):
        other = [n for n, _ in browser.installed() if n != self.browser]
        return f'\n想用 {" / ".join(other)} 登录：设置 → 网络与登录 → 登录用的浏览器。' if other else ''

    def _explain(self, site, name):
        if site.key == 'fanqienovel.com':
            self.set_text(f'请在 {name} 打开的番茄小说官网右上角点击「登录」，用开通会员的账号登录。'
                          '看到头像后关闭该窗口，或回到这里点「完成」。软件会重新读取目录，只保存网页版允许阅读的章节。')
        elif site.key == 'tencent.com':
            self.set_text('微信不在网页上放视频号的视频，要借腾讯元宝的网页来解析，所以要登录一次元宝。\n'
                          f'已经在 {name} 窗口里打开元宝的网页：弹出了登录框，就登录一下（微信扫码、QQ、手机号都行）；'
                          f'没有弹出来，说明不用登录。然后关掉那个 {name} 窗口，或者回到这里点「完成」。')
        elif not site.names:            # 用户自己填的网址、卡片上的「登录这个网站」
            self.set_text(f'已经在 {name} 窗口里打开 {site.name}。\n'
                          f'在那个窗口里登录，看得到视频就行。然后关掉那个 {name} 窗口，'
                          '或者回到这里点「完成」：软件会读取登录信息、加密保存，再重新解析。')
        else:
            self.set_text(f'已经在 {name} 窗口里打开 {site.name} 的登录页。\n'
                          f'在那个窗口里正常登录，看到自己的头像或者网站首页，就是登录好了。然后关掉那个 {name} 窗口，'
                          '或者回到这里点「完成」：软件会读取登录信息、加密保存，再告诉你有没有登录成功。')

    # 后台线程 ----------------------------------------------------------
    def _launch(self):
        browser.open_plain(self.site.url, self.browser)

    def _open(self):
        try:
            with _turn:
                if self._ended:             # 还没轮到打开，就点了取消
                    return
                _shown[0] = self._mark
                self._launch()
            self.sig.opened.emit('')
        except Exception as e:  # noqa: BLE001
            self.sig.opened.emit(str(e) or type(e).__name__)

    def _put_away(self):
        """取消了：把自己打开的窗口关掉。正在打开的，等它打开了再关；后来又点开的那个不是自己的，不动"""
        with _turn:
            if _shown[0] is self._mark:
                browser.close_plain()

    def _read(self):
        with _turn:
            browser.close_plain()                   # 正常关闭：浏览器把 Cookie 写回磁盘
            return browser.read_cookies(self.browser)           # 后台无界面地启动一下读出来，读完立即退出

    def _poll_work(self):
        self.sig.polled.emit(browser.plain_open())

    def _save_work(self):
        try:
            cookies = self._read()
            logged = site_login.has_login(self.site, cookies) if self.site.names else True
            if logged and self.site.key == 'fanqienovel.com':
                self.sig.say.emit('正在向番茄小说确认登录状态…')
                self.login = site_login.check_fanqie_login(self.site, cookies, self.settings)
                logged = self.login.state == login_check.OK
                if self.login.state == login_check.SAVED:
                    raise RuntimeError('番茄小说暂时无法确认登录，请稍后重试，原登录信息已保留')
            if logged and self.site.key == 'pixiv.net':
                self.sig.say.emit('正在向 Pixiv 确认本次登录…')
                logged = site_login.validate_pixiv_login(self.site, cookies, self.settings)
            n = site_login.save(self.site, cookies, self.browser) if logged else 0
            if n and self.login is None:
                self.sig.say.emit(f'登录信息保存好了，正在问 {self.site.name} 认不认这个登录…')
                self.login = login_check.check(self.site.key, self.settings, saved=True, force=True)
            self.sig.saved.emit(n, logged, '')
        except Exception as e:  # noqa: BLE001
            self.sig.saved.emit(0, False, str(e) or type(e).__name__)

    # 界面线程 ----------------------------------------------------------
    def _say(self, text):
        self.status.setText(text)
        if self.isVisible():            # 行数可能变了：对话框跟着变高
            self._layout()

    def _on_opened(self, error):
        if self._ended:
            return
        if error:
            self._say(f'浏览器没有打开：{error}')
            return
        self._say(self.WAIT)
        self.done_btn.setEnabled(True)
        QTimer.singleShot(self.LATER, self._timer.start)

    def _poll(self):
        if self._busy or self._saving or self._ended:
            return
        self._busy = True
        threading.Thread(target=self._poll_work, daemon=True).start()

    def _on_polled(self, alive):
        self._busy = False
        if self._saving or self._ended:
            return
        if not alive:                               # 用户把浏览器关了：读一下登录上了没有
            self._save()

    def _done(self):
        self._save()

    def _save(self):
        if self._saving or self._ended:
            return
        self._saving = True
        self._timer.stop()
        self.done_btn.setEnabled(False)
        self.cancel_btn.setEnabled(False)
        self._say(self.READ)
        threading.Thread(target=self._save_work, daemon=True).start()

    def _on_saved(self, n, logged, error):
        if self._ended:
            return
        if error:
            self._saving = False
            self.cancel_btn.setEnabled(True)
            self._say(f'没有读到浏览器里的结果：{error}')
            return
        self.finish('ok' if n and logged else 'none')

    def _cancel(self):
        self.finish(None)

    def _on_closed(self):
        """对话框关了：取消 / Esc 时浏览器窗口还开着的话关掉（完成时已经关了）。"""
        self._ended = True
        self._timer.stop()
        if not self._saving:
            threading.Thread(target=self._put_away, daemon=True).start()


class VerifyDialog(LoginDialog):
    """网站要人机验证：打开它自己的网页，由用户自己点、自己拖。
    exec() 返回 'ok'（做完了）/ 'none'（没做完就关了）/ 'empty'（什么都没读到，网页没打开）/ None（取消）。

    那个窗口里只有这一个网页。标题里「验证」的字样没有了，就是做完了、网页自己转走了：软件把窗口收起来接着解析。
    验证弹在网页里面的，标题不会变：由用户关掉窗口，或者点「完成」。和登录一样不带调试端口，软件不碰网页里的东西。"""
    TITLE, NOTE = '人机验证 · {}', ''
    WAIT, READ = '等你在那个窗口里做完验证…', '正在收起窗口、接着往下走…'
    LATER, EVERY = 1500, 1000

    def __init__(self, host, site, settings, url):
        self.url, self.pids, self.shown = url, [], False
        self.gate, self.clear, self.blank, self.asked = False, 0, 0, False      # 看到过验证那一页没有；之后连着几次看，它都不在了；连着几次没有标题；问过「真的做完了吗」
        self.fanqie = site.key == 'fanqienovel.com'
        self.ours = site.key in human_check.SITES           # 有专门解析器的：结果只放在内存里。别的网站和登录一样存下来
        self.proxy = browser.proxy_arg(settings.proxy) if self.ours or self.fanqie else ''
        super().__init__(host, site, settings, site_login.browser_of(site.key))

    def _others(self):
        return ''

    def _explain(self, site, name):
        if self.fanqie and self.url == 'https://fanqienovel.com/bookshelf':
            self.set_text(f'请在 {name} 中用原账号完成番茄小说验证。能看到书架后，回到这里点「完成」刷新书架。')
            return
        if self.fanqie:
            self.set_text(f'请在 {name} 打开的番茄小说官网亲自完成验证，确认书页或章节能正常打开，再回到这里点「完成」。'
                          '请保持原账号登录。软件会继续原来的解析或下载，已保存的章节不会重下。取消后仍保留断点。')
            return
        self.set_text(f'网站要看看是不是真人，软件不能代替。已经在 {name} 窗口里打开 {site.name} 的网页，在那里自己点一下、拖一下。\n'
                      '做完以后窗口会自己收起来，接着往下走。没有弹出验证、网页能正常看的，或者做完了窗口还在：'
                      f'关掉那个 {name} 窗口，或者回到这里点「完成」。' +
                      ('\n软件里填的代理带着账号密码，没法交给浏览器：这个窗口走的是电脑自己的网络，做完了可能还会要验证。'
                       if self.ours and self.settings.proxy.strip() and not self.proxy else ''))

    def _launch(self):
        if self.fanqie:
            self.previous_session = site_login.fanqie_session()
        self.since = time.monotonic()
        browser.open_plain(self.url, self.browser, app=True, proxy=self.proxy)

    def _on_opened(self, error):
        # 番茄验证可能盖在正文上，标题不一定变。等用户明确确认，不根据网页标题自动提交。
        if self.fanqie and not error and not self._ended:
            self._say('请在官网完成验证，再回到这里点「完成」。')
            self.done_btn.setEnabled(True)
        else:
            super()._on_opened(error)

    def _poll_work(self):
        titles, self.pids = browser.plain_titles(self.pids)
        self.sig.polled.emit((titles, bool(self.pids)))

    def _on_polled(self, got):
        self._busy = False
        titles, alive = got
        if self._saving or self._ended:
            return
        if titles:
            self.shown, self.blank = True, 0
            gate = any(map(explain.gated, titles))
            self.gate, self.clear = self.gate or gate, 0 if gate else self.clear + 1
            if self.gate and self.clear > 1:    # 连着两次都没有了：不是网页正在重新打开的那一下
                self._save()
        elif self.shown:
            self.blank += 1
            if not alive or self.blank > 4:     # 用户把窗口关了。浏览器还在、只是没有标题的多看几次：网页可能正在转走
                self.finish('none') if self._undone() else self._save()
        elif not alive and time.monotonic() - self.since > 15:
            self._timer.stop()
            self._say('浏览器的窗口没有出来：点「取消」，再试一次。')

    def _undone(self):
        return self.gate and not self.clear

    def _done(self):
        if self._undone() and not self.asked:       # 也有做完了、标题没有变的网站：再点一次就照用户说的
            self.asked = True
            self._say('那个窗口里看着还是验证那一页：做完以后，它会自己往下走。已经做完了的话，再点一次「完成」。')
        else:
            self._save()

    def _save_work(self):
        try:
            cookies = self._read()
            if self.fanqie:
                self.sig.say.emit('正在确认番茄小说的验证结果和登录状态…')
                n = site_login.save_fanqie_verification(cookies, self.settings, self.browser, self.previous_session,
                                                       lambda: not self._ended)
                self.sig.saved.emit(n, True, '')
                return
            logged = site_login.has_login(self.site, cookies)
            if self.ours:
                n = core.verified(self.site.key, [site_login._to_cookie(c) for c in cookies], logged, self.url)
            else:                               # 有的网站做完了不给 Cookie：验证那一页看着是过去了的，也算
                n = len(site_login.of_site(self.site, cookies)) or int(self.gate and self.clear > 0)
            if logged or not (self.ours or self.site.names):        # 顺手在那个窗口里登录了的，也存下来
                site_login.save(self.site, cookies, self.browser)
            self.sig.saved.emit(n, True, '')
        except Exception as e:  # noqa: BLE001
            if self.fanqie:
                reason = str(e) if isinstance(e, site_login.VerificationError) else '无法确认番茄小说的验证结果，请稍后再试。'
                self.sig.saved.emit(0, False, reason + ' 已保留下载断点。')
            else:
                self.sig.saved.emit(0, False, str(e) or type(e).__name__)

    def _on_saved(self, n, logged, error):
        if n or error:
            super()._on_saved(n, logged, error)
        elif not self._ended:
            self.finish('empty')


def verify(win, url, page='', host=None):
    """网站（url 是它的链接）要人机验证：把拦人的那个网页（page）打开，让用户自己做。做完了返回 True，后面的请求会带上结果。
    host：说明盖在哪个窗口上（不写是主窗口）"""
    key = human_check.key_of(url)
    site = (site_login.get(key) or site_login.Site(key, login_check.name_of(key), url, human_check.SITES[key])) if key else site_login.guess(url)
    if site is None:
        return False
    if site.key == 'fanqienovel.com' and not (url == page == 'https://fanqienovel.com/bookshelf'):
        from . import fanqie
        # 除固定的书架入口外，任务和卡片的地址必须核对后重建。
        item = fanqie.match(page or url)
        if not item or not fanqie.match(url):
            win.notify('无法确认番茄小说的验证页面，请重新解析原链接。', 'error')
            return False
        page = f'https://{fanqie.DOMAIN}/{item[0]}/{item[1]}'
    if not browser.available():
        ui.alert(host or win, '没有找到能用的浏览器', '人机验证要在浏览器窗口里做，这台电脑上没有找到 Edge、Chrome 或 Brave。\n'
                                     f'可以过一个小时左右，或者{explain.elsewhere()}再试。')
        return False
    if key == 'douyin.com':
        win.drop_douyin_favorites()
    res = VerifyDialog(host or win.central, site, win.settings, page or human_check.page(key, url)).exec()
    if res in ('none', 'empty'):
        win.notify('验证还没有做完，窗口就关了。要接着做，再点一次「去验证」' if res == 'none' else
                   '没有读到验证的结果，网页多半没有打开：检查一下网络，再点一次「去验证」')
    return res == 'ok'


def login(win, site):
    """打开浏览器窗口登录 site，告诉用户登录成功没有。返回能不能用（网站明确说没登录上的返回 False）。"""
    if not browser.available():
        ui.alert(win, '没有找到能用的浏览器',
                 '网站登录要用到电脑上的 Edge、Chrome 或 Brave 浏览器，这台电脑上都没有找到。\n'
                 '可以改用 cookies.txt：在平时用的浏览器里装扩展「Get cookies.txt LOCALLY」，登录网站后导出，'
                 '放进 设置 → 网络与登录 → 高级 里的 cookies 文件夹。')
        return False
    if site.key == 'douyin.com':
        win.drop_douyin_favorites()
    dlg = LoginDialog(win.central, site, win.settings)
    res, got = dlg.exec(), dlg.login
    if res == 'ok' and got.state != login_check.BAD:
        if site.key == 'pixiv.net':
            win.drop_pixiv_results(keep_login=True)
        if got.state == login_check.OK:
            win.notify(f'{site.name} 登录成功' + (f'：{got.who}' if got.who else '') + '。登录信息已加密保存', 'ok')
        elif got.detail:
            win.notify(f'{site.name} 的登录信息已加密保存。{got.detail}', 'info')
        elif got.offline:
            win.notify(f'{site.name} 的登录信息已加密保存。刚才没连上 {site.name}，没法确认有没有效', 'info')
        else:
            win.notify(f'{site.name} 的登录信息已加密保存。这个网站没法自动确认，解析一个要登录才能看的视频就知道了', 'info')
        return True
    if res == 'ok':
        ui.alert(win, f'{site.name} 说还没有登录',
                 f'读到了登录信息，但是带着它去问 {site.name}，回答是没有登录。多半是最后一步没走完（验证码、邮箱或短信确认）。\n'
                 '请再点一次「登录」，在打开的浏览器窗口里看到自己的头像或者网站首页，再关掉窗口。')
    elif res == 'none':
        ui.alert(win, f'没有检测到 {site.name} 的登录',
                 '浏览器里没有这个网站的登录信息：可能还没登录完，窗口就关了。\n'
                 '请再点一次「登录」，在打开的浏览器窗口里看到自己的头像或者网站首页，再关掉窗口（或者回到这里点「完成」）。')
    return False


def logout(win, site, done=None):
    if not ui.confirm(win, f'退出 {site.name}', f'删除本机保存的 {site.name} 登录信息？软件用的浏览器配置里也会退出这个网站。',
                      ok='退出登录', danger=True):
        return

    if site.key == 'douyin.com':
        win.drop_douyin_favorites()

    def work():
        try:
            site_login.logout(site)
        finally:
            win.bridge.ui_call.emit(lambda: win._forget_parsed(site.key))
            if site.key == 'pixiv.net':
                win.bridge.ui_call.emit(win.drop_pixiv_results)
            if site.key == 'fanqienovel.com':
                win.bridge.ui_call.emit(win.drop_fanqie_results)
            if done:
                win.bridge.ui_call.emit(done)
    threading.Thread(target=work, daemon=True).start()
