"""人机验证放进软件里，由用户自己点（X-197）：做完以后带着访客 Cookie 接着解析。假的抖音，不联网。"""
import io
import json
import re
import sys
import time
import unittest
from unittest import mock

from app import core, human_check
from testkit import needs, BRIDGE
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
        """验证过一次，一个小时里算数；十分钟里又被拦，要说刚才验证过。又要验证了的不算数"""
        ask = lambda: (human_check.verified('douyin.com'), human_check.recently('douyin.com'), human_check.verified('kuaishou.com'))        # noqa: E731
        self.assertEqual(ask(), (False, False, False))
        human_check.passed('douyin.com', [])
        self.assertEqual(ask(), (True, True, False))
        self.now += 601
        self.assertEqual(ask(), (True, False, False))
        human_check.met(SHARE.format(1))                # 分享页还拦着：做过验证的那个网页照样能用
        self.assertEqual(ask(), (True, False, False))
        human_check.refused(WORK.format(1))
        self.assertEqual((ask(), human_check.page('douyin.com')), ((False, False, False), WORK.format(1)))
        human_check.passed('douyin.com', [])
        self.now += 3601
        self.assertEqual(ask(), (False, False, False))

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

    @needs('yt_dlp')
    def test_every_request_has_them(self):
        """以后的请求都带着。软件里存着登录的，同名的照用那一份；那个登录失效了、当成访客去要的，也带"""
        human_check.passed('douyin.com', [_cookie('ttwid', 'new', '.douyin.com'), _cookie('fpk1', 'f', '.douyin.com')])
        saved = [_cookie('ttwid', 'saved', '.douyin.com'), _cookie('sessionid', 's', '.douyin.com')]

        def sent(url='https://www.douyin.com/', **opts):
            with core.new_ydl({'quiet': True, 'logger': core._Logger(), **opts}) as ydl:
                return {c.name: c.value for c in ydl.cookiejar.get_cookies_for_url(url)}
        with mock.patch.object(core, 'folder_cookies', lambda: list(saved)):
            self.assertEqual(sent(), {'ttwid': 'saved', 'sessionid': 's', 'fpk1': 'f'})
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
        self.assertFalse([u for u in self.plays[1:] if 'snssdk' in u and 'v813' in u][1:])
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
            self.done()
            self.share_shut = False
            self.assertEqual(read(url), ['812'])

    def test_page_asks_again(self):
        """做过验证的网页又要验证了：停下，要再做一次；记住的是这个网页"""
        self.refused()
        self.done()
        self.gate = 'yes'
        self.refused()
        self.assertEqual((human_check.verified('douyin.com'), human_check.page('douyin.com')), (False, WORK.format('812')))
        self.assertEqual(len(self.tabs), 1)
        self.refused('813')
        self.assertEqual(len(self.tabs), 1)
        self.gate = ''
        self.done()
        self.assertEqual(self.parse('813'), ('标题813', self.ALL))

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
                ('https://v.kuaishou.com/a', '快手要求人机验证，请稍后重试', '快手要求人机验证', 'https://m.gifshow.com/fw/photo/3x')):
            human_check._done.clear()
            human_check.met(page)
            for phone in (False, True):
                with self.subTest(url, phone=phone), mock.patch.object(e, 'PHONE', phone):
                    w = self.why(url, msg)
                    self.assertEqual((w.head, w.act, w.site, w.page, w.dead, w.help), (head, e.VERIFY, human_check.key_of(url), page, False, help_guide.VERIFY))
                    self.assertIn('点「去验证」，在打开的' + ('网页' if phone else '浏览器窗口'), w.body)
                    self.assertNotIn('浏览器窗口' if phone else '右上角', w.body)
            human_check.passed(human_check.key_of(url), [])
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
                            ('快手要求人机验证，请稍后重试', f'快手要求人机验证：{do}稍后重试'), ('抖音主页暂时无法读取，请稍后重试',) * 2):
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
        self.assertEqual((got['act'], got['site']), ('verify', 'douyin.com'))
        start = lambda site, url: json.loads(b.verify_start(site, url))         # noqa: E731
        self.assertEqual(start('douyin.com', 'https://v.douyin.com/a/')['page'], 'https://v.douyin.com/a/')
        human_check.met(SHARE.format(1))
        self.assertEqual(start('douyin.com', 'https://v.douyin.com/a/')['page'], SHARE.format(1))
        self.assertEqual(start('a.com', 'https://a.com/1'), {'page': 'https://a.com/1', 'look': e.gate_script()})
        self.assertIn(e._GATE_RE.pattern, e.gate_script())

    def test_phone_hands_over(self):
        """手机的网页组件只给名字和内容：抖音、快手的只放在内存里，不存成登录"""
        self.enterContext(mock.patch.object(sys, 'path', [BRIDGE, *sys.path]))
        import android_bridge as b
        self.enterContext(mock.patch.object(b, '_core', core))
        with mock.patch.object(b._part_login, '_save_site') as save:
            for logged in (False, True):
                rows = {'douyin.com': {'ttwid': 'a', 's_v_web_id': 'v', '__ac_nonce': 'n', 'UIFID': 'u', **({'sessionid': 'secret'} if logged else {})},
                        'iesdouyin.com': {'ttwid': 'b'}}
                b.verified('douyin.com', json.dumps(rows))
                self.assertTrue(human_check.verified('douyin.com'))
                names = {(c.domain, c.name) for c in human_check.cookies()}
                self.assertEqual({n for _, n in names}, {'ttwid', 's_v_web_id'} | ({'UIFID'} if not logged else set()))
                self.assertIn(('.iesdouyin.com', 'ttwid'), names)
            human_check.forget('douyin.com', 'ttwid')
            b.verified('douyin.com', 'null')                    # 什么都没有拿到：也算做过了，再试一次
            self.assertEqual(human_check.cookies(), ())
        save.assert_not_called()
        self.assertGreater(time.time(), 0)
