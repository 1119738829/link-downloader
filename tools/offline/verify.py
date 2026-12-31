"""人机验证放进软件里，由用户自己点（X-197）：做完以后带着访客 Cookie 接着解析。假的抖音，不联网。"""
import contextlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from app import core, human_check
from testkit import PROGRAMS, needs, needs_program, BRIDGE
from . import _TMP
from .sites import _episode, _gear
from .support import _cookie

GATE = '<html><title>验证码中间页</title></html>'
SHARE, WORK = 'https://www.iesdouyin.com/share/video/{}/', 'https://www.douyin.com/video/{}'


class _Clean(unittest.TestCase):
    """每个用例从没验证过开始；时间用假的"""

    def setUp(self):
        self.now = 1000.0
        clock = mock.Mock(monotonic=lambda: self.now)
        self.enterContext(mock.patch.multiple(human_check, _page={}, _done={}, _jar={}, _moved=float('-inf'), time=clock))


class HumanCheckTest(_Clean):
    def test_which_page(self):
        """记住最近拦人的是哪个网页。只管抖音、快手，别的网站照登录的办法"""
        for url, key in (('https://v.douyin.com/a/', 'douyin.com'), (SHARE.format(1), 'douyin.com'), ('https://aweme.snssdk.com/aweme/v1/play/?video_id=1', 'douyin.com'),
                         ('https://m.gifshow.com/fw/photo/3x', 'kuaishou.com'), ('https://v.kuaishouapp.com/a', 'kuaishou.com'),
                         ('https://notdouyin.com/', ''), ('https://a.com/?u=douyin.com', ''), ('https://[bad', ''), ('', ''), (None, '')):
            self.assertEqual(human_check.key_of(url), key, url)
        for url in (SHARE.format(1), 'https://a.com/1', WORK.format(2), 'https://m.gifshow.com/fw/photo/3x'):
            human_check.met(url)
        self.assertEqual([human_check.page(k) for k in ('douyin.com', 'kuaishou.com', 'a.com')], [WORK.format(2), 'https://m.gifshow.com/fw/photo/3x', ''])

    def test_how_long(self):
        """验证过一次，一个小时里算数；又要验证了的不算数。不算数了，接过来的也不再带。十分钟里又被拦，要说刚才验证过"""
        def ask():
            return human_check.verified('douyin.com'), human_check.recently('douyin.com', WORK.format(1)), len(human_check.cookies()), human_check.verified('kuaishou.com')
        mine = [_cookie('UIFID', 'u', 'www.douyin.com')]
        self.assertEqual(ask(), (False, False, 0, False))
        human_check.passed('douyin.com', mine)
        self.assertEqual(ask(), (True, True, 1, False))
        self.now += 601
        self.assertEqual(ask(), (True, False, 1, False))
        human_check.met(SHARE.format(1))                # 分享页还拦着：做过验证的那个网页照样能用
        self.assertEqual(ask(), (True, False, 1, False))
        human_check.refused(WORK.format(1))
        self.assertEqual((ask(), human_check.page('douyin.com')), ((False, False, 0, False), WORK.format(1)))
        human_check.passed('douyin.com', mine)
        human_check.refused(WORK.format(1))             # 刚验证过马上又被拦
        self.assertEqual(ask(), (False, True, 0, False))
        human_check.passed('douyin.com', mine)
        self.now += 3601
        self.assertEqual(ask(), (False, False, 0, False))
        self.assertEqual(human_check.passed('douyin.com', []), 0)               # 什么都没有接到（网页没打开）：不能当成验证过了
        self.assertEqual(ask(), (False, False, 0, False))
        self.assertEqual(human_check.passed('douyin.com', mine), 1)
        human_check.drop('kuaishou.com')
        self.assertEqual(ask(), (True, True, 1, False))
        human_check.drop()                              # 清除登录：连同刚才的验证一起
        self.assertEqual(ask(), (False, False, 0, False))

    def test_two_visitors(self):
        """手机的网页组件里，抖音主站上留着以前的编号，和分享页的不是一个。在分享页做完了、主站的网页还拦着：
        作废的只是主站那个，分享页刚验证好的照样带；主站的也不能说成「刚才已经验证过了」"""
        human_check.met(SHARE.format(1))
        old, new = (_cookie('s_v_web_id', 'old', '.douyin.com'), _cookie('ttwid', 't1', '.douyin.com')), (
            _cookie('s_v_web_id', 'new', '.iesdouyin.com'), _cookie('ttwid', 't2', '.iesdouyin.com'))
        human_check.passed('douyin.com', [*old, *new], logged=True)

        def left():
            return {(c.domain, c.value) for c in human_check.cookies('douyin.com')}
        mine = {(d, v) for d in ('.iesdouyin.com', '.snssdk.com') for v in ('new', 't2')}
        self.assertEqual((left(), human_check.verified('douyin.com')), ({('.douyin.com', 'old'), ('.douyin.com', 't1'), *mine}, True))
        for _ in range(2):
            human_check.refused(WORK.format(1))
            self.assertEqual((left(), human_check.verified('douyin.com')), (mine, False))
        self.assertEqual([human_check.recently('douyin.com', x.format(1)) for x in (WORK, SHARE, '')], [False, True, True])
        human_check.refused(SHARE.format(1))                    # 分享页也不认了：抄给播放入口的是同一个，一起不带
        self.assertEqual(left(), set())

    @needs('yt_dlp')
    def test_with_a_login(self):
        """软件里存的登录也带着访客编号，是登录那时候的：刚验证过的优先，不然验证完了问的还是被拦的那个。别的同名的照登录的"""
        login = [_cookie('sessionid', 's', '.douyin.com'), _cookie('ttwid', 'old', '.douyin.com'), _cookie('s_v_web_id', 'flagged', 'www.douyin.com'),
                 _cookie('UIFID', 'mine', '.douyin.com')]
        human_check.passed('douyin.com', [_cookie('ttwid', 'new', '.douyin.com'), _cookie('s_v_web_id', 'verify_1', '.douyin.com'), _cookie('UIFID', 'u', '.douyin.com')])
        with mock.patch.object(core, 'folder_cookies', lambda: list(login)), core.new_ydl({'quiet': True, 'logger': core._Logger()}) as ydl:
            self.assertEqual({(c.name, c.value) for c in ydl.cookiejar if 'iesdouyin' not in c.domain and 'snssdk' not in c.domain},
                             {('sessionid', 's'), ('ttwid', 'new'), ('s_v_web_id', 'verify_1'), ('UIFID', 'mine')})
            sent = ydl.cookiejar.get_cookie_header('https://www.douyin.com/aweme/v1/play/?video_id=1')
            self.assertEqual((sent.count('s_v_web_id'), 'verify_1' in sent), (1, True))

    def names(self, *cookies, logged=False):
        human_check.passed('douyin.com', cookies, logged)
        return {(c.domain, c.name): c.value for c in human_check.cookies('douyin.com')}

    def test_what_is_taken(self):
        """只要这个网站的。没登录的全要，除了网站随时换新的；登录着的只要访客编号，登录不能带到本来不带登录的请求里"""
        old = _cookie('odin_tt', 'x', '.douyin.com')
        old.expires, old.discard = 5, False
        mine = [_cookie('s_v_web_id', 'verify_1', 'www.douyin.com'), _cookie('UIFID', 'u', 'www.douyin.com')]
        other = [_cookie('msToken', 'm', '.douyin.com'), _cookie('__ac_nonce', 'n', 'www.douyin.com'), _cookie('sid', 'x', '.bilibili.com'), old,
                 _cookie('ttwid', 'x', '.notdouyin.com')]
        spread = {('.iesdouyin.com', 's_v_web_id'): 'verify_1', ('.snssdk.com', 's_v_web_id'): 'verify_1'}
        self.assertEqual(self.names(*mine, *other), {('www.douyin.com', 's_v_web_id'): 'verify_1', ('www.douyin.com', 'UIFID'): 'u', **spread})
        login = _cookie('sessionid', 'secret', '.douyin.com')
        self.assertEqual(self.names(*mine, login, logged=True), {('www.douyin.com', 's_v_web_id'): 'verify_1', **spread})
        # 分享页自己有编号的用它自己的
        got = self.names(_cookie('ttwid', 'a', '.douyin.com'), _cookie('ttwid', 'b', '.iesdouyin.com'))
        self.assertEqual(got, {('.douyin.com', 'ttwid'): 'a', ('.iesdouyin.com', 'ttwid'): 'b', ('.snssdk.com', 'ttwid'): 'a'})
        human_check.forget('iesdouyin.com', 'ttwid')
        self.assertEqual({(c.domain, c.name) for c in human_check.cookies()}, {('.douyin.com', 'ttwid'), ('.snssdk.com', 'ttwid')})
        # 播放入口没有的，用刚验证过的那个域名上的补：手机的网页组件里，抖音主站上留着以前的编号
        human_check.met(SHARE.format(1))
        got = self.names(_cookie('s_v_web_id', 'old', '.douyin.com'), _cookie('s_v_web_id', 'new', '.iesdouyin.com'))
        self.assertEqual(got, {('.douyin.com', 's_v_web_id'): 'old', ('.iesdouyin.com', 's_v_web_id'): 'new', ('.snssdk.com', 's_v_web_id'): 'new'})
        human_check.passed('a.com', [_cookie('x', '1', '.a.com')])
        self.assertEqual(human_check.cookies('a.com'), ())

    def test_done_on_the_page_opened(self):
        """打开的是哪个网页，就是在哪个网页上做的：用户正做着，后台又有别的网页被拦，不能算成是在那一页做的"""
        mine = [_cookie('s_v_web_id', 'old', '.douyin.com'), _cookie('s_v_web_id', 'new', '.iesdouyin.com')]
        for at, value in ((SHARE.format(1), 'new'), (WORK.format(1), 'old')):
            for later in (SHARE.format(2), WORK.format(2)):
                human_check.met(later)
                self.assertEqual(core.verified('douyin.com', mine, False, at), 3)
                self.assertEqual({c.domain: c.value for c in human_check.cookies('douyin.com')}['.snssdk.com'], value, (at, later))
                self.assertEqual([human_check.recently('douyin.com', x.format(3)) for x in (SHARE, WORK)], [at.startswith(x[:22]) for x in (SHARE, WORK)])

    def test_page_of_this_card(self):
        """几张卡片先后被拦：点哪一张的，打开的就是拦它的那个网页，不是最近拦人的那个。没有记下来的（软件重开过），打开链接本身"""
        a, b = SHARE.format(1), 'https://www.douyin.com/user/b'
        self.assertEqual(human_check.page('douyin.com', a), a)
        human_check.met(a)
        human_check.met(b)
        self.assertEqual([human_check.page('douyin.com', x) for x in (a, b, 'https://v.douyin.com/c/', '')], [a, b, b, b])
        human_check.met(a)
        self.assertEqual(human_check.page('douyin.com'), a)
        self.assertEqual(human_check.page('kuaishou.com', 'https://v.kuaishou.com/a'), 'https://v.kuaishou.com/a')

    def test_not_a_login(self):
        """验证窗口只收访客 Cookie，清除的网站登录不能从验证记录里又冒出来"""
        visitor = [('did', 'web_1'), ('kpf', 'PC_WEB'), ('clientid', '3'), ('kwssectoken', 'x')]
        login = [('userId', '1'), ('passToken', 'x'), ('kuaishou.web.cp.api_st', 'x'), ('kuaishou.server.web_st', 'x'),
                 ('kuaishou.server.webday7_st', 'x'), ('kuaishou.server.web_ph', 'x')]
        human_check.passed('kuaishou.com', [_cookie(k, v, '.kuaishou.com') for k, v in visitor + login])
        self.assertEqual([(c.name, c.value) for c in human_check.cookies()], visitor)
        self.assertEqual(self.names(*(_cookie(k, 'x', '.douyin.com') for k in ('ttwid', 'sessionid_ss', 'sid_guard', 'sid_tt', 'uid_tt', 'ssid_ucp_v1',
                                                                              'passport_csrf_token')))[('.douyin.com', 'ttwid')], 'x')
        self.assertEqual({c.name for c in human_check.cookies('douyin.com')}, {'ttwid'})

    @needs('yt_dlp')
    def test_my_own_cookie_file(self):
        """用户自己选的 cookies.txt，关掉会话时 yt-dlp 会写回去：网站换了新的照旧写；软件里的登录、网页里验证来的不能抄进去，
        这一次特意不带的登录也不能弄丢"""
        path = os.path.join(tempfile.mkdtemp(dir=_TMP), '我的 cookies.txt')

        def rows():
            with open(path, encoding='utf-8') as f:
                return {tuple(line.split('\t')[i].strip() for i in (0, 5, 6)) for line in f if '\t' in line}
        mine = {('.douyin.com', 'sessionid', 'mine'), ('.douyin.com', 'ttwid', 'filed'), ('.a.com', 'k', 'old'), ('.b.com', 'both', 'file')}
        with open(path, 'w', encoding='utf-8') as f:
            f.write('# Netscape HTTP Cookie File\n' + ''.join(f'{d}\tTRUE\t/\tFALSE\t0\t{n}\t{v}\n' for d, n, v in mine))
        human_check.passed('douyin.com', [_cookie('ttwid', 'visitor', '.douyin.com')])
        saved = [_cookie('SESSDATA', 'secret', '.bilibili.com'), _cookie('both', 'saved', '.b.com')]
        with mock.patch.object(core, 'folder_cookies', lambda: list(saved)):
            with core.new_ydl({'quiet': True, 'logger': core._Logger(), 'cookiefile': path, core._NO_LOGIN_KEY: ('douyin.com',)}) as ydl:
                self.assertEqual({(c.name, c.value) for c in ydl.cookiejar}, {('k', 'old'), ('both', 'saved'), ('SESSDATA', 'secret'), ('ttwid', 'visitor')})
                ydl.cookiejar.set_cookie(_cookie('k', 'new', '.a.com'))
                ydl.cookiejar.set_cookie(_cookie('ttwid', 'newer', '.douyin.com'))
        left = {('.douyin.com', 'sessionid', 'mine'), ('.douyin.com', 'ttwid', 'filed'), ('.a.com', 'k', 'new'), ('.b.com', 'both', 'file')}
        self.assertEqual(rows(), left)
        with core.new_ydl({'quiet': True, 'logger': core._Logger(), 'cookiefile': path}) as ydl:          # 带着自己的登录时：访客编号用验证过的，文件里的照旧
            self.assertEqual({c.name: c.value for c in ydl.cookiejar if c.domain == '.douyin.com'}, {'sessionid': 'mine', 'ttwid': 'visitor'})
        self.assertEqual(rows(), left)
        with core.new_ydl({'quiet': True, 'logger': core._Logger(), 'cookiefile': path}) as ydl:          # 解析到一半才做完的验证，马上带上，一样不写进去
            time.sleep(.02)
            human_check.passed('douyin.com', [_cookie('ttwid', 'later', '.douyin.com'), _cookie('s_v_web_id', 'v', '.douyin.com')])
            human_check.sent(ydl.cookiejar)
            self.assertEqual({c.name: c.value for c in ydl.cookiejar if c.domain == '.douyin.com'}, {'sessionid': 'mine', 'ttwid': 'later', 's_v_web_id': 'v'})
        self.assertEqual(rows(), left)
        os.chmod(path, 0o444)                           # 只读的：写不回去，不影响解析
        self.addCleanup(os.chmod, path, 0o666)
        with core.new_ydl({'quiet': True, 'logger': core._Logger(), 'cookiefile': path}) as ydl:
            ydl.cookiejar.set_cookie(_cookie('k', 'again', '.a.com'))
        self.assertIn(('.a.com', 'k', 'new'), rows())

    @needs('yt_dlp')
    def test_every_request_has_them(self):
        """以后的请求都带着，软件里存着登录的也是；那个登录失效了、当成访客去要的，也带"""
        human_check.passed('douyin.com', [_cookie('ttwid', 'new', '.douyin.com'), _cookie('fpk1', 'f', '.douyin.com')])
        saved = [_cookie('ttwid', 'saved', '.douyin.com'), _cookie('sessionid', 's', '.douyin.com')]

        def sent(url='https://www.douyin.com/', **opts):
            with core.new_ydl({'quiet': True, 'logger': core._Logger(), **opts}) as ydl:
                return {c.name: c.value for c in ydl.cookiejar.get_cookies_for_url(url)}
        with mock.patch.object(core, 'folder_cookies', lambda: list(saved)):
            self.assertEqual(sent(), {'ttwid': 'new', 'sessionid': 's', 'fpk1': 'f'})
            self.assertEqual(sent(**{core._NO_LOGIN_KEY: ('douyin.com',)}), {'ttwid': 'new', 'fpk1': 'f'})
            self.assertEqual(sent('https://www.iesdouyin.com/share/video/1/'), {'ttwid': 'new'})
            self.assertEqual(sent('https://www.bilibili.com/'), {})
            saved.clear()
            self.assertEqual(sent(), {'ttwid': 'new', 'fpk1': 'f'})


@needs('yt_dlp')
class VerifiedParseTest(_Clean):
    """分享页、播放入口要人机验证：没验证过就停下；用户自己在网页里做完了，接着解析"""
    GEARS = [_gear(3840, 2160, 60, 1, 4000), _gear(1920, 1080, 30, 0, 1900), _gear(1280, 720, 30, 0, 1300)]

    def setUp(self):
        super().setUp()
        from app import douyin_comments, douyin_detail
        self.ex, self.dd, self.dc = core.yt().extractors, douyin_detail, douyin_comments
        self.shares, self.plays, self.tabs, self.shorts = [], [], [], []
        self.gone = {}                                      # 作品的网页说不给看的：{编号: 详情里写的}
        self.share_shut = self.play_shut = True
        self.gate = ''                                      # 作品的网页也要验证
        test = self

        class Tab:
            def __init__(self, url, cookies, watch):
                self.aid = url.rsplit('/', 1)[1]
                test.tabs.append((self.aid, {c.name: c.value for c in cookies}))
                self.got = [] if test.gate else [('https://www-hj.douyin.com/aweme/v1/web/aweme/detail/?aweme_id=' + self.aid, 200, json.dumps(
                    {'status_code': 0, 'aweme_detail': test.item(self.aid), **test.gone.get(self.aid, {})}))]

            def next(self, timeout):
                test.now += timeout
                return self.got.pop() if self.got else None

            def readPosts(self, _key, _js):
                return test.gate

            def closePosts(self, _key):
                pass

        def webpage(ie, url, *_a, **_k):
            test.shares.append((url, {n: m.value for n, m in ie._get_cookies(url).items()}))
            aid = re.search(r'/video/(\d+)', url)
            return GATE if test.share_shut else '<script>window._ROUTER_DATA = ' + json.dumps(
                {'loaderData': {'video_(id)/page': {'videoInfoRes': {'item_list': [test.item(aid[1])]}}}}) + '</script>'

        def short(ie, url, *_a, **_k):                      # 短链接：v.douyin.com/w812 是作品，/u 是主页
            test.shorts.append(url)
            at = SHARE.format(url[-3:]) if '/w' in url else 'https://www.iesdouyin.com/share/user/MS4w?from=app'
            return webpage(ie, at), mock.Mock(url=at)

        class Reply(io.BytesIO):
            def __init__(self, url, body, size):
                super().__init__(body)
                self.url, self.status, self.headers = url, 200, {'Content-Length': str(size)}

        def request(_ie, req, *_a, **_k):
            test.plays.append(req.url)
            if 'snssdk' in req.url:
                side = {'720p': 720, '1080p': 1080}.get(re.search(r'ratio=(\w+)', req.url)[1])
                return Reply(req.url, GATE.encode(), 99) if test.play_shut else side and Reply(
                    req.url, b'....ftyp' + json.dumps([side * 16 // 9, side, 'h264']).encode(), side * 1000)
            g = next(g for g in test.GEARS if g['gear_name'] in req.url)
            a = g['play_addr']
            return Reply(req.url, b'....ftyp' + json.dumps([a['width'], a['height'], 'h265' if g['is_h265'] else 'h264']).encode(), a['data_size'])
        clock = mock.Mock(monotonic=lambda: self.now, time=lambda: self.now, sleep=lambda s: setattr(self, 'now', self.now + s))
        self.entry, self.outlet = self.ex._entry_pace, self.ex._outlet
        for p in (mock.patch.object(douyin_comments, 'open_tab', Tab), mock.patch.object(self.ex, '_douyin_pace', self.ex._Pace(20, 0)),
                  mock.patch.object(self.ex, '_entry_pace', self.ex._Pace(99, 0)), mock.patch.multiple(self.ex, _outlet=lambda: '192.168.1.5', _was_at=''),
                  mock.patch.object(core, 'page_fetch', lambda *a: None), mock.patch.object(self.ex, 'page_fetch', None), mock.patch.object(self.ex, 'time', clock),
                  mock.patch.dict(self.ex._douyin_items, clear=True), mock.patch.dict(self.ex._douyin_paid, clear=True), mock.patch.dict(self.ex._douyin_visitor, {'ttwid': 'old'}, clear=True),
                  mock.patch.object(self.ex.DouyinShareIE, '_download_webpage', webpage), mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', request),
                  mock.patch.object(self.ex.DouyinShareIE, '_download_webpage_handle', short),
                  mock.patch.object(self.ex, 'probe_mp4_header', lambda head: json.loads(head[8:]) if head[4:8] == b'ftyp' else (0, 0, None)),
                  mock.patch.multiple(douyin_detail, _seen={}, _told={}, _fails=0, _again=0.0, _why='', _none=False, _asked=0.0, time=clock)):
            self.enterContext(p)

    def item(self, aid):
        return {'aweme_id': aid, 'desc': '标题' + aid, 'author': {'nickname': '作者'}, 'status': {}, 'create_time': 1704067200,
                'video': {'width': 3840, 'height': 2160, 'duration': 82034, 'play_addr': {'uri': 'v' + aid}, 'bit_rate': self.GEARS}}

    def extract(self, url, slow=False):
        with core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger(), 'skip_download': True, 'vd_more': slow}) as ydl:
            return self.ex.DouyinShareIE(ydl)._real_extract(url)

    def parse(self, aid='812', slow=False):
        """aid：编号，或者整个链接"""
        info = self.extract(aid if '/' in aid else WORK.format(aid), slow)
        return info['title'], [f['format_id'] for f in info['formats']]

    def refused(self, aid='812'):
        with self.assertRaisesRegex(self.ex.ExtractorError, '抖音要求人机验证'):
            self.parse(aid)

    ALL = ['720p-h264', '1080p-h264', '2160p60-h265']

    def done(self):
        core.verified('douyin.com', [_cookie('ttwid', 'new', '.douyin.com'), _cookie('s_v_web_id', 'verify_1', 'www.douyin.com')])

    def test_stops_until_the_user_does_it(self):
        """没验证过：停在这里，不换别的网页去要。后面的不再去问"""
        self.refused()
        self.refused('813')
        self.assertEqual((len(self.shares), self.plays, self.tabs, human_check.page('douyin.com')), (1, [], [], SHARE.format('812')))
        self.share_shut = False
        self.now += 100
        self.refused()                                          # 分享页好了，播放入口还拦着
        self.assertEqual((self.tabs, 'aweme.snssdk.com' in human_check.page('douyin.com')), ([], True))

    def test_goes_on(self):
        """验证完马上接着来，不用等歇完；带着新的访客编号，被拦的那个不再用"""
        self.refused()
        self.assertEqual(self.shares[0][1]['ttwid'], 'old')
        self.share_shut = self.play_shut = False
        self.done()
        self.assertEqual(self.parse(), ('标题812', ['720p', '1080p', '2160p60-h265']))
        self.assertEqual({k: self.shares[-1][1].get(k) for k in ('ttwid', 's_v_web_id')}, {'ttwid': 'new', 's_v_web_id': 'verify_1'})
        self.assertEqual(self.tabs, [('812', {'ttwid': 'new', 's_v_web_id': 'verify_1'})])       # 作品的网页也认得这个访客

    def test_still_refused(self):
        """验证过了，分享页、播放入口还拦着：用做过验证的那个网页给的。分享页隔一阵子才再问一次，不是每个作品都去撞一下"""
        self.refused()
        self.done()
        self.assertEqual([self.parse(str(n)) for n in range(812, 816)], [(f'标题{n}', self.ALL) for n in range(812, 816)])
        self.assertEqual(([a for a, _ in self.tabs], len(self.shares)), (['812', '813', '814', '815'], 2))
        self.assertEqual(len([u for u in self.plays if 'snssdk' in u]), 1)         # 播放入口也是
        # 只有播放入口拦着的，也一样
        self.share_shut, self.now = False, self.now + 200
        self.dd._seen.clear()
        self.ex._douyin_items.clear()
        self.assertEqual(self.parse('816'), ('标题816', self.ALL))

    def test_short_links(self):
        """分享的短链接：是哪个作品要去问，问到了也用作品网页给的。没验证过、又正拦着的，不去问"""
        links = [f'https://v.douyin.com/w{n}/'[:-1] for n in (812, 813, 814)]
        for u in links[:2]:
            self.refused(u)
        self.assertEqual((self.shorts, self.tabs), (links[:1], []))
        self.done()
        self.assertEqual([self.parse(u) for u in links], [(f'标题{n}', self.ALL) for n in (812, 813, 814)])
        self.assertEqual((self.shorts[1:], len(self.tabs)), (links, 3))

    def test_short_link_to_a_home_page(self):
        """短链接转到作者主页：验证过了就去打开主页，那一页自己会看要不要验证"""
        self.refused('https://v.douyin.com/u')
        self.assertEqual(human_check.page('douyin.com'), 'https://www.iesdouyin.com/share/user/MS4w?from=app')
        self.done()
        self.assertEqual(self.extract('https://v.douyin.com/u')['url'], 'https://www.douyin.com/user/MS4w')

    def test_not_for_everyone(self):
        """作品自己的网页说不给看，或者给了、可是要付费：照实说，不再说要验证"""
        self.refused()
        self.done()
        self.gone = {'812': {'aweme_detail': None, 'filter_detail': {'detail_msg': '作品不见了'}},
                     '813': {'aweme_detail': {**self.item('813'), 'is_charge_series': 1}}}
        for aid, said in (('812', '抖音未返回作品数据'), ('813', '这是抖音的付费内容')):
            with self.assertRaisesRegex(self.ex.ExtractorError, said):
                self.parse(aid)
        self.assertEqual(self.parse('814')[0], '标题814')

    def test_paid_one(self):
        """单独粘贴一集付费的：分享页照样给，播放入口全是 404，作品的网页才写着要付费，放的是加了密的。直说，不说 404。
        再解析一次，一次也不去问；用户自己点了再试的，真的再问一遍"""
        from yt_dlp.networking import Response
        from yt_dlp.networking.exceptions import HTTPError
        from app import explain
        self.share_shut = self.play_shut = False
        whole, codec, reply = _gear(1280, 720, 30, 0, 1300), [None], self.ex.DouyinShareIE._request_webpage

        def request(ie, req, *a, **k):
            if 'snssdk' not in req.url:
                self.plays.append(req.url)
                got = reply(ie, req, *a, **k)
                if codec[0] == '要验证':
                    return type(got)(req.url, GATE.encode(), 99)
                return got if codec[0] else type(got)(req.url, b'....ftyp' + json.dumps([1280, 720, None]).encode(), 13000)          # 加了密的：看得出多大，看不出是什么编码
            self.plays.append(req.url)
            cause = HTTPError(Response(io.BytesIO(b''), req.url, {}, status=404))
            raise self.ex.ExtractorError(f'Unable to download webpage: {cause}', cause=cause)
        self.enterContext(mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', request))

        def fails(said, slow=False):
            with self.assertRaises(self.ex.ExtractorError) as e:
                self.parse('706', slow)
            self.assertIn(said, str(e.exception))
            return len(self.shares), len([u for u in self.plays if 'snssdk' in u]), len(self.tabs)

        def fresh():
            self.dd._seen.clear(), self.ex._douyin_items.clear(), self.ex._douyin_paid.clear(), self.shares.clear(), self.plays.clear(), self.tabs.clear()
        for where in ('要买', '看广告'):
            for slow in (False, True):
                with self.subTest(where, slow=slow):
                    fresh()
                    page = _episode(6, where)
                    self.gone = {'706': {'aweme_detail': {**page, 'video': {**page['video'], 'duration': 82034, 'bit_rate': [whole]}}}}
                    self.assertEqual(fails(explain.PAID, slow), (1, 4, 1))          # 播放入口说没有的，每一档只问一次
                    self.assertEqual(fails(explain.PAID, slow), (1, 4, 1))
                    core.try_now([WORK.format('706')])
                    self.assertEqual(fails(explain.PAID, slow), (2, 8, 2))
        # 写着付费，可是给的文件能用：照样列出来，以后重新解析（下载时换新地址）也不能被挡住
        codec[0] = 'h264'
        fresh()
        for _ in range(2):
            self.assertEqual(self.parse('706'), ('标题706', ['720p-h264']))
            self.ex._note_paid(page)                        # 解析别的集数时，又在列表里看到它写着付费
        self.assertFalse(self.ex.paid(WORK.format('706')))
        # 作品的网页没有说为什么（没有浏览器、没写着付费的）：说抖音没有给，不说链接不对
        codec[0] = None
        for fetch, detail in ((None, None), (lambda *a: None, {**self.item('706'), 'video': {**self.item('706')['video'], 'bit_rate': []}})):
            fresh()
            self.gone = {'706': {'aweme_detail': detail}}
            with mock.patch.object(self.ex, 'page_fetch', fetch), mock.patch.object(core, 'page_fetch', fetch):
                fails(explain.NO_FILE)
        # 网页写明了付费，去要文件时才说要验证：做了也没有用，不能叫用户去做
        codec[0] = '要验证'
        fresh()
        self.gone = {'706': {'aweme_detail': {**page, 'video': {**page['video'], 'duration': 82034, 'bit_rate': [whole]}}}}
        fails(explain.PAID)

    def test_pictures(self):
        """图文也一样：图片用作品网页给的"""
        self.refused()
        self.done()
        pics = [{'uri': f'p{i}', 'url_list': [f'https://p3.douyinpic.com/{i}.webp', f'https://p3.douyinpic.com/{i}.jpeg'], 'width': 1080, 'height': 1440} for i in (1, 2)]
        self.gone = {'812': {'aweme_detail': {**self.item('812'), 'images': pics, 'video': {}}}}
        info = self.extract('https://www.douyin.com/note/812')
        self.assertEqual([p['url'] for p in info['vd_gallery']], [f'https://p3.douyinpic.com/{i}.jpeg' for i in (1, 2)])

    def test_comments(self):
        """抓评论前要先知道是哪个作品，走的也是分享页：被拦了写明是哪个网页，验证完接着抓"""
        from app import comments
        with self.assertRaisesRegex(comments.CommentError, '要求人机验证') as e:
            self.dc._work(WORK.format('812'), None)
        self.assertEqual(e.exception.verify, SHARE.format('812'))
        self.done()
        self.now += 5
        at = self.now
        meta, cookies, took = self.dc._work(WORK.format('812'), None)
        self.assertEqual((meta['title'], {c.name: c.value for c in cookies}, took), ('标题812', {'ttwid': 'new', 's_v_web_id': 'verify_1'}, at))

    def test_comments_on_another_network(self):
        """被拦以后换了网络，先点的是抓评论、没有解析别的：原来那个网络上被拦的不算数了。没换的还歇着，不去问"""
        from app import comments
        for _ in range(2):
            with self.assertRaisesRegex(comments.CommentError, '要求人机验证'):
                self.dc._work(WORK.format('812'), None)
            self.share_shut = False
        with mock.patch.object(self.ex, '_outlet', lambda: '10.20.30.40'):
            self.assertEqual(self.dc._work(WORK.format('812'), None)[0]['title'], '标题812')
        self.assertEqual(len(self.shares), 2)

    def test_lists(self):
        """合集、短剧的列表要人机验证时照实说，去验证的是这份列表自己的网页。以前说成网站改版了"""
        asked, clean = [], json.dumps({'aweme_list': [self.item('812')], 'has_more': 0})

        def reply(_ie, url, *_a, **_k):
            asked.append(url)
            return GATE if self.share_shut else clean, mock.Mock(url=url)
        self.enterContext(mock.patch.object(self.ex.DouyinMixIE, '_download_webpage_handle', reply))

        def read(url):
            with core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger()}) as ydl:
                return [e['id'] for e in self.ex.DouyinMixIE(ydl)._real_extract(url)['entries']]
        for url, page in (('https://www.douyin.com/collection/76', 'https://www.iesdouyin.com/share/mix/detail/76/'),
                          ('https://www.iesdouyin.com/share/playlet/detail/99/', 'https://www.iesdouyin.com/share/playlet/detail/99/')):
            self.share_shut = True
            asked.clear()
            with self.assertRaisesRegex(self.ex.ExtractorError, '抖音要求人机验证'):
                read(url)
            self.assertEqual((len(asked), human_check.page('douyin.com')), (1, page))       # 问一次就停
            with self.assertRaisesRegex(self.ex.ExtractorError, '抖音要求人机验证'):
                read('https://www.douyin.com/collection/77')
            self.assertEqual((len(asked), human_check.page('douyin.com')), (1, page))       # 后面的也不去问
            self.done()
            self.share_shut = False
            self.assertEqual(read(url), ['812'])

    def test_page_asks_again(self):
        """做过验证的网页又要验证了：停下，要再做一次；记住的是这个网页"""
        from app import explain
        self.refused()
        self.done()
        self.gate = 'yes'
        self.refused()
        self.assertEqual((human_check.verified('douyin.com'), human_check.page('douyin.com')), (False, WORK.format('812')))
        self.assertEqual((len(self.tabs), human_check.cookies(), self.ex._douyin_visitor), (1, (), {}))        # 被拦的那个访客编号，哪里都不留
        def words():
            for phone in (False, True):
                with mock.patch.object(explain, 'PHONE', phone):
                    yield '刚才已经验证过了' in VerifyWordsTest.why(self, WORK.format('812'), '抖音要求人机验证（这个网络解析得太频繁了）').body
        self.assertEqual([*words()], [True, False])             # 前面是在分享页做的。手机上这个网页还没有做过；电脑的浏览器会自己转到这一页，做过了
        self.refused('813')
        self.assertEqual(len(self.tabs), 1)
        self.done()
        self.refused('813')
        self.assertEqual([*words()], [True, True])
        self.gate = ''
        self.done()
        self.assertEqual(self.parse('813'), ('标题813', self.ALL))

    def test_share_page_still_counts(self):
        """在分享页做完了，看有没有 4K 的那个网页又要验证：别的作品照样解析，带着刚验证好的编号。以前一起作废，等于白做一次"""
        self.refused()
        self.share_shut, self.play_shut, self.gate = False, False, 'yes'
        core.verified('douyin.com', [_cookie(k, v, d) for d, k, v in (('.douyin.com', 'ttwid', 'old'), ('.douyin.com', 's_v_web_id', 'flagged'),
                                                                     ('.iesdouyin.com', 'ttwid', 'new'), ('.iesdouyin.com', 's_v_web_id', 'verify_1'))], True)
        for aid in ('812', '813'):
            info = self.extract(WORK.format(aid))
            self.assertEqual(([f['format_id'] for f in info['formats']], core.unseen(info), core.gate(info)), (['720p', '1080p'], 'verify', WORK.format('812')))
            self.assertEqual({k: self.shares[-1][1].get(k) for k in ('ttwid', 's_v_web_id')}, {'ttwid': 'new', 's_v_web_id': 'verify_1'}, aid)
        self.assertEqual(len(self.tabs), 1)                     # 主站的网页还歇着，不反复去开

    def test_no_background_page(self):
        """后台打不开网页（没有浏览器、关掉了）：验证过了还拦着，照实说"""
        with mock.patch.object(core, 'page_fetch', None):
            self.refused()
            self.done()
            self.refused()
        self.assertEqual(self.tabs, [])

    def test_bad_visitor_number(self):
        """接过来的访客编号分享页不认（一直给空的）：扔掉，当新来的访客。后面的作品不再带它"""
        self.done()
        self.assertIn('new', [c.value for c in human_check.cookies() if c.domain.endswith('iesdouyin.com')])
        self.play_shut, blank = False, '<script>window._ROUTER_DATA = {"loaderData":{}}</script>'
        real = self.ex.DouyinShareIE._download_webpage

        def page(ie, url, *a, **k):
            self.share_shut = False
            text = real(ie, url, *a, **k)
            return blank if self.shares[-1][1].get('ttwid') == 'new' else text
        with mock.patch.object(self.ex.DouyinShareIE, '_download_webpage', page):
            self.assertEqual(self.parse()[0], '标题812')
            asked = len(self.shares)
            self.assertEqual(self.parse('813')[0], '标题813')
            self.assertEqual((asked, len(self.shares)), (5, 6))

    def test_verified_while_it_was_blank(self):
        """分享页一直给空的，第四次还没回话，用户在别的卡片上做完了验证：下一次带着刚做好的去问，不能当成坏的扔掉"""
        self.play_shut, blank, real = False, '<script>window._ROUTER_DATA = {"loaderData":{}}</script>', self.ex.DouyinShareIE._download_webpage

        def page(ie, url, *a, **k):
            self.share_shut = False
            text = real(ie, url, *a, **k)
            self.now += 1
            if len(self.shares) == 4:
                self.done()
            return text if self.shares[-1][1].get('ttwid') == 'new' else blank
        with mock.patch.object(self.ex.DouyinShareIE, '_download_webpage', page):
            self.assertEqual((self.parse()[0], len(self.shares)), ('标题812', 5))
        self.assertIn('new', [c.value for c in human_check.cookies() if c.domain.endswith('iesdouyin.com')])

    def test_lower_quality_remembers_its_page(self):
        """分享页给了低一点的，作品的网页要验证：卡片上记着是哪个网页，后来别的又被拦了、软件重开了，「去验证」打开的还是它"""
        self.share_shut, self.play_shut, self.gate = False, False, 'yes'
        info = self.extract(WORK.format('812'))
        human_check.met(SHARE.format('99'))
        self.assertEqual((core.unseen(info), core.gate(info)), ('verify', WORK.format('812')))
        self.assertEqual((core.unseen({}), core.gate({'formats': [{}]})), ('', ''))
        info = {'vd_source_side': 2160, 'formats': [{'height': 720}, {'height': 1080, 'vd_unconfirmed': 'timeout'}]}        # 「再查一次」时才碰到的
        core.mark_unseen(info, 'verify', SHARE.format('812'))
        self.assertEqual((core.unseen(info), core.gate(info), info['formats'][0]), ('verify', SHARE.format('812'), {'height': 720}))
        core.mark_unseen(info, 'timeout')                       # 做完了验证再查，这次只是一时没拿到：不再叫人去验证
        self.assertEqual((core.unseen(info), core.gate(info)), ('timeout', ''))
        info = {'formats': [{'vd_unconfirmed': True}]}          # 已经知道查不到的不动
        core.mark_unseen(info, 'verify', SHARE.format('812'))
        self.assertEqual((core.unseen(info), core.gate(info)), ('', ''))

    def test_phone_page_knows_the_visitor(self):
        """没登录抖音，在分享页做完了验证：手机后台打开作品的网页时，那边的网页组件也要拿到这个访客编号。登录着的照旧给登录"""
        from app import douyin_posts
        lines = douyin_posts.login_lines
        have = [_cookie('ttwid', 'file', '.douyin.com'), _cookie('UIFID', 'u', '.douyin.com')]
        self.assertEqual(lines(have), '')                       # 没验证过、没登录：和原来一样不放
        human_check.met(SHARE.format('812'))
        core.verified('douyin.com', [_cookie(k, v, '.iesdouyin.com') for k, v in (('s_v_web_id', 'verify_2'), ('ttwid', 'new'), ('odin_tt', 'o'))])
        now = human_check.cookies('douyin.com')
        self.assertEqual([row.split(';')[0] for row in lines(now).split('\n')], ['ttwid=new', 's_v_web_id=verify_2'])
        self.assertIn('Domain=.douyin.com', lines(now))
        self.assertEqual(lines([_cookie('sessionid', 's', '.douyin.com'), *now]).split(';')[0], 'sessionid=s')

    def test_newest_visitor_is_used(self):
        """解析时 yt-dlp 会把访客编号抄进每个格式里：后来又验证了一次，旧卡片、下了一半的任务要用新的，不能又变回被拦的那个"""
        self.done()
        self.share_shut = self.play_shut = False
        info = core.extract({'quiet': True, 'no_warnings': True, 'logger': core._Logger(), 'skip_download': True}, WORK.format('812'))
        self.assertEqual([f.get('cookies') for f in info['formats']], [None] * 3)
        core.verified('douyin.com', [_cookie('ttwid', 'newer', '.douyin.com')])
        with core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger(), 'simulate': True}) as ydl:
            got = ydl.process_ie_result(json.loads(json.dumps(info)), download=False)
            self.assertIn('ttwid=newer', got['formats'][0]['cookies'])
        plain = {'webpage_url': 'https://a.com/1', 'formats': [{'url': 'x', 'cookies': 'k=v'}]}
        self.assertEqual(human_check.strip(plain), {'webpage_url': 'https://a.com/1', 'formats': [{'url': 'x', 'cookies': 'k=v'}]})        # 别的网站的不动

    def test_kuaishou_rests_too(self):
        """快手也一样：第一个要验证，后面的先不去问；自己点重试、在网页里做完了，马上再问"""
        asked, shut = [], [True]
        photo = {'caption': '标题', 'photoId': '3x', 'mainMvUrls': [{'url': 'https://x/v.mp4'}]}

        def page(_ie, req, *_a, **_k):
            asked.append(getattr(req, 'url', req))
            current = dict(photo, photoId=asked[-1].rsplit('/', 1)[-1])
            return '<script src="captcha.js">' if shut[0] else 'window.INIT_STATE = ' + json.dumps({'a': {'photo': current}}) + ';'
        self.enterContext(mock.patch.object(self.ex.KuaishouShareIE, '_download_webpage', page))
        self.enterContext(mock.patch.object(self.ex, '_kuaishou_pace', self.ex._Pace(1, 0, '快手')))

        def read(n):
            with core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger()}) as ydl:
                return self.ex.KuaishouShareIE(ydl)._real_extract(f'https://www.kuaishou.com/short-video/3x{n}')['title']
        for n in range(3):
            self.assertEqual(self.ex.shut(f'https://www.kuaishou.com/short-video/3x{n}'), n > 0)
            with self.assertRaisesRegex(self.ex.ExtractorError, '快手要求人机验证') as e:
                read(n)
        self.assertEqual((len(asked), human_check.page('kuaishou.com')), (2, 'https://m.gifshow.com/fw/photo/3x0'))
        self.assertEqual(human_check.asked(str(e.exception), 'https://v.kuaishou.com/a'), 'kuaishou.com')
        core.try_now(['https://v.kuaishou.com/a'])
        with self.assertRaisesRegex(self.ex.ExtractorError, '快手要求人机验证'):
            read(4)
        self.assertEqual(len(asked), 4)
        shut[0] = False
        core.verified('kuaishou.com', [])                       # 网页没打开、什么都没接到：不算
        with self.assertRaisesRegex(self.ex.ExtractorError, '快手要求人机验证'):
            read(5)
        core.verified('kuaishou.com', [_cookie('did', 'web_1', '.kuaishou.com')])
        self.assertEqual(read(5), '标题')

    def test_kuaishou_asked_twice(self):
        """第一次没连上，中间换了网络再问，要验证：说的是现在这个网络，后面的先不去问，记住的是这个网页"""
        asked = []

        def page(_ie, req, *_a, **_k):
            asked.append(getattr(req, 'url', req))
            if len(asked) % 2 and 'gifshow' in asked[-1]:
                self.now += 8
                core.moved()
                raise self.ex.ExtractorError('Unable to download webpage: timed out')
            return '<script src="captcha.js">'
        self.enterContext(mock.patch.object(self.ex.KuaishouShareIE, '_download_webpage', page))
        self.enterContext(mock.patch.object(self.ex, '_kuaishou_pace', self.ex._Pace(1, 0, '快手')))
        self.enterContext(mock.patch.object(self.ex, '_open_share', lambda _ie, url, **_k: ('https://m.gifshow.com/fw/photo/3x1', False)))
        with core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger()}) as ydl, self.assertRaisesRegex(self.ex.ExtractorError, '快手要求人机验证'):
            self.ex.KuaishouShareIE(ydl)._real_extract('https://v.kuaishou.com/a')
        self.assertEqual((len(asked), human_check.page('kuaishou.com')), (2, 'https://m.gifshow.com/fw/photo/3x1'))
        self.assertTrue(self.ex.shut('https://v.kuaishou.com/b'))

    def test_kuaishou_new_visitor(self):
        """快手的请求等着重试的时候，用户又做完一次验证：再问带的是刚做好的，不是上一次的。用户自己登录的、网站后来给的照样留着"""
        did, mine = (lambda v: _cookie('did', v, '.gifshow.com')), _cookie('did', 'mine', '.kuaishou.com')
        human_check.passed('kuaishou.com', [did('old')])
        with mock.patch.object(core, 'folder_cookies', lambda: [mine]), core.new_ydl({'quiet': True, 'logger': core._Logger()}) as ydl:
            has = lambda: sorted((c.name, c.domain, c.value) for c in ydl.cookiejar)          # noqa: E731
            self.assertEqual(has(), [('did', '.gifshow.com', 'old'), ('did', '.kuaishou.com', 'mine')])
            ydl.cookiejar.set_cookie(_cookie('kpf', 'site', '.gifshow.com'))
            self.now += 5
            human_check.passed('kuaishou.com', [did('new'), _cookie('did', 'other', '.kuaishou.com'), _cookie('kpf', 'x', '.gifshow.com')])
            self.now += 1
            human_check.sent(ydl.cookiejar)
            self.assertEqual(has(), [('did', '.gifshow.com', 'new'), ('did', '.kuaishou.com', 'mine'), ('kpf', '.gifshow.com', 'site')])
            ydl.cookiejar.set_cookie(_cookie('did', 'newest', '.gifshow.com'))          # 快手自己又给换了一个。这时候用户做的是抖音的验证：快手的不动
            self.now += 1
            human_check.passed('douyin.com', [_cookie('ttwid', 'new', '.douyin.com')])
            human_check.sent(ydl.cookiejar)
            self.assertEqual(has()[0], ('did', '.gifshow.com', 'newest'))
            self.assertIn(('ttwid', 'new'), [(c.name, c.value) for c in ydl.cookiejar if c.domain == '.douyin.com'])

    def test_home_page_kept_open(self):
        """主页一直开着，换了网络再往下翻，又要验证：说的是现在这个网络，后面的要歇着。问出去以后才换的，网页是做完验证以前打开的，都不算"""
        from app import douyin_posts as posts
        clock = mock.Mock(monotonic=lambda: self.now, sleep=lambda s: setattr(self, 'now', self.now + s))
        for name, first, meanwhile, rests in (('换了网络再翻', core.moved, None, True), ('问出去才换', None, core.moved, False), ('做完验证，还是那个网页', self.done, None, False),
                                              ('换网络以前就拦着', core.moved, None, False)):
            def read(_key, _js, meanwhile=meanwhile):
                self.now += 1
                if meanwhile:
                    meanwhile()
                return json.dumps({'block': 'verify', 'items': [], 'early': '以前' in name})        # noqa: B023
            with self.subTest(name), mock.patch.object(posts, 'time', clock), mock.patch('app.webpage.PostsTab', lambda *_a: mock.Mock(readPosts=read)):    # noqa: B023
                human_check.drop()
                self.ex._douyin_pace.blocked = 0
                page = posts._Page('k', 'MS4w', [])
                page.last = 1
                self.now += 10
                if first:
                    first()
                self.now += 10
                posts._parse('MS4w', 'k', 2, page.read(2), set())
                page.close()
                self.assertEqual(self.ex._douyin_pace.blocked > 0, rests)

    def test_home_page_was_not_asked(self):
        """主页正往下读，别处（播放入口）被拦了，还在歇着：这一页没有去问。不能算成主页又被拦：歇多久不重新算，「去验证」打开的是真正拦人的那一页，主页自己早先也拦过人的也是"""
        from app import douyin_posts as posts
        entry, asked = 'https://aweme.snssdk.com/aweme/v1/play/?video_id=1', []
        clock = mock.Mock(monotonic=lambda: self.now, sleep=lambda s: setattr(self, 'now', self.now + s))
        for before in (False, True):
            with self.subTest(before), mock.patch.object(posts, 'time', clock), mock.patch('app.webpage.PostsTab', lambda *_a: mock.Mock(readPosts=lambda *a: asked.append(a))):
                if before:
                    human_check.met(posts.HOME + 'MS4w')
                posts._pages['k'] = page = posts._Page('k', 'MS4w', [])
                page.last, self.ex._douyin_pace.blocked = 1, 0
                with contextlib.suppress(self.ex._Captcha):
                    self.ex._douyin_pace.captcha(entry, self.now)
                until = self.ex._douyin_pace.blocked
                self.now += 60
                rows, state = posts.more('MS4w', {'next': 2, 'session': 'k', 'total': 9}, set())
                self.assertEqual((rows, asked, state['verify'], self.ex._douyin_pace.blocked, human_check.page('douyin.com')), ([], [], entry, until, entry))
                self.assertIn('要求人机验证', state['note'])

    def test_home_page_on_another_network(self):
        """主页在原来的网络上就弹着验证，换了网络以后只点「下一页」，没有解析别的：也要先看一眼换没换，那个旧提示不算到新网络头上"""
        from app import douyin_posts as posts
        clock = mock.Mock(monotonic=lambda: self.now, sleep=lambda s: setattr(self, 'now', self.now + s))
        shut = json.dumps({'block': 'verify', 'items': [], 'early': True})
        with mock.patch.object(posts, 'time', clock), mock.patch('app.webpage.PostsTab', lambda *_a: mock.Mock(readPosts=lambda *_a: shut)):
            for at, rests in (('192.168.1.5', True), ('10.20.30.40', False)):
                self.done()
                self.ex._douyin_pace.blocked = 0
                self.ex._was_at = '192.168.1.5'
                self.now += 10
                posts._pages['k'] = page = posts._Page('k', 'MS4w', [])
                page.last = 1
                self.now += 10
                with self.subTest(at), mock.patch.object(self.ex, '_outlet', lambda at=at: at):
                    posts.more('MS4w', {'next': 2, 'session': 'k', 'total': 9}, set())
                    self.assertEqual((self.ex._douyin_pace.blocked > 0, human_check.verified('douyin.com')), (rests, not rests))

    def test_home_page_read_again(self):
        """往下一页时要验证，点了「停止」又接着读：拿到的还是上次那一份，不是又被拦了一次。以前每点一回就再歇 90 秒，别的作品、评论一个也不去问，换了网络也一样"""
        from app import douyin_posts as posts
        clock, reads = mock.Mock(monotonic=lambda: self.now, sleep=lambda s: setattr(self, 'now', self.now + s)), []
        with mock.patch.object(posts, 'time', clock), mock.patch('app.webpage.PostsTab', lambda *_a: mock.Mock(readPosts=lambda *a: reads.append(a) or json.dumps({'block': 'verify', 'items': []}))):
            posts._pages['k'] = page = posts._Page('k', 'MS4w', [])
            page.last = 1
            got = []
            for _ in range(2):
                got.append((posts.more('MS4w', {'next': 2, 'session': 'k', 'total': 9}, set())[1]['verify'], self.ex._douyin_pace.blocked))
                self.now += 100
            self.assertEqual((got[0][0], got[1], len(reads)), (posts.HOME + 'MS4w', got[0], 1))
            # 拿到的还是上次那一份，可是这回换了网络：原来那个网络上被拦的也不算数了，接着抓评论、解析别的不用等它歇完
            with mock.patch.object(self.ex, '_outlet', lambda: '10.20.30.40'):
                posts.more('MS4w', {'next': 2, 'session': 'k', 'total': 9}, set())
        self.assertEqual((self.ex._douyin_pace.blocked, len(reads)), (0, 1))

    def test_entry_is_asked_slowly(self):
        """播放入口也有总的快慢：解析一两个感觉不到，一口气解析几十个时，先放行一批，往后平均三四秒才多问一次"""
        self.share_shut = self.play_shut = False
        pace, start = self.ex._Pace(self.entry.burst, self.entry.every), self.now
        with mock.patch.object(self.ex, '_entry_pace', pace), mock.patch.object(core, 'page_fetch', None):
            self.parse('800', slow=True)
            self.assertEqual(self.now, start)
            for n in range(30):
                self.parse(str(900 + n), slow=True)
            at = self.now
            self.parse('990')                   # 这时候单独粘贴的一个、下载时刷新地址的：不陪着等
            self.assertEqual(self.now, at)
            many = len([u for u in self.plays if '/aweme/v1/play/' in u]) - 3
            self.assertGreater(self.now - start, (many - pace.burst) * pace.every * .8)
            self.assertLess((many - pace.burst) * 60 / (self.now - start), 25)      # 往后一分钟不到 25 次
            self.now += 100
            for n in range(80):                 # 重开软件接着下几十个，每个重新解析一次：不欠账，后面一口气解析的照样马上开始
                self.parse(str(700 + n))
            at = self.now
            self.parse('991', slow=True)
            self.assertEqual(self.now, at)

    def test_entry_shut_by_another(self):
        """正在核实网页给的各档，别的作品去问播放入口被拦了：这个作品只是不再问入口，用直接的地址。
        网页没有要验证，不跟着歇半小时，刚做完的验证也还算数"""
        self.share_shut = self.play_shut = False
        self.done()
        higher = self.dd.higher

        def meanwhile(*a, **k):
            self.ex._douyin_pace.entry = until
            return higher(*a, **k)
        for aid, slow in (('812', False), ('813', True)):
            self.ex._douyin_pace.entry, until = 0.0, self.now + 60
            with self.subTest(slow=slow), mock.patch.object(self.dd, 'higher', meanwhile):
                self.assertEqual(self.parse(aid, slow), ('标题' + aid, ['720p', '1080p', '2160p60-h265']))
                self.assertEqual((self.dd.shut(), human_check.verified('douyin.com'), self.ex._douyin_pace.entry), (False, True, until))

    def test_entry_shut_while_waiting(self):
        """网页给的那一档只有播放入口，正等着轮到它，别的作品在那里被拦了：不再去问。这个网页没有要验证，不跟着歇，刚做完的验证也还算数"""
        self.share_shut = self.play_shut = False
        self.done()
        gear = _gear(3840, 2160, 60, 1, 4000)
        gear['play_addr']['url_list'] = gear['play_addr']['url_list'][-1:]
        self.GEARS, turns = [gear], []

        def wait():
            turns.append(len(self.tabs))
            if self.tabs:                   # 作品的网页打开以后，轮到网页给的那一档
                self.ex._douyin_pace.entry = self.now + 60
        with mock.patch.object(self.ex._entry_pace, 'wait', wait):
            info = self.extract(WORK.format('812'), slow=True)
        self.assertEqual(([f['format_id'] for f in info['formats']], core.unseen(info), sum(turns)), (['720p', '1080p'], 'verify', 1))
        self.assertFalse([u for u in self.plays if 'snssdk' not in u])
        self.assertEqual((self.dd.shut(), human_check.verified('douyin.com')), (False, True))

    def test_verified_in_the_meantime(self):
        """问出去以后用户才做完验证，这时候回话说要验证，说的是做之前的事：不接着歇，刚做好的也不扔掉。网页开着的，带着新的再开一次"""
        def late(real):
            def ask(*a, **k):
                got = real(*a, **k)
                self.now += 5
                self.done()
                return got
            return ask
        share, play, tab = self.ex.DouyinShareIE._download_webpage, self.ex.DouyinShareIE._request_webpage, self.dc.open_tab
        self.play_shut = False
        with mock.patch.object(self.ex.DouyinShareIE, '_download_webpage', late(share)):
            self.assertEqual(self.parse()[0], '标题812')           # 做完了，能看作品的网页了
        fine = 0, 0, True
        now = lambda: (self.ex._douyin_pace.blocked, self.ex._douyin_pace.entry, human_check.verified('douyin.com'))        # noqa: E731
        self.assertEqual(now(), fine)
        self.share_shut, self.play_shut = False, True
        with mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', late(play)):
            self.parse('813')                       # 播放入口拦着的，用网页给的
        self.assertEqual(now(), fine)
        self.play_shut, self.gate = False, 'yes'
        human_check.drop()

        def open_tab(*a):
            one = tab(*a)
            if self.gate:
                def met(*_a):
                    self.gate = ''
                    self.now += 5
                    self.done()
                    return 'yes'
                one.readPosts = met
            return one
        self.tabs.clear()
        self.dd._seen.clear()
        with mock.patch.object(self.dc, 'open_tab', open_tab):
            self.assertEqual(self.parse('814')[1], ['720p', '1080p', '2160p60-h265'])
        self.assertEqual(([t[1].get('ttwid') for t in self.tabs], self.dd.shut(), now()), ([None, 'new'], False, fine))
        # 正在核实网页给的 4K，它只有播放入口这一个地址：再问一次就有了，不用叫用户再去验证一遍。这个地址在哪个域名上都一样
        for aid, name in ('815', 'www.douyin.com'), ('816', 'api-play.amemv.com'):
            human_check.drop()
            self.GEARS, late_ones = [_gear(3840, 2160, 60, 1, 4000)], []
            self.GEARS[0]['play_addr']['url_list'] = [self.GEARS[0]['play_addr']['url_list'][-1].replace('www.douyin.com', name)]

            def request(ie, req, *a, **k):
                if name in req.url and not late_ones:       # noqa: B023
                    late_ones.append(req.url)               # noqa: B023
                    self.now += 5
                    self.done()
                    return type('R', (io.BytesIO,), dict(url=req.url, status=200, headers={'Content-Length': '99'}))(GATE.encode())
                return play(ie, req, *a, **k)
            with self.subTest(name), mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', request):
                info = self.extract(WORK.format(aid))
                self.assertEqual(([f['format_id'] for f in info['formats']], core.unseen(info), len(late_ones)), (['720p', '1080p', '2160p60-h265'], '', 1))
                self.assertEqual((self.dd.shut(), now()), (False, fine))

    def test_moved_in_the_meantime(self):
        """问出去以后换了网络，这时候回话说要验证，说的是原来那个网络：不接着歇，在新的网络上照常去问"""
        real = self.ex.DouyinShareIE._download_webpage

        def page(*a, **k):
            got = real(*a, **k)
            self.now += 5
            core.moved()
            return got
        with mock.patch.object(self.ex.DouyinShareIE, '_download_webpage', page):
            self.refused()
        self.share_shut = self.play_shut = False
        self.assertEqual((self.parse('813')[0], self.ex._douyin_pace.blocked), ('标题813', 0))

    def test_entry_not_reached(self):
        """作品的信息手里有，播放入口没连上：断网的照实说网络不通（才会自己再试），说太频繁的照实说。以前都只说「无法获取视频地址」。
        连上了、读到一半断的，画面信息写在文件最后、读那里时断的也一样。403 的提示教人去登录，抖音不是这么回事：不照搬，连着两个也停住"""
        from app import explain
        from yt_dlp.networking.exceptions import HTTPError, IncompleteRead, TransportError
        lost, reply = TransportError('timed out'), dict(url='https://cdn.example.invalid/x', status=206, headers={'Content-Range': 'bytes 0-65535/90000'})
        half, short = (mock.Mock(**reply, **{'read.side_effect': e}) for e in (lost, IncompleteRead(20000, 45536)))
        head = mock.Mock(**reply, **{'read.return_value': b'....ftyp'.ljust(65536)})
        for start, err, want, again in ((None, lost, '网络连接失败', True), (half, None, '网络连接失败', True), (short, None, '网络连接失败', True), (head, lost, '网络连接失败', True),
                                        (None, HTTPError(mock.Mock(status=429, reason='')), '请求过于频繁', False), (None, HTTPError(mock.Mock(status=403, reason='')), '无法获取视频地址', False)):
            def request(ie, req, _id, _note, fatal=True, _start=start, _err=err, **_k):
                if _start and req.headers['Range'].startswith('bytes=0-'):
                    return _start
                if fatal:
                    raise self.ex.ExtractorError(f'Unable to download webpage: {_err}', cause=_err)
            with self.subTest(want, start=start), mock.patch.object(self.ex, '_known_douyin_item', self.item), mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', request), \
                    mock.patch.object(self.ex, 'probe_mp4_header', lambda _head: (0, 0, None)), mock.patch.object(self.ex, 'mp4_info_range', lambda *_a: (70000, 80000)), \
                    self.assertRaises(self.ex.ExtractorError) as e:
                self.parse('812')
            raw = f'[DouyinShare] 812: {e.exception}'          # 解析内核会在前面写上是哪个网站的哪个作品
            msg = core.friendly_error(Exception(raw), WORK.format('812'))[0]
            self.assertIn(want, msg)
            self.assertEqual((core.worth_retry(msg, raw), explain.stops(explain.Why(msg))), (again, int(not again)))

    def test_only_the_list_address(self):
        """合集列表里带着一份 576p 的直接地址，可是播放入口一次都没答（太频繁、断网、验证过了还拦着、给的不是视频），作品的网页也没给更高的：
        不能当成解析成功，不然几十集悄悄都下成 576p，队伍也停不住。作者传的就这么大、网页给了更高的，照旧"""
        from app import explain
        from yt_dlp.networking.exceptions import HTTPError, TransportError
        low, reply = _gear(1024, 576, 30, 0, 1700), self.ex.DouyinShareIE._request_webpage
        self.GEARS, size = [*self.GEARS, low], [3840, 2160]
        often, lost = HTTPError(mock.Mock(status=429, reason='')), TransportError('timed out')

        def item(aid):
            whole = self.item(aid)
            return {**whole, 'video': {**whole['video'], 'width': size[0], 'height': size[1], 'play_addr': {**low['play_addr'], 'uri': 'v' + aid}}}

        def request(ie, req, _id=None, note='', *a, fatal=True, **k):
            if 'snssdk' not in req.url or how == GATE:
                return reply(ie, req, *a, **k)
            if how:
                raise self.ex.ExtractorError(f'Unable to download webpage: {how}', cause=how)

        def parse(aid='812'):
            self.plays.clear()
            return [f['format_id'] for f in self.extract(WORK.format(aid), slow=True)['formats']]
        self.enterContext(mock.patch.object(self.ex, '_known_douyin_item', item))
        self.enterContext(mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', request))
        for how, want, level in ((often, '请求过于频繁', 1), (lost, '网络连接失败', 0), (None, '无法获取视频地址', 1), (GATE, '抖音要求人机验证', 2)):
            for page in (None, core.page_fetch):            # 关掉了「抖音高清和实况图」、没有浏览器；网页也要验证
                if how == GATE:
                    self.done()
                self.gate = 'yes' if page else ''
                self.dd.wake()
                self.dd._seen.clear()
                self.ex._douyin_pace.entry = 0.0
                with self.subTest(want, page=bool(page)), mock.patch.object(core, 'page_fetch', page):
                    with self.assertRaises(self.ex.ExtractorError) as e:
                        parse()
                    raw = f'[DouyinShare] 812: {e.exception}'
                    msg = core.friendly_error(Exception(raw), WORK.format('812'))[0]
                    if page and how is not lost:        # 作品的网页在等验证，做完就有了：说这个，卡片上才有「去验证」。断了网的照旧，会自己再试
                        want, level = '抖音要求人机验证', 2
                        self.assertEqual(human_check.page('douyin.com', WORK.format('812')), WORK.format('812'))
                    self.assertIn(want, msg)
                    self.assertEqual(explain.stops(explain.explain(WORK.format('812'), msg, raw, None)), level)
                    if how is often:                    # 服务器一时出错的也照旧，软件自己会再试一次
                        how = HTTPError(mock.Mock(status=502, reason='Bad Gateway'))
                        with self.assertRaises(self.ex.ExtractorError) as e:
                            parse()
                        how = often
                        msg, raw = core.friendly_error(Exception(f'[DouyinShare] 812: {e.exception}'), WORK.format('812'))
                        self.assertEqual((msg, core.worth_retry(msg, raw)), ('网站的服务器出错了：过一会儿再重试', True))
        self.gate, how = '', often
        self.ex.try_now()
        self.assertEqual(parse(), ['540p', '720p-h264', '1080p-h264', '2160p60-h265'])
        size[:], self.dd._again = (1024, 576), self.now + 999
        self.assertEqual(parse(), ['540p'])

    def test_one_from_the_page_is_enough(self):
        """播放入口拦着、答不上来，作品的网页只给得出一档，和列表自带的一样多：核实过就是解析好了，不能说成要验证。
        网页列着没有更高的了，只剩列表自带的那一份也是。原片（default）没问到：写着为什么没查成，不能说抖音只给到这档"""
        from yt_dlp.networking.exceptions import HTTPError
        own, high, reply = _gear(1280, 720, 30, 0, 1300), _gear(1920, 1080, 30, 0, 1900), self.ex.DouyinShareIE._request_webpage

        def item(aid):
            whole = self.item(aid)
            return {**whole, 'video': {**whole['video'], 'play_addr': {**own['play_addr'], 'uri': 'v' + aid}, 'bit_rate': gears}}

        def request(ie, req, *a, **k):
            if 'snssdk' in req.url and how:
                raise self.ex.ExtractorError(f'Unable to download webpage: {how}', cause=how)
            return reply(ie, req, *a, **k)
        self.GEARS = [own, high]
        self.enterContext(mock.patch.object(self.ex, '_known_douyin_item', item))
        self.enterContext(mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', request))
        self.enterContext(mock.patch.object(self, 'item', lambda aid, real=self.item: {**real(aid), 'video': {**real(aid)['video'], 'bit_rate': gears}}))
        often = HTTPError(mock.Mock(status=429, reason=''))
        for how, gears, want in [(how, *x) for how in (None, often) for x in (([high], ['720p', '1080p-h264']), ([own], ['720p']))]:
            self.done()
            self.dd._seen.clear()
            self.ex._douyin_pace.entry = 0.0
            with self.subTest(how=how, want=want):
                got = self.extract(WORK.format('812'), slow=True)['formats']
                self.assertEqual([f['format_id'] for f in got], want)
                self.assertEqual((got[-1]['vd_unconfirmed'], got[-1]['vd_all_there_is']), ('timeout' if how else 'verify', False))
        for how, want in ((None, '抖音要求人机验证'), (often, '429')):       # 网页打开了，一档也没列：说明不了没有更高的，不能悄悄给低清
            self.done()
            self.dd._seen.clear()
            self.ex._douyin_pace.entry, gears = 0.0, []
            with self.subTest('一档也没列', how=how), self.assertRaisesRegex(self.ex.ExtractorError, want):
                self.extract(WORK.format('812'), slow=True)

    def test_list_may_say_less(self):
        """主页、合集的列表里写着的各档可能不全。播放入口答不上来、列表里又没有更高的：打开作品自己的网页看了才算，不能凭列表就当成只有这么清楚。
        播放入口都答了（头一次没连上、再问就答了的也是）、列表里写的一样清楚的，照旧不用打开"""
        from yt_dlp.networking.exceptions import HTTPError
        low, own, high, reply = _gear(1024, 576, 30, 0, 900), _gear(1280, 720, 30, 0, 1300), _gear(1920, 1080, 30, 0, 1900), self.ex.DouyinShareIE._request_webpage
        fast = _gear(1280, 720, 60, 1, 1500)

        def item(aid):
            whole = self.item(aid)
            return {**whole, 'video': {**whole['video'], 'play_addr': {**own['play_addr'], 'uri': 'v' + aid}}}

        def request(ie, req, *a, **k):
            if 'snssdk' in req.url and how is not None:
                if left := how.get(re.search(r'ratio=(\w+)', req.url)[1]):
                    raise self.ex.ExtractorError('Unable to download webpage', cause=HTTPError(mock.Mock(status=left.pop(), reason='')))
                req = self.ex.Request(low['play_addr']['url_list'][0] if 'ratio=540p' in req.url else req.url.replace('ratio=default', 'ratio=1080p'))        # default 和 1080p 是同一份
            return reply(ie, req, *a, **k)
        self.GEARS = [low, own, high, fast]
        self.enterContext(mock.patch.object(self.ex, '_known_douyin_item', item))
        self.enterContext(mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', request))
        self.enterContext(mock.patch.object(self, 'item', lambda aid, real=self.item: {**real(aid), 'video': {**real(aid)['video'], 'bit_rate': page}}))

        def says(status, *ratios, times=9):
            return {r: [status] * times for r in ratios}
        often = ('540p', '720p', '1080p', 'default')
        for how, listed, page, want, opened in (                                # how：播放入口的哪一档怎么答，没写的好好答；None = 一开始就要验证
                (says(429, *often), [own], [own, high], ['720p', '1080p-h264'], 1),         # 列表里只写到 720p，其实有 1080p
                (says(429, *often), [own], [own], ['720p'], 1),                             # 真的只有 720p
                (says(429, *often), [own, high], [own, high], ['720p', '1080p-h264'], 0),   # 列表里写着更高的：用它，不用打开
                (says(403, '1080p', 'default'), [own], [own, high], ['540p', '720p', '1080p-h264'], 1),         # 清楚的那两档一直不给：不算答全了
                (None, [own], [own, high], ['720p', '1080p-h264'], 1),          # 一开始就拦着：核实好的 720p 留着
                (None, [], [own, fast], ['720p', '720p60-h265'], 1),            # 一样清楚、60 帧的不能丢
                (None, [low], [low], ['720p'], 1),                              # 网页给的还不如手里的
                ({}, [low], [own, high], ['540p', '720p', 'default'], 1),       # 播放入口都答了，列表里写的还没有它清楚：显然不全
                ({}, [own, high], [own, high], ['540p', '720p', 'default'], 0),
                (says(502, '1080p', times=1), [own, high], [own, high], ['540p', '720p', 'default'], 0)):
            self.done()
            self.dd._seen.clear()
            self.dd.keep({**self.item('812'), 'video': {**self.item('812')['video'], 'bit_rate': listed}})
            self.tabs.clear()
            self.ex._douyin_pace.entry, self.play_shut = 0.0, how is None
            with self.subTest(how=str(how), listed=len(listed), page=len(page)):
                got = self.extract(WORK.format('812'), slow=True)['formats']
                self.assertEqual(([f['format_id'] for f in got], len(self.tabs)), (want, opened))

    def test_as_clear_as_the_original(self):
        """原片就 720p，列表自带的就是它：播放入口拦着也不用去开作品的网页。那个网页也要验证的话，白开一次会把刚做好的验证作废，后面排着的全停住"""
        own = _gear(1280, 720, 30, 0, 1300)

        def item(aid):
            whole = self.item(aid)
            return {**whole, 'video': {**whole['video'], 'width': 1280, 'height': 720, 'play_addr': {**own['play_addr'], 'uri': 'v' + aid}}}
        self.GEARS, self.gate = [own], 'yes'
        self.enterContext(mock.patch.object(self.ex, '_known_douyin_item', item))
        self.done()
        for aid in ('812', '813'):
            got = self.extract(WORK.format(aid), slow=True)['formats']
            self.assertEqual([(f['format_id'], f.get('vd_unconfirmed')) for f in got], [('720p', None)])
        self.assertEqual((self.tabs, human_check.verified('douyin.com')), ([], True))

    def test_list_comes_first(self):
        """分享页拦着，去看作品自己的网页：网页先要到的是带着它的列表，要接着等它自己的详情。以前看到列表就走，手里没有作品的信息，说成「可能已删除」。
        它自己的详情一直不来的，说的还是要验证"""
        real = self.dc.open_tab

        def tab(url, cookies, watch):
            t = real(url, cookies, watch)
            rows = json.dumps({'status_code': 0, 'aweme_list': [self.item('812'), self.item('813')]})
            t.got = [*(t.got if t.aid == '812' else ()), None, ('https://www-hj.douyin.com/aweme/v1/web/mix/aweme/?mix_id=7', 200, rows)]       # 从后往前取
            return t
        self.enterContext(mock.patch.object(self.dc, 'open_tab', tab))
        self.refused()
        self.done()
        self.assertEqual(self.parse(), ('标题812', self.ALL))
        self.refused('813')
        self.assertEqual([a for a, _ in self.tabs], ['812', '813'])

    def test_page_is_opened_once(self):
        """分享页拦着，刚打开过作品的网页，它一档也没写：早先的列表里只写着低的，也不为这个再开一次"""
        self.refused()
        self.done()
        self.play_shut = False
        bare, low = self.item('812'), self.item('812')
        bare['video']['bit_rate'], low['video']['bit_rate'] = [], self.GEARS[2:]
        self.dd.keep(low)
        self.gone = {'812': {'aweme_detail': bare}}
        self.assertEqual((self.parse(), len(self.tabs)), (('标题812', ['720p', '1080p']), 1))

    def test_page_not_opened_is_not_gone(self):
        """分享页验证过了还拦着，要看作品自己的网页，它这次没给、正歇着没有打开：说的还是要验证。
        早先从前一集的网页里记下过这一集有哪几档，不等于这次看到了，不能说成作品没有了"""
        self.done()
        self.dd.keep(self.item('813'))
        self.dd.rest('timeout', 60)
        self.refused('813')
        self.dd.wake()
        self.gate = 'yes'
        self.refused('813')
        self.gate = ''
        self.done()
        self.assertEqual(self.parse('813')[0], '标题813')

    def test_entry_still_shut_on_the_way(self):
        """下到一半要重新解析，验证过了播放入口还拦着：网页给得出的照样列着，说不定原来选的就在里面；记着有要验证的，没有的话才说得出原因、才有「去验证」"""
        self.share_shut = False
        self.done()

        def again(want):
            with core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger(), 'skip_download': True, 'vd_want': {want: None}}) as ydl:
                info = self.ex.DouyinShareIE(ydl)._real_extract(WORK.format('812'))
                return info['vd_shut'], '2160p60-h265' in [f['format_id'] for f in info['formats']]
        for want in ('720p', 'default', 'original', '2160p60-h265'):
            self.assertEqual(again(want), (True, True), want)

    def test_verified_while_waiting(self):
        """排着等名额的时候用户把验证做完了：轮到时带着刚做好的去问，不是解析开始时的那个。不然白问一次，刚做好的还被算成不管用"""
        share, play, seen = self.ex.DouyinShareIE._download_webpage, self.ex.DouyinShareIE._request_webpage, []

        def only_new(real):
            def ask(ie, req, *a, **k):
                url = getattr(req, 'url', req)
                who = {n: m.value for n, m in ie._get_cookies(url).items()}.get('ttwid')
                if 'iesdouyin' in url or 'snssdk' in url:
                    seen.append(('分享页' if 'share' in url else '播放入口', who))
                self.share_shut = self.play_shut = who != 'new'
                return real(ie, req, *a, **k)
            return ask

        def wait(*_a, **_k):
            waits.pop()()
        self.enterContext(mock.patch.object(self.ex.DouyinShareIE, '_download_webpage', only_new(share)))
        self.enterContext(mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', only_new(play)))
        for name, first, waits in (('分享页', '_douyin_pace', [self.done]), ('播放入口', '_entry_pace', [self.done])):
            with self.subTest(name), mock.patch.object(getattr(self.ex, first), 'wait', wait):
                waits[:0] = [lambda: None] * 9
                human_check.drop()
                seen.clear()
                known = self.item if first == '_entry_pace' else lambda _aid: None
                with mock.patch.object(self.ex, '_known_douyin_item', known), mock.patch.object(self.ex, '_douyin_visitor', {'ttwid': 'old'}):
                    self.assertEqual(self.parse(slow=True)[1], ['720p', '1080p', '2160p60-h265'])
                self.assertEqual((seen[0], {who for _at, who in seen}, human_check.verified('douyin.com')), ((name, 'new'), {'new'}, True))

    def test_another_network(self):
        """换了网络（切到流量、换了 Wi-Fi）：在原来那个网络上被拦的不算数了，不用等它歇完，也不用用户再点什么。问不到现在用的是哪个网络的，当没换"""
        with mock.patch.object(self.ex, '_outlet', lambda: at):
            at = '192.168.1.5'
            self.refused()
            self.dd.rest()
            for at in ('192.168.1.5', ''):
                self.refused('813')
            self.assertEqual((len(self.shares), self.dd.shut()), (1, True))
            self.share_shut, self.play_shut, at = False, False, '10.20.30.40'
            self.assertEqual((self.parse('813')[0], self.dd.shut()), ('标题813', False))
            # 快手、作者主页、合集列表也一样
            self.ex._kuaishou_pace.blocked = self.ex._douyin_pace.blocked = self.now + 60
            for at, ie, url in (('10.20.30.41', self.ex.KuaishouShareIE, 'https://www.kuaishou.com/short-video/3x1'), ('10.20.30.42', self.ex.DouyinUserIE, 'https://www.douyin.com/user/MS4w'),
                                ('10.20.30.43', self.ex.DouyinMixIE, 'https://www.douyin.com/collection/76')):
                self.ex._kuaishou_pace.blocked = self.ex._douyin_pace.blocked = self.now + 60
                with core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger()}) as ydl, contextlib.suppress(Exception), \
                        mock.patch.object(ie, '_download_webpage', side_effect=RuntimeError), mock.patch.object(ie, '_download_webpage_handle', side_effect=RuntimeError), \
                        mock.patch('app.douyin_posts.first', side_effect=RuntimeError('x')):
                    ie(ydl)._real_extract(url)
                self.assertEqual((self.ex._kuaishou_pace.blocked, self.ex._douyin_pace.blocked), (0, 0), url)
            self.done()                     # 刚验证过又被拦，说多半是限制了这个网络；换了一个就不能这么说了，在这里还没做过。接过来的照样带着
            self.assertTrue(human_check.recently('douyin.com'))
            at = '10.20.30.44'
            self.now += 1
            self.ex._look_around()
            self.assertEqual((human_check.recently('douyin.com'), human_check.verified('douyin.com')), (False, True))
            self.now += 3000                # 换来换去，接过来的也还是能用一个小时
            for _ in range(9):
                core.moved()
            self.assertEqual((human_check.verified('douyin.com'), len(human_check.cookies()) > 0), (True, True))

    def test_new_route_forgets_old_waits(self):
        """真正换网清掉旧网络的等待，不改用户间隔，新队第一个立即开始，后面继续限速。"""
        from app import pacing
        url, site = WORK.format('812'), 'douyin.com'
        with mock.patch.dict(pacing._lines, clear=True):
            self.assertEqual(pacing.turn(url, site, 12, 30), 0)
            self.assertGreater(pacing.turn(url, site, 12, 30), 10)
            self.ex._was_at = '192.168.1.4'
            self.ex._entry_pace.next = self.ex._douyin_pace.next = self.now + 60
            self.ex._douyin_pace.blocked = self.now + 60
            self.dd.rest()
            core.moved()
            self.assertEqual((self.ex._entry_pace.next, self.ex._douyin_pace.next, self.ex._douyin_pace.blocked, self.dd.shut()), (0, 0, 0, False))
            self.assertEqual(pacing.turn(url, site, 12, 30), 0)
            self.ex._look_around()                     # 系统已经报过换网，解析第一张时再看本机地址不能清第二次
            self.assertGreater(pacing.turn(url, site, 12, 30), 10)

    def test_moved_before_the_first_turn(self):
        """电脑上没有手机的网络回调，等间隔之前就要看用的是哪条线路。"""
        from app import pacing
        url, site = WORK.format('812'), 'douyin.com'
        with mock.patch.dict(pacing._lines, {site: [time.monotonic() + 30, 8]}, clear=True):
            self.ex._was_at = '192.168.1.4'
            self.assertEqual(pacing.turn(url, site, 12, 30), 0)
            self.assertGreater(pacing.turn(url, site, 12, 30), 10)

    def test_which_network(self):
        """问系统走哪条路，不发东西出去。没有 IPv4 的看 IPv6，都没有、问不了的是空的"""
        for works, want in (((socket.AF_INET, socket.AF_INET6), '4'), ((socket.AF_INET6,), '6'), ((), '')):
            def door(family, _kind):
                s = mock.MagicMock()
                s.__enter__.return_value = s
                s.connect.side_effect = None if family in works else OSError('没有网络')         # noqa: B023
                s.getsockname.return_value = ('4' if family == socket.AF_INET else '6', 1)
                return s
            with mock.patch.object(socket, 'socket', side_effect=door) as made:
                self.assertEqual(self.outlet(), want)
            self.assertTrue(all(c.args[1] == socket.SOCK_DGRAM for c in made.call_args_list))

    def test_only_the_entry_is_shut(self):
        """分享页的数据早就有了（合集里的），拦着的是播放入口：现在去问也一定没成。只是分享页拦着的，不影响有数据的"""
        self.ex._douyin_items['813'] = self.now, self.item('813')
        url, new = WORK.format('813'), WORK.format('814')
        self.ex._douyin_pace.blocked = self.now + 60
        self.assertEqual([self.ex.shut(u) for u in (url, new)], [False, True])
        self.ex._douyin_pace.entry = self.now + 60
        self.assertEqual([self.ex.shut(u) for u in (url, new)], [True, True])
        self.ex._douyin_pace.blocked = 0
        self.assertEqual([self.ex.shut(u) for u in (url, new)], [True, True])
        self.done()                                             # 验证过了，有作品的网页可以看
        self.ex._douyin_pace.entry = self.now + 60
        with mock.patch.object(self.ex, 'page_fetch', lambda *a: None):
            self.assertEqual([self.ex.shut(u) for u in (url, new)], [False, False])

    def test_queue(self):
        """排着队的：正要验证的马上说原因；验证过了就照平常的快慢来"""
        from app import pacing
        self.refused()
        url = WORK.format('813')
        self.assertTrue(self.ex.shut(url))
        self.done()
        self.ex._douyin_pace.blocked = self.now + 60            # 分享页又拦了一下
        self.assertEqual([self.ex.shut(u) for u in (url, 'https://www.douyin.com/user/a')], [False, False])
        with mock.patch.object(self.ex, 'page_fetch', None):    # 后台网页关掉了：作品去不了，主页照样能开
            self.assertEqual([self.ex.shut(u) for u in (url, 'https://www.douyin.com/user/a')], [True, False])
        self.assertTrue(pacing.gap('douyin.com', 80, 0) > 0)


class GatePageTest(_Clean):
    """从网页里找视频时，后台会让网页自己播放起来。停在人机验证上的不碰：那要用户自己点"""

    # 真的验证页的标题；普通标题里也常有这几个字
    GATES = ('Just a moment...', 'Attention Required! | Cloudflare', '验证码中间页', '百度安全验证', 'Verify you are human', 'Verifying you are human. This may take a few seconds.',
             'Checking your browser before accessing a.example', 'Checking if the site connection is secure', 'Are you a robot?', 'Bloomberg - Are you a robot?', 'Are you human?',
             'Please verify you are human', 'Please verify that you are a human', 'Verify you are not a robot', "Verifying that you're not a bot", 'Verifying your browser...', 'Checking your connection', 'Checking your connection...',
             'Verifying your browser, please wait...', 'Verifying your browser... Please wait', 'Verifying your browser. This may take a few seconds.', 'Checking your connection, please wait', '请稍后…',
             'Please verify your browser', 'Please verify your browser before accessing this site', 'Please verify that you are not an automated bot', 'Vercel Security Checkpoint', 'Security Check Required | a.example',
             'Captcha Interception', 'Human Verification', 'Access to this page has been denied.', 'One moment, please...',
             '请稍候…', '请稍等...', '人机验证', '滑动验证页面', '请输入验证码', 'Access denied | a.example used Cloudflare to restrict access', 'Security Check')
    PLAIN = ('Please verify your browser settings', 'Verifying Your Browser Extensions Are Safe', '请稍后再试一次', 'Please verify your browser is up to date', 'Please verify your browser supports HTML5 video', 'Please verify your connection and try again', 'Please verify that you are connected to the Internet', 'Verify you are using the latest version',
             'Who Are You: School 2015 Episode 3', 'Where Are You Now - Official Video', 'Are You the One? S01E03', 'How Are You Bread EP02', '短信验证码登录怎么做 第 3 课',
             'Are You Human Too? Episode 5', 'Just a Moment (feat. Quan) - Official Video', 'Checking Your Email Like a Pro', 'Checking Your Connection Speed on Windows 11', '精彩马上开始，请稍候 - 第 8 集',
             '微信安全验证怎么解除_某某教程网', 'Security Checkpoint Simulator Gameplay', 'Airport Security Checkpoint fight caught on camera', 'Security Check Required Reading EP3', 'Human Verification Is Broken - Ep 12', 'One Moment, Please Mr. Postman', 'Captcha Interception Explained')

    def test_titles(self):
        """标题说的是验证页，才算停在人机验证上。剧名、教程名里带着「are you」「验证码」的不算：以前算了，视频找不到，同一个网站排着的还全跟着停住"""
        from app import explain
        self.assertEqual([t for t in self.GATES if not explain.gated(t)], [])
        self.assertEqual([t for t in self.PLAIN if explain.gated(t)], [])

    @needs_program('node')
    def test_works_about_it(self):
        """作品的标题里正好有「安全验证」这几个字：打开的是作品，不是验证页。以前抖音的评论永远抓不了，刚做好的验证也被作废"""
        from app import douyin_comments, explain
        for js in (douyin_comments.CAPTCHA, explain.gate_script()):
            page = '''const document = {title: '', querySelectorAll: () => []};
                console.log(JSON.parse(process.argv[1]).map(t => { document.title = t; return %s; }).join());''' % js
            titles = ['微信安全验证怎么解除 - 抖音', '微信安全验证怎么解除 - 快手', '微信安全验证怎么解除_某某教程网', '普通的视频 - 抖音', '安全验证', '验证码中间页', '抖音安全验证']
            got = subprocess.run([PROGRAMS['node'], '-e', page, json.dumps(titles)], capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual((got.stdout.strip(), got.stderr), (',,,,yes,yes,yes', ''))

    @needs_program('node')
    def test_no_autoplay_on_a_gate(self):
        from app import sniffer
        page = '''const clicked = []; const box = {dataset: {}, closest: () => null, click: () => clicked.push(1),
                getBoundingClientRect: () => ({width: 300, height: 300, right: 400, bottom: 400})};
            const [, title, captcha, video] = process.argv;
            const document = {title, querySelector: s => /video/.test(s) && video ? box : null,
                querySelectorAll: s => /play/.test(s) || /captcha/.test(s) && captcha ? [box] : []};
            const getComputedStyle = () => ({visibility: 'visible'});
            const got = titles => titles.map(t => { clicked.length = 0; box.dataset = {}; document.title = t; const n = %s; return clicked.length; });
            console.log(got(JSON.parse(title)).join(''));''' % sniffer.autoplay_js()
        # 网页里已经有视频的，标题再像也照样播放；弹着验证的小窗口的不碰
        for titles, captcha, video, want in ((self.PLAIN, '', '', 1), (self.GATES, '', '', 0), (self.GATES[:2], '', 'v', 1), (['标题 - 抖音'], 'x', '', 0), (['标题 - 抖音'], 'x', 'v', 0)):
            with self.subTest(titles[0], captcha=captcha, video=video):
                got = subprocess.run([PROGRAMS['node'], '-e', page, json.dumps(titles), captcha, video], capture_output=True, text=True, encoding='utf-8', timeout=30)
                self.assertEqual((got.stdout.strip(), got.stderr), (str(want) * len(titles), ''))

    def test_frames_of_a_gate(self):
        """网页里嵌着的小窗口各跑各的脚本，看不到外面的标题：外面停在验证上的，里面的也不碰"""
        from app import sniffer
        sn, asked = sniffer.Sniffer('https://a.com/1', headless=True), []
        sn.running, sn._root, sn._b = True, {'frame': 'page', 'page': 'page'}, mock.Mock()

        def call(_name, _args, session, timeout):
            asked.append(session)
            return {'result': {'value': 'gate' if gate and session == 'page' else 1}}
        sn._b.cdp.call = call
        for gate, want in ((False, (2, ['page', 'frame'])), (True, (0, ['page']))):
            asked.clear()
            self.assertEqual((sn.autoplay(), asked), want)


# 被拦以后怎么换一个网络：要说到具体重启什么（机主 2026-12-28 提的）。手机连着 Wi-Fi 时重启手机没有用，两种分开说
CHANGE = {False: '换一个网络（重启路由器多半会换 IP，也可以连手机热点）', True: '换一个网络（用流量的重启手机，用 Wi-Fi 的重启路由器，多半会换 IP）'}


class StopTheRestTest(unittest.TestCase):
    def test_which_failures(self):
        """一次解析很多个时，哪些没成说明后面的也一样：要人机验证的一个就停，说太频繁、抖音不给数据的连着两个才停，别的只是这一个的事"""
        from app import explain
        from app.config import Settings

        def level(url, raw):
            why = explain.explain(url, core.friendly_error(Exception(raw), url)[0], raw, Settings(), check=lambda *_a, **_k: mock.Mock(state=explain.OK, text=''))
            return explain.stops(why)
        ours = 'https://www.douyin.com/video/1'
        for want, url, raw in ((2, ours, '抖音要求人机验证（这个网络解析得太频繁了）：过一个小时左右，或者换一个网络再试'),
                               (2, 'https://v.kuaishou.com/a', '快手要求人机验证（这个网络解析得太频繁了）：过一个小时左右，或者换一个网络再试'),
                               (1, ours, '抖音这次没有给出作品数据，过一会儿再试'), (1, 'https://www.bilibili.com/video/BV1', 'HTTP Error 412: Precondition Failed'),
                               (1, 'https://a.com/1', 'HTTP Error 429: Too Many Requests'), (1, 'https://www.pixiv.net/artworks/1', 'Pixiv 请求过于频繁，请稍后再试'),
                               (1, 'https://space.bilibili.com/1', '读取 B站 列表失败：B站暂时限制了访问（请求太频繁），过一会儿再试'), (0, ours, '抖音未返回作品数据（可能已删除或设为私密）'),
                               (1, ours, '无法获取视频地址'), (0, 'https://a.com/1', 'HTTP Error 404: Not Found'), (0, ours, 'timed out'), (0, ours, explain.PAID), (0, ours, explain.NO_FILE)):
            with self.subTest(raw):
                self.assertEqual(level(url, raw), want)

    def test_phone_is_told(self):
        """手机上停不停也照这个数：B站 列表、Pixiv 是自己读的，不经过解析内核，一样要给。一起加进来的，每个都写着是哪个网站的"""
        self.enterContext(mock.patch.object(sys, 'path', [BRIDGE, *sys.path]))
        import android_bridge as b
        import bridge_parse
        self.enterContext(mock.patch.object(b, '_core', core))
        parse = lambda url: json.loads(b.parse(url, False))         # noqa: E731
        pixiv, bili = ('_pixiv_result', 'https://www.pixiv.net/artworks/1'), ('_bili_list_result', 'https://space.bilibili.com/1')
        for (name, url), want, text in ((pixiv, 1, 'Pixiv 请求过于频繁，请稍后再试'), (pixiv, 0, 'Pixiv 作品不存在'),
                                        (bili, 1, '读取 B站 列表失败：B站暂时限制了访问（请求太频繁），过一会儿再试')):
            with self.subTest(text), mock.patch.object(bridge_parse, name, return_value={'error': text}):
                self.assertEqual(parse(url)['stop'], want)
        with mock.patch.object(bridge_parse, '_pixiv_result', return_value={'key': 'k'}):
            self.assertEqual(parse('https://www.pixiv.net/artworks/1'), {'key': 'k'})
        from app import douyin_posts
        for block, want in (('limit', 1), ('private', 0), ('timeout', 0)):      # 作者主页是打开了，一个作品都没给
            self.assertEqual(bridge_parse._phone_posts({'posts': {'note': douyin_posts._MESSAGES[block], 'next': 0}})['stop'], want, block)
        self.assertEqual(bridge_parse._phone_posts({'posts': {'note': '', 'next': 2}}), {'note': '', 'next': 2})
        urls = ['https://v.douyin.com/a/', 'https://www.iesdouyin.com/share/video/1/', 'https://qishui.douyin.com/s/a/', 'https://v.kuaishouapp.com/a']
        self.assertEqual([row[2] for row in json.loads(b.plan_batch(json.dumps(urls)))], ['douyin.com', 'douyin.com', 'qishui.douyin.com', 'kuaishou.com'])
        self.assertEqual(json.loads(b.plan_batch(json.dumps(urls[:1]))), [['', 0, 'douyin.com', 0]])
        works = ['https://www.douyin.com/video/1', 'https://www.douyin.com/video/2', 'https://www.douyin.com/note/3', *urls]
        known = {'2': dict(video={}), '3': dict(images=[1])}
        ex = core.yt().extractors
        with mock.patch.object(ex, '_known_douyin_item', known.get):          # 信息手里有了的不用跟着停；播放入口也拦着，就剩图文
            self.assertEqual(json.loads(b.at_hand(json.dumps(works))), works[1:3])
            with mock.patch.object(ex._douyin_pace, 'entry', time.monotonic() + 9):
                self.assertEqual(json.loads(b.at_hand(json.dumps(works))), works[2:3])

    def test_which_site(self):
        """一起停的是同一个网站的：分享短链、手机上的域名都算。汽水音乐在抖音的域名下面，不是一回事"""
        from app import pacing
        self.assertEqual([pacing.site(u) for u in ('https://v.douyin.com/a/', 'https://www.iesdouyin.com/share/video/1/', 'https://qishui.douyin.com/s/a/', 'https://v.kuaishouapp.com/a',
                                                   'https://m.gifshow.com/fw/photo/3x', 'https://b23.tv/a', 'https://[bad')],
                         ['douyin.com', 'douyin.com', 'qishui.douyin.com', 'kuaishou.com', 'kuaishou.com', pacing.site('https://b23.tv/b'), ''])


class VerifyWordsTest(_Clean):
    """失败的卡片上：说清楚、给「去验证」"""

    def why(self, url, msg):
        from app import explain
        return explain.explain(url, msg, msg, None, check=lambda *_a, **_k: None)

    def test_card(self):
        from app import explain as e, help_guide
        for url, msg, head, page in (
                ('https://v.douyin.com/a/', '抖音要求人机验证（这个网络解析得太频繁了）：过一个小时左右，或者换一个网络再试', '抖音要求人机验证', SHARE.format(1)),
                ('https://www.douyin.com/user/abc', '抖音主页要求人机验证，已停止读取，请在抖音完成验证后再试', '抖音主页要求人机验证', 'https://www.douyin.com/user/abc'),
                ('https://v.kuaishou.com/a', '快手要求人机验证（这个网络解析得太频繁了）：过一个小时左右，或者换一个网络再试', '快手要求人机验证', 'https://m.gifshow.com/fw/photo/3x'),
                ('https://v.kuaishou.com/a', '快手要求人机验证，请稍后重试', '快手要求人机验证', 'https://m.gifshow.com/fw/photo/3x')):        # 2.9.8 存下来的任务是这么写的
            human_check._done.clear()
            human_check.met(page)
            for phone in (False, True):
                with self.subTest(url, phone=phone), mock.patch.object(e, 'PHONE', phone):
                    w = self.why(url, msg)
                    self.assertEqual((w.head, w.act, w.site, w.page, w.dead, w.help), (head, e.VERIFY, human_check.key_of(url), page, False, help_guide.VERIFY))
                    self.assertIn('点「去验证」，在打开的' + ('网页' if phone else '浏览器窗口'), w.body)
                    self.assertNotIn('浏览器窗口' if phone else '右上角', w.body)
                    self.assertIn(CHANGE[phone], w.body)
            human_check.passed(human_check.key_of(url), [_cookie('ttwid', 'x', '.' + human_check.key_of(url))])
            w = self.why(url, msg)
            self.assertIn('刚才已经验证过了', w.body)
            self.assertIn(CHANGE[False], w.body)
            self.assertEqual((w.act, w.page), (e.VERIFY, page))
        self.assertEqual(self.why('https://www.douyin.com/user/abc', '抖音主页需要登录才能查看更多，请在「网站登录」里登录抖音后重新解析').act, e.LOGIN)

    def test_words_beside_the_button(self):
        """「没查到更高的清晰度」那一行、失败的任务，旁边都有「去验证」：话里也说一声。core 的原话不提，AI 助手那边没有这个按钮"""
        from app import explain as e
        row = {'formats': [{'vd_unconfirmed': 'verify'}], 'vd_source_side': 2160}
        with self.assertRaises(Exception) as douyin:
            core.yt().extractors._Pace(1, 0).captcha()
        do = '点「去验证」自己做一下，或者过一个小时左右、' + CHANGE[False]
        for plain, said in ((core.preview_note(row), f'作者传的是 4K，抖音的网页要人机验证，这次没查到。{do}再查'),
                            (str(douyin.exception), f'抖音要求人机验证（这个网络解析得太频繁了）：{do}再试'),
                            (str(douyin.exception).replace('抖音', '快手'), f'快手要求人机验证（这个网络解析得太频繁了）：{do}再试'),
                            ('抖音主页暂时无法读取，请稍后重试',) * 2):
            self.assertNotIn('去验证', plain)
            self.assertEqual(e.offer(plain), said)
        self.enterContext(mock.patch.object(sys, 'path', [BRIDGE, *sys.path]))
        import android_bridge as b
        self.enterContext(mock.patch.multiple(b, _core=core, _plain_error=None))
        self.enterContext(mock.patch.object(core, 'friendly_error', core.friendly_error))
        self.enterContext(mock.patch.object(e, 'PHONE', True))
        b._use_android_error_hints()
        self.assertIn(do.replace(CHANGE[False], CHANGE[True]), core.friendly_error(douyin.exception)[0])             # 手机上失败的下载写的是这一句

    def test_phone_gets_the_page(self):
        """手机点「去验证」：打开拦人的那个网页，没有记下来的打开链接本身；怎么看出还停在验证上，和电脑版认的一样"""
        self.enterContext(mock.patch.object(sys, 'path', [BRIDGE, *sys.path]))
        import android_bridge as b
        from app import explain as e
        self.enterContext(mock.patch.object(b, '_core', core))
        got = b._failed(e.Why('抖音要求人机验证', '怎么办', e.VERIFY, 'douyin.com', SHARE.format(1)), '原文', mock.Mock(warnings=[]))
        self.assertEqual((got['act'], got['site'], got['page']), ('verify', 'douyin.com', SHARE.format(1)))
        start = lambda site, url: json.loads(b.verify_start(site, url))         # noqa: E731
        self.assertEqual(start('douyin.com', 'https://v.douyin.com/a/')['page'], 'https://v.douyin.com/a/')
        human_check.met(SHARE.format(1))
        human_check.met(SHARE.format(2))
        self.assertEqual([start('douyin.com', u)['page'] for u in ('https://v.douyin.com/a/', SHARE.format(1))], [SHARE.format(2), SHARE.format(1)])
        self.assertEqual(start('a.com', 'https://a.com/1'), {'page': 'https://a.com/1', 'look': e.gate_script()})
        self.assertIn(e._GATE_RE.pattern, e.gate_script())
        human_check._page.clear()                       # 重开以后：内存里没有了，卡片上记着的还在，不能打开别的卡片的
        human_check.met(SHARE.format(2))
        self.assertEqual(json.loads(b.verify_start('douyin.com', 'https://v.douyin.com/a/', WORK.format(1)))['page'], WORK.format(1))
        rows = {'douyin.com': {'s_v_web_id': 'here'}, 'iesdouyin.com': {'s_v_web_id': 'there'}}
        self.assertEqual(json.loads(b.verified('douyin.com', json.dumps(rows), WORK.format(1))), {})
        self.assertEqual({c.domain: c.value for c in human_check.cookies()}['.snssdk.com'], 'here')          # 接过来的访客编号，照打开的这个网页的算

    def test_phone_gate_met_later(self):
        """手机上视频是解析好的，后来才碰到人机验证（点「选集」、「再查一次」）：也给「去验证」，也知道是哪个网页"""
        self.enterContext(mock.patch.object(sys, 'path', [BRIDGE, *sys.path]))
        import android_bridge as b
        self.enterContext(mock.patch.object(b, '_core', core))
        said = '抖音要求人机验证（这个网络解析得太频繁了）：过一个小时左右，或者换一个网络再试'
        lazy = 'https://www.iesdouyin.com/share/mix/detail/7/'
        info = {'extractor_key': 'DouyinShare', 'webpage_url': WORK.format(1), 'vd_source_side': 2160,
                'formats': [{'format_id': '1080p', 'width': 1920, 'height': 1080, 'vd_unconfirmed': 'timeout'}]}
        key = b.results.remember((info, []), {'kind': '合集', 'entries': None, 'lazy': lazy})
        self.addCleanup(b.release_result, key)
        with mock.patch('app.collection.load_lazy', side_effect=RuntimeError('网络断了')):
            self.assertEqual(json.loads(b.collection_entries(key)), {'error': '网络断了', 'site': '', 'page': ''})
        human_check.met(lazy)
        with mock.patch('app.collection.load_lazy', side_effect=RuntimeError(said)):
            got = json.loads(b.collection_entries(key))
        self.assertEqual((got['site'], got['page']), ('douyin.com', lazy))
        self.assertIn('要求人机验证', got['error'])
        self.assertIn('可以再查一次', core.preview_note(info))
        self.assertIn('点「去验证」', b.mark_unseen(key, 'verify', WORK.format(1)))
        self.assertEqual((core.unseen(info), core.gate(info)), ('verify', WORK.format(1)))
        self.assertIn('可以再查一次', b.mark_unseen(key, 'timeout', ''))           # 做完了验证再查，这次只是一时没拿到
        self.assertEqual((core.unseen(info), core.gate(info)), ('timeout', ''))
        whole = b.results.remember((dict(info, formats=[{'format_id': 'original'}]), []))          # 不是没查全的（登录 B站 后重新解析的那些）：不动
        self.addCleanup(b.release_result, whole)
        self.assertEqual((b.mark_unseen(whole, 'verify', WORK.format(1)), b.mark_unseen('没有这个', 'verify', '')), ('', ''))

    def test_phone_hands_over(self):
        """手机的网页组件只给名字和内容：抖音、快手的只放在内存里，不存成登录"""
        self.enterContext(mock.patch.object(sys, 'path', [BRIDGE, *sys.path]))
        import android_bridge as b
        self.enterContext(mock.patch.object(b, '_core', core))
        with mock.patch.object(b._part_login, '_save_site') as save:
            for logged in (False, True):
                rows = {'douyin.com': {'ttwid': 'a', 's_v_web_id': 'v', '__ac_nonce': 'n', 'UIFID': 'u', **({'sessionid': 'secret'} if logged else {})},
                        'iesdouyin.com': {'ttwid': 'b'}}
                self.assertEqual(json.loads(b.verified('douyin.com', json.dumps(rows), WORK.format(1))), {})
                self.assertTrue(human_check.verified('douyin.com'))
                names = {(c.domain, c.name) for c in human_check.cookies()}
                self.assertEqual({n for _, n in names}, {'ttwid', 's_v_web_id'} | ({'UIFID'} if not logged else set()))
                self.assertIn(('.iesdouyin.com', 'ttwid'), names)
            human_check.forget('douyin.com', 'ttwid')
            human_check.drop()
            self.assertIn('没有读到', json.loads(b.verified('douyin.com', 'null', WORK.format(1)))['error'])       # 什么都没有拿到（网页没打开）：不能当成做过了
            self.assertFalse(human_check.verified('douyin.com'))
        save.assert_not_called()
        self.assertGreater(time.time(), 0)
