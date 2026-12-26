"""人机验证放进软件里，由用户自己点（X-197）：做完以后带着访客 Cookie 接着解析。假的抖音，不联网。"""
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from app import core, human_check
from testkit import PROGRAMS, needs, needs_program, BRIDGE
from . import _TMP
from .sites import _gear
from .support import _cookie

GATE = '<html><title>验证码中间页</title></html>'
SHARE, WORK = 'https://www.iesdouyin.com/share/video/{}/', 'https://www.douyin.com/video/{}'


class _Clean(unittest.TestCase):
    """每个用例从没验证过开始；时间用假的"""

    def setUp(self):
        self.now = 1000.0
        clock = mock.Mock(monotonic=lambda: self.now)
        self.enterContext(mock.patch.multiple(human_check, _page={}, _done={}, _jar={}, time=clock))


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
        """像是登录的一条都不接：快手没有专门的登录标志，在网页里顺手登录了也认不出来；清除了登录，不能从这里又冒出来"""
        visitor = [('did', 'web_1'), ('kpf', 'PC_WEB'), ('clientid', '3'), ('kwssectoken', 'x')]
        login = [('userId', '1'), ('passToken', 'x'), ('kuaishou.web.cp.api_st', 'x'), ('kuaishou.server.web_st', 'x'), ('kuaishou.server.web_ph', 'x')]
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
        for p in (mock.patch.object(douyin_comments, 'open_tab', Tab), mock.patch.object(self.ex, '_douyin_pace', self.ex._Pace(20, 0)),
                  mock.patch.object(core, 'page_fetch', lambda *a: None), mock.patch.object(self.ex, 'page_fetch', None), mock.patch.object(self.ex, 'time', clock),
                  mock.patch.dict(self.ex._douyin_items, clear=True), mock.patch.dict(self.ex._douyin_visitor, {'ttwid': 'old'}, clear=True),
                  mock.patch.object(self.ex.DouyinShareIE, '_download_webpage', webpage), mock.patch.object(self.ex.DouyinShareIE, '_request_webpage', request),
                  mock.patch.object(self.ex.DouyinShareIE, '_download_webpage_handle', short),
                  mock.patch.object(self.ex, 'probe_mp4_header', lambda head: json.loads(head[8:]) if head[4:8] == b'ftyp' else (0, 0, None)),
                  mock.patch.multiple(douyin_detail, _seen={}, _fails=0, _again=0.0, _why='', _none=False, _asked=0.0, time=clock)):
            self.enterContext(p)

    def item(self, aid):
        return {'aweme_id': aid, 'desc': '标题' + aid, 'author': {'nickname': '作者'}, 'status': {}, 'create_time': 1704067200,
                'video': {'width': 3840, 'height': 2160, 'duration': 82034, 'play_addr': {'uri': 'v' + aid}, 'bit_rate': self.GEARS}}

    def extract(self, url):
        with core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger(), 'skip_download': True}) as ydl:
            return self.ex.DouyinShareIE(ydl)._real_extract(url)

    def parse(self, aid='812'):
        """aid：编号，或者整个链接"""
        info = self.extract(aid if '/' in aid else WORK.format(aid))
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
        for aid in self.gone:
            with self.assertRaisesRegex(self.ex.ExtractorError, '抖音未返回作品数据'):
                self.parse(aid)
        self.assertEqual(self.parse('814')[0], '标题814')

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
        meta, cookies = self.dc._work(WORK.format('812'), None)
        self.assertEqual((meta['title'], {c.name: c.value for c in cookies}), ('标题812', {'ttwid': 'new', 's_v_web_id': 'verify_1'}))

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

    def test_lower_quality_remembers_its_page(self):
        """分享页给了低一点的，作品的网页要验证：卡片上记着是哪个网页，后来别的又被拦了、软件重开了，「去验证」打开的还是它"""
        self.share_shut, self.play_shut, self.gate = False, False, 'yes'
        info = self.extract(WORK.format('812'))
        human_check.met(SHARE.format('99'))
        self.assertEqual((core.unseen(info), core.gate(info)), ('verify', WORK.format('812')))
        self.assertEqual((core.unseen({}), core.gate({'formats': [{}]})), ('', ''))
        info = {'vd_source_side': 2160, 'formats': [{'height': 720}, {'height': 1080, 'vd_unconfirmed': 'timeout'}]}        # 「再查一次」时才碰到的
        core.mark_gate(info, SHARE.format('812'))
        self.assertEqual((core.unseen(info), core.gate(info), info['formats'][0]), ('verify', SHARE.format('812'), {'height': 720}))
        info = {'formats': [{'vd_unconfirmed': True}]}          # 已经知道查不到的不动
        core.mark_gate(info, SHARE.format('812'))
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
            return '<script src="captcha.js">' if shut[0] else 'window.INIT_STATE = ' + json.dumps({'a': {'photo': photo}}) + ';'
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

    @needs_program('node')
    def test_no_autoplay_on_a_gate(self):
        from app import sniffer
        page = '''const clicked = []; const box = {dataset: {}, closest: () => null, click: () => clicked.push(1),
                getBoundingClientRect: () => ({width: 300, height: 300, right: 400, bottom: 400})};
            const document = {title: process.argv[1], querySelectorAll: s => /play/.test(s) || /captcha/.test(s) && process.argv[2] ? [box] : []};
            const getComputedStyle = () => ({visibility: 'visible'});
            const n = %s; console.log(clicked.length);''' % sniffer.autoplay_js()
        for title, captcha, want in (('标题 - 某网站', '', '1'), ('Just a moment...', '', '0'), ('验证码中间页', '', '0'), ('标题 - 抖音', 'x', '0')):
            with self.subTest(title, captcha=captcha):
                got = subprocess.run([PROGRAMS['node'], '-e', page, title, captcha], capture_output=True, text=True, encoding='utf-8', timeout=30)
                self.assertEqual((got.stdout.strip(), got.stderr), (want, ''))

    def test_window_title_too(self):
        """网页里嵌着的小窗口各跑各的脚本，看不到外面的标题"""
        from app import sniffer
        sn = sniffer.Sniffer('https://a.com/1', headless=True)
        sn.running, sn._root, sn._b = True, {'s': 's'}, mock.Mock()
        sn._b.cdp.call.return_value = {'result': {'value': 1}}
        for sn.title, want in (('标题', 1), ('Just a moment...', 0)):
            self.assertEqual(sn.autoplay(), want)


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
            human_check.passed(human_check.key_of(url), [_cookie('ttwid', 'x', '.' + human_check.key_of(url))])
            w = self.why(url, msg)
            self.assertIn('刚才已经验证过了', w.body)
            self.assertEqual((w.act, w.page), (e.VERIFY, page))
        self.assertEqual(self.why('https://www.douyin.com/user/abc', '抖音主页需要登录才能查看更多，请在「网站登录」里登录抖音后重新解析').act, e.LOGIN)

    def test_words_beside_the_button(self):
        """「没查到更高的清晰度」那一行、失败的任务，旁边都有「去验证」：话里也说一声。core 的原话不提，AI 助手那边没有这个按钮"""
        from app import explain as e
        row = {'formats': [{'vd_unconfirmed': 'verify'}], 'vd_source_side': 2160}
        with self.assertRaises(Exception) as douyin:
            core.yt().extractors._Pace(1, 0).captcha()
        do = '点「去验证」自己做一下，或者'
        for plain, said in ((core.preview_note(row), f'作者传的是 4K，抖音的网页要人机验证，这次没查到。{do}过一个小时左右、换一个网络再查'),
                            (str(douyin.exception), f'抖音要求人机验证（这个网络解析得太频繁了）：{do}过一个小时左右、换一个网络再试'),
                            (str(douyin.exception).replace('抖音', '快手'), f'快手要求人机验证（这个网络解析得太频繁了）：{do}过一个小时左右、换一个网络再试'),
                            ('抖音主页暂时无法读取，请稍后重试',) * 2):
            self.assertNotIn('去验证', plain)
            self.assertEqual(e.offer(plain), said)
        self.enterContext(mock.patch.object(sys, 'path', [BRIDGE, *sys.path]))
        import android_bridge as b
        self.enterContext(mock.patch.multiple(b, _core=core, _plain_error=None))
        self.enterContext(mock.patch.object(core, 'friendly_error', core.friendly_error))
        self.enterContext(mock.patch.object(e, 'PHONE', True))
        b._use_android_error_hints()
        self.assertIn(do, core.friendly_error(douyin.exception)[0])             # 手机上失败的下载写的是这一句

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
        self.assertIn('点「去验证」', b.mark_gate(key, WORK.format(1)))
        self.assertEqual((core.unseen(info), core.gate(info)), ('verify', WORK.format(1)))
        whole = b.results.remember((dict(info, formats=[{'format_id': 'original'}]), []))          # 不是没查全的（登录 B站 后重新解析的那些）：不动
        self.addCleanup(b.release_result, whole)
        self.assertEqual((b.mark_gate(whole, WORK.format(1)), b.mark_gate('没有这个', '')), ('', ''))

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
