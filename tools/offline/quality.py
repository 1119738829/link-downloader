"""抖音一个作品的画质：播放入口怎么答、合集列表和作品的网页各写了哪几档、哪些地址打得开、原来选的是哪一档，随便组合，每一种都查同一套规矩（X-200）。
真的走 extractors.py 和 douyin_detail.py，只有网络是假的。这几处互相牵着，一条一条补，补好一条又带出一条：改了就整个走一遍。
规矩只看「给过软件什么、打不打得开、它问了什么、最后列出了什么」，不照着代码的写法来：照着写的，代码想漏的它也一样漏。"""
import collections
import io
import json
import random
import re
import typing
import unittest
from unittest import mock

from app import core, human_check
from testkit import needs
from .sites import _gear
from .support import _cookie

AID, GATE = '812', b'<title>\xe9\xaa\x8c\xe8\xaf\x81\xe7\xa0\x81\xe4\xb8\xad\xe9\x97\xb4\xe9\xa1\xb5</title>'       # 验证码中间页
RATIOS = {'540p': 576, '720p': 720, '1080p': 1080, 'default': 0}
# 播放入口的四档各怎么答：. 好好答，f F 头一次没连上、读到一半断了，5 3 4 一直是 502、403、429，d b 一直连不上、读到一半就断，x 给的不是视频，
# h 只给了一半，r 没说给的是哪一段，g 要人机验证（后面几档也不用再问），s 早就拦着
ENTRY = '....', '....', '....', '..f.', '55..', '..5.', '..3.', '..33', '..xx', '5555', '3333', 'dddd', 'bbbb', 'gggg', '..gg', '...g', 'ssss'
# 打开一次作品的网页，先后来了什么。自己：作品自己的详情；空的：详情里一档也没写；加密：写着各档，可是都放不了；空白、什么也没有：回了空的；不给看：空的，还说了为什么；
# 别的、自己别的：列表里、它自己的详情里写的长短对不上；别人、别人不给看、别人的列表：说的是别的作品；读不出：网页组件没拿到内容
PAGE = ('自己', '自己', '列表 自己', '自己 列表', '列表', '列表 空白', '列表 不给看', '列表 空的', '空的 列表', '别的 自己', '自己 别的', '别的', '空白', '不给看', '空的', '验证', '列表 验证', '自己 验证', '',
        '加密', '列表 加密', '自己别的', '列表 自己别的', '自己别的 列表', '别人 自己', '别人不给看 自己', '空列表 自己', '读不出 自己', '列表 别人的列表', '什么也没有', '列表 什么也没有')
OWN = '自己', '空的', '不给看', '加密', '自己别的'               # 它自己的网页说的，写没写各档都算
BLANK = '空白', '什么也没有'


def tier(side):
    """菜单里写成几 P：差一点点的取最近的一档，1072 的写 1080p"""
    return core.short_side({'height': side})


class Gear(typing.NamedTuple):
    """网页里列着的一档"""
    side: int
    h265: int = 0
    fps: int = 30
    hdr: int = 0
    low: int = 0            # 同一档的另一份文件，编号一样：1 码率低一些，-1 就是作者传的原片，最大

    @property
    def id(self):
        return f'{self.side}p{self.fps if self.fps > 32 else ""}-h26{4 + self.h265}{"-hdr" * self.hdr}'

    @property
    def file(self):
        """是哪一份文件：(短边, 编码, 大小)"""
        return self.side, f'h26{4 + self.h265}', 10**8 if self.low < 0 else (self.side + self.h265 + 2 * (self.fps > 32) + 4 * self.hdr - 100 * self.low) * 10

    @property
    def grade(self):
        """多清楚；一样清楚的，60 帧、HDR 是另外一种"""
        return self.side, self.fps > 32 or self.hdr > 0

    @property
    def tag(self):
        return f'{tier(self.side)}p{self.fps if self.fps > 32 else ""}{"HDR" * self.hdr}'

    def row(self, version, tall=False, kinds='', quiet=False):
        got = _gear(*(self.side * 16 // 9, self.side)[::-1 if tall else 1], self.fps, self.h265, self.file[2] // 10, **({('HDR_type', 'HDR_bit')[tall]: '10'} if self.hdr else {}), **({'FPS': 0} if quiet else {}))
        a, b, sign = (f'{u}&ver={version}' for u in got['play_addr']['url_list'])
        got['play_addr']['url_list'] = {'直接': [a], '签名': [sign]}.get(kinds, [a, b, sign])
        return got


ALL = [Gear(*x) for x in ((576,), (720,), (720, 1, 60), (1080,), (1080, 0, 60), (1080, 1), (1080, 1, 60), (1080, 1, 30, 1), (1440, 1), (2160, 1), (2160, 1, 60), (1072, 0, 60))]
ORIGINALS = [Gear(side, int(side > 1080), fps, 0, -1) for side in (720, 1080, 2160) for fps in (30, 60)]         # 作者的原片，网页的单子里有时候也有它
BOTH = [*ALL, *(g._replace(low=1) for g in ALL), *ORIGINALS]
NAMES = {g.row(0)['gear_name']: g for g in BOTH}
IDS = {g.id for g in BOTH}


class Case:
    """第 seed 种情况"""

    def __init__(self, seed):
        r = random.Random(seed)
        pick, self.seed = r.choice, seed
        # 作者传的原片，短边多少；分享页写着多少（0 是没写）。编码要凑成 16 的倍数，1080 的写着 1088；剪辑软件凑出来的 1072，原片真的就是 1072
        self.source, self.written = pick((*((x, x) for x in (720, 1080, 2160) * 3), (1080, 1088), (2160, 2176), (716, 716), (1072, 1072), (2152, 2152), (pick((720, 1080, 2160)), 0)))
        self.entry = pick((*ENTRY, ''.join(pick('.......fF534dbxhrg') for _ in RATIOS)))
        self.default = pick(('原片', '原片', '1080p', *(g for g in ALL if g.side <= self.source and g.fps > 32), *(g for g in ALL if g.side <= self.source and not g.hdr)))        # 入口的 default 给的是哪一份
        self.smooth = r.random() < .3                               # 作者传的是 60 帧的：入口的 1080p 压过，也还是 60 帧
        self.near = self.smooth and getattr(self.default, 'fps', 60) > 32 and r.random() < .2       # 压过的那份矮一点点，菜单里还是 1080p
        self.verified, self.more = r.random() < .5, r.random() < .5
        self.browser, self.off = r.random() < .92, r.random() < .04         # 有没有浏览器；设置里关掉了「抖音高清和实况图」
        # 下载时重新解析的，原来选的是哪一档：都是一个一个来
        self.want = '' if self.more else pick(('', '', '540p', '720p', '1080p', 'default', 'original', *(g.id for g in ALL if g.side <= self.source)))
        self.had = pick(('', '', '', *RATIOS, '没有了'))             # 上次选的那一份：同一个入口、同一档现在给的（空的）；现在别的入口给的那一份；谁也不给了
        self.given = pick([0, *(h for h in (540, 576, 720, 1080) if h <= self.source)]) if self.more else 0       # 合集的列表里自带的那份多清楚
        self.given_bad = pick(('', '', '', '', '', '', '打不开', '大小不一样', '编码不一样', '要验证'))

        fps = pick((30, 60)) if self.smooth else 30
        mine = [g for g in ORIGINALS if g.side == self.source and g.fps == fps] if self.default == '原片' and r.random() < .5 else []

        def some():                                                 # 这一次写了哪几档，有的给的是码率低的那份，有的两份都写
            most, few, low, twin = pick((720, 1080, 2160, 2160)), pick((1, 1, .6)), pick((0, 0, 0, .4)), pick((0, 0, .5))
            got = [g._replace(low=int(r.random() < low)) for g in ALL if g.side <= min(most, self.source) and r.random() < few]
            got += [g._replace(low=1 - g.low) for g in got if r.random() < twin] + [g for g in mine if g.side <= most]
            return r.sample(got, len(got)) if twin or mine else got

        def visit():
            return [(what, some() if what in ('自己', '列表', '别的', '加密', '自己别的') else []) for what in pick(PAGE).split()]
        # 早先记着的，有多久了
        self.row, self.age = pick([None, None, ('列表', some()), ('列表', some()), ('自己', some()), ('别的', some()), (pick(('自己别的', '加密')), some())]), pick((100, 3000, 9500))
        self.visits, self.resting = [visit() for _ in range(5)], pick(('', '', '', '', '', '', 'verify', 'timeout'))
        if not self.browser:                                        # 没有浏览器的，哪来早先记着的
            self.row, self.resting = None, ''
        # 网页给的地址，第几次给的、直接的还是带签名的，各自打得开、打不开、给的是别的文件
        good, other = pick(((1, 0), (1, 0), (1, 0), (.7, .1), (.5, 0), (.3, .4), (0, 0)))
        stale, self.sign_gate = pick((0, 0, .5, 1)), r.random() < .15           # stale：早先记着的有多少已经打不开了
        self.ways = {(v, g, sign): 'dead' if v == 0 and r.random() < stale else 'ok' if x < good else 'other' if x < good + other else 'dead'
                     for v in range(6) for g in BOTH for sign in (False, True) for x in [r.random()]}
        self.now, self.plays, self.gates, self.good, self.asked = 1e5, collections.Counter(), set(), collections.Counter(), collections.Counter()
        # 要过验证的：{哪一种: 哪个网页}；每次打开的网页，什么时候开的、关的；打得开的：{地址: 哪一份}；回过的话
        self.walls, self.stays, self.files, self.replies, self.bare = {}, [], {}, [], False
        # 竖屏的；大小写在 Content-Range 里的（真的抖音就是）；画面信息在文件最后、要再要一段的；网页说加密了，写在哪一项里；原画给的比原片小会补问一次，两次给的不一样
        self.tall, self.part, self.tail = r.random() < .5, r.random() < .5, r.random() < .3
        self.lock, self.twice = pick(('is_drm_source', 'is_drm', 'is_encrypted', 'drm_type')), pick(('', '', '低 高', '高 低', '高 没有'))
        self.kinds = pick(('', '', '', '直接', '签名'))              # 网页给的每一档，只有直接的地址、只有带签名的入口，还是两种都有
        few = pick((0, 0, 0, .6))
        self.quiet = {g for g in BOTH if g.fps == 30 and r.random() < few} | {g for g in mine if self.smooth and g.fps == 30}       # 网页没写它是几帧的
        self.files_of = [g for g in BOTH if g.low >= 0 or g in mine]
        self.told = []              # 告诉过软件、它没有忘掉的：[(谁说的, 哪几档, 第几次的地址)]
        self.rounds = [[]]          # 忘掉一次算一轮，每一轮打开了几次网页：[(打开以前知道什么, 这次说了什么)]
        self.dropped = []           # 每次忘掉的时候：[(知道什么, 已经核实好了哪几档, 抖音的网页要没要验证)]
        self.ex = core.yt().extractors

    def __repr__(self):
        name = lambda g: g.id + {0: '', 1: '（低）', -1: '（原片）'}[g.low] + '（没写几帧）' * (g in self.quiet)         # noqa: E731
        show = lambda rows: ' → '.join(f'{what}{[name(g) for g in gears]}' if gears else what for what, gears in rows)         # noqa: E731
        many = sum(map(len, self.rounds))
        return (f'{self.seed}: 原片 {self.source}{f"（写着 {self.written}）" * (self.written != self.source)} 入口 {self.entry} default {self.default if isinstance(self.default, str) else self.default.id}{"（60 帧）" * self.smooth}{"（矮一点点）" * self.near} 自带 {self.given}{self.given_bad} 补问 {self.twice or "一样"} '
                f'原来选的 {self.want or "没有"}{self.want and self.had and f"（{self.had}）"} {"整批" if self.more else "单个"} {"验证过" if self.verified else "没验证过"} {"" if self.browser else "没有浏览器"} {"关掉了" if self.off else ""} '
                f'{"网页歇着：" + self.resting if self.resting else ""}\n  早先记着 {show([self.row]) + f" {self.age} 秒前" if self.row else "没有"}\n  打开网页 {[show(v) or "一直没来" for v in self.visits[:max(1, many)]]}'
                f'\n  打不开的 {sorted({(v, name(g), "签名" if s else "直接", way) for (v, g, s), way in self.ways.items() if way != "ok" and v <= many}) or "没有"} 签名入口{"要验证" if self.sign_gate else "不拦"} 只给 {self.kinds or "都给"}')

    # ---------------------------------------------------------------- 假的网络
    def file(self, ratio):
        """播放入口的这一档，真的是哪一份"""
        if ratio == 'default' and self.default == '原片':
            return self.source, 'h265' if self.source > 1080 else 'h264', 10**8
        if ratio == 'default' and self.default != '1080p':
            return self.default.file
        side = min(self.source, RATIOS[ratio] or 1080)
        return Gear(1072 if self.near and side == 1080 else side, 0, 60 if self.smooth and side == 1080 else 30).file

    def request(self, req, *_a, **_k):
        self.bare |= not {'User-Agent', 'Referer', 'Range'} <= {*req.headers} or req.extensions.get('timeout', 99) > 15

        def reply(h, codec, size, body=b'....ftyp', odd=''):
            info, url, media = json.dumps([*(h * 16 // 9, h)[::-1 if self.tall else 1], codec]).encode(), req.url, body == b'....ftyp'
            if after:
                body, span = info.ljust(100), f'bytes 100-199/{size}'
            else:
                body += b'' if media and self.tail else info
                span = f'bytes 0-{len(body) - 1}/{size}'
                if media:
                    url = f'https://cdn.example.invalid/{len(self.files)}' if '/aweme/v1/play/' in url else url          # 入口每次转到新的地址
                    self.files[url] = h, codec, size
            got = io.BytesIO(body)
            got.url, got.status, got.headers = url, 200, {'Content-Length': str(size)}
            if after or odd or media and self.part:
                got.status, got.headers = 206, {'Content-Length': str(len(body)), 'Content-Range': span}
            if odd == '一半':
                got.headers['Content-Range'] = f'bytes 0-{len(body) + 9}/{size}'
            elif odd == '没说':
                del got.headers['Content-Range']
            elif odd == '断了':
                got.read = mock.Mock(side_effect=self.ex.TransportError('断了'))
            self.replies.append(got)
            return got

        def wall(who):
            self.gates.add(who)
            self.walls[who] = req.url
            return reply(0, '', 99, GATE)

        def lost(status):
            raise self.ex.ExtractorError('HTTP Error', cause=mock.Mock(status=status), expected=True)
        if after := req.url in self.files and req.headers['Range'] != 'bytes=0-65535':          # 再要后面那一段：向刚才转到的那个地址要，不算又问了一次入口
            return reply(*self.files[req.url])
        if 'given' in req.url:
            h, codec, size = Gear(self.given).file
            return (lost(0) if self.given_bad == '打不开' else reply(0, '', 99, GATE) if self.given_bad == '要验证' else
                    reply(h, 'h265' if self.given_bad == '编码不一样' else codec, size + (self.given_bad == '大小不一样')))
        if 'snssdk' not in req.url:
            name, version = re.search(r'(\d+-\d+-\d-\d+-mp4).*ver=(\d)', req.url).groups()
            g, sign = NAMES[name], '/aweme/v1/play/' in req.url
            self.asked[int(version), g, sign] += 1
            if sign and self.sign_gate:
                return wall('sign')
            way = self.ways[int(version), g, sign]
            if way == 'dead':
                lost(0)
            if way == 'ok':
                self.good[g] += 1
            return reply(g.side, g.file[1], g.file[2] + (way == 'other'))
        ratio = re.search(r'ratio=(\w+)', req.url)[1]
        how = self.entry[[*RATIOS].index(ratio)]
        self.plays[ratio] += 1
        if how in '534d' or how == 'f' and self.plays[ratio] == 1:
            lost({'3': 403, '4': 429, 'd': 0}.get(how, 502))
        if how in 'gs':
            return wall('entry')
        what = self.twice.split()[min(self.plays[ratio] - (how in 'fF'), 2) - 1] if ratio == 'default' and self.lower() and how in '.fF' else '高'
        odd = {'h': '一半', 'r': '没说', 'b': '断了', 'F': '断了' if self.plays[ratio] == 1 else ''}.get(how, '')
        return lost(0) if what == '没有' and not odd else reply(*(self.file(ratio) if what == '高' else self.lower()), b'....nope' if how == 'x' else b'....ftyp', odd)

    def lower(self):
        """原画补问的那两次，给得低的那次是哪一份。两次一样的、不补问的是空的"""
        side = self.file('default')[0]
        return next((g.file for g in ALL if g.side < side and not g.h265), None) if self.twice and self.written and side < self.source else None

    def item(self, gears, version, seconds=82, **play):
        w, h = (self.written * 16 // 9, self.written)[::-1 if self.tall else 1]
        return {'aweme_id': AID, 'mix_info': {'mix_id': '7'}, 'video': {'width': w, 'height': h, 'duration': seconds * 1000 + 34, 'play_addr': {'uri': 'v', **play},
                                                                       'bit_rate': [g.row(version, self.tall, self.kinds, g in self.quiet) for g in gears]}}

    def tab(self, page, _cookies, watch):
        from app import douyin_comments
        if not self.browser:
            raise douyin_comments.NoPage('没有')
        version, come, said, since = sum(map(len, self.rounds)) + 1, [], [], self.now
        self.rounds[-1].append((list(self.told), said))
        for what, gears in self.visits[version - 1]:
            at, body = 'aweme/detail/?aweme_id=' + (AID if '别人' not in what else '999'), {'aweme_detail': self.item(gears, version, 30 if what == '自己别的' else 82) if what in ('自己', '空的', '加密', '自己别的') else None}
            if what == '加密':
                body['aweme_detail']['video'][self.lock] = 1
            elif what in ('列表', '别的'):
                at, body = 'mix/aweme/?mix_id=7', {'aweme_list': [self.item(gears, version, 82 if what == '列表' else 30)]}
            elif '不给看' in what:
                body['filter_detail'] = {'aweme_id': AID, 'filter_reason': 'x'}
            elif '列表' in what:
                at, body = 'mix/aweme/?mix_id=7', {'aweme_list': [{**self.item([], version), 'aweme_id': '999'}] if '别人' in what else None}
            body = None if what == '读不出' else '' if what == '什么也没有' else json.dumps({'status_code': 0, **body})
            come += [what] if what == '验证' else [((what, gears, version), 'https://www-hj.douyin.com/aweme/v1/web/' + at, body), None]

        def turn(_self, timeout):
            self.now += timeout
            got = come.pop(0) if come and come[0] != '验证' else None
            if got and got[1].partition('?')[0].endswith(watch):            # 真的浏览器只转告要看的那几种请求
                self.told.append(got[0])
                said.append(got[0])
                return got[1], 200, got[2]

        def shown(*_a):
            if come[:1] == ['验证']:
                self.gates.add('page')
                self.walls['page'] = page
                said.append(('验证', [], version))
                return 'yes'
            return ''
        return type('Tab', (), {'next': turn, 'readPosts': shown, 'closePosts': lambda *_a: self.stays.append((since, self.now))})()

    def parse(self, ydl):
        """→ (列出来的各档, 报错)"""
        from app import douyin_comments, douyin_detail as dd
        clock = mock.Mock(monotonic=lambda: self.now, time=lambda: self.now, sleep=lambda s: setattr(self, 'now', self.now + max(0, s)))
        ex, pace, forget = self.ex, self.ex._Pace(99, 0), dd.forget

        def forgetting(*what):
            if done := forget(*what):
                self.dropped.append((self.told, set(self.good), bool({'sign', 'page'} & self.gates)))
                self.told, self.rounds = [], [*self.rounds, []]
            return done
        ie = ex.DouyinShareIE(ydl)
        ydl.params.update(vd_more=self.more, vd_want=[self.want] if self.want else [])
        with mock.patch.multiple(dd, _seen={}, _fails=0, _again=0.0, _why='', _none=False, _asked=0.0, time=clock, forget=forgetting), \
                mock.patch.multiple(human_check, _page={}, _done={}, _jar={}, _moved=float('-inf'), time=clock), mock.patch.object(douyin_comments, 'open_tab', self.tab), \
                mock.patch.multiple(ex, time=clock, _douyin_pace=pace, _entry_pace=ex._Pace(99, 0), page_fetch=None if self.off else lambda *_a: None, _douyin_items={},
                                    mp4_info_range=lambda head, _size: (100, 199) if head == b'....ftyp' else None,
                                    probe_mp4_header=lambda head: json.loads(head[8:]) if head[4:8] == b'ftyp' and head[8:] else (0, 0, None)), \
                mock.patch.multiple(ie, create=True, _request_webpage=self.request, to_screen=lambda *_a: None):
            if self.row:
                item = self.item(self.row[1], 0, 30 if '别的' in self.row[0] else 82)
                item['video'][self.lock] = int(self.row[0] == '加密')
                dd.keep(item, own=self.row[0] in OWN)
            self.now += self.age
            if dd.known(AID):
                self.told.append((*self.row, 0))
            if self.resting:
                dd.rest(self.resting, 1000)
            if self.verified:
                human_check.passed('douyin.com', [_cookie('ttwid', 'new', '.douyin.com')])
            self.now += 5
            if self.entry == 'ssss':
                pace.entry = self.now + 60
            mine = Gear(self.given).row(0, self.tall)['play_addr'] if self.given else None
            try:
                return ie._extract_formats(AID, self.item([], 0, **{**mine, 'uri': 'v', 'url_list': [mine['url_list'][0] + 'given']} if mine else {})['video']), None
            except ex.ExtractorError as e:
                return None, str(e)
            finally:
                self.tired = dd._fails
                self.resting_now = pace.entry > 0, dd._why == 'verify' and dd._again > self.now         # 播放入口、抖音的网页，记没记着要歇

    # ---------------------------------------------------------------- 规矩
    def broken(self, ydl):
        """哪几条规矩没守住"""
        early = [(*self.row, 0)] if self.row and self.age <= 9000 and (self.row[1] or self.row[0] in OWN) else []
        self.out, _ = out, error = self.parse(ydl)
        bad = []

        def need(ok, why):
            if not ok:
                bad.append(why)
        side = self.written and self.source         # 软件知道的原片多大
        # 一、播放入口：问了哪几档，各该问几次，答上来的是哪几份
        low = '' if self.given_bad else {540: '540p', 576: '540p', 720: '720p'}.get(self.given, '')         # 列表里自带的打得开，这一档就不问入口了
        answered, times, gated = {}, {}, False
        for ratio, how in zip(RATIOS, self.entry):
            if ratio == low or gated:
                continue
            gated = how in 'gs'
            tries, again = 3 if ratio == 'default' else 2, ratio == 'default' and self.file(ratio)[0] < side         # 原画给的比原片小，补问一次
            again += again and self.lower() is not None and self.twice == '高 没有'            # 补问的那次没连上，再试一次
            times[ratio] = min(tries, {'.': 1 + again, 'f': 2 + again, 'F': 2 + again, 'g': 1, 's': 0}.get(how, tries))
            if how in '.fF':
                answered[ratio] = self.file(ratio)
        need(dict(self.plays) == {k: n for k, n in times.items() if n}, '播放入口问的次数不对')
        # 哪里要验证，就歇着哪里，后面排着的不再去撞。带签名的入口两边都算
        need(self.resting_now == (gated or 'sign' in self.gates, self.resting == 'verify' or bool({'page', 'sign'} & self.gates)), '要人机验证的，没有歇着；或者没要却歇着')
        need(all(end - start <= 20 for start, end in self.stays), '网页开着等太久')
        need(not self.bare, '问的时候没带浏览器标识、来源，或者没说只要开头那一段、最多等几秒')
        need(all(r.closed for r in self.replies) and len(self.stays) == sum(map(len, self.rounds)), '连接、网页没有关')
        if gated and (self.off or not self.verified):
            need(error and '人机验证' in error and self.rounds == [[]] and not self.asked, '播放入口要验证，用户还没做过：该停在这里，别的网页也不去开')
            return bad
        given = {Gear(self.given).file} if low else set()
        hand = {*answered.values(), *given}
        have = max((h for h, *_ in hand), default=0)
        done, sure = 0 < side <= have, {'1080p', 'default'} <= {*answered}          # 和原片一样清楚了；播放入口最清楚的是哪一份，问到了没有
        page_only, sign = self.want in IDS, not (self.sign_gate or gated)           # 原来选的是不是网页才给的；带签名的入口能不能用
        look = not self.off and bool(page_only or not done and (side or gated))     # 用不用得着网页给的。不知道原片多大的，入口拦着才去看

        # 二、网页给过什么：哪几档有用，打不打得开
        def matters(g):
            return g.id == self.want or not done and g.grade > (have, sure)         # 入口没答全：一样清楚的 60 帧、HDR 也要

        def wrote(rows):
            """[(写着的每一份, 第几次的地址)]。它自己的详情说是加密的、长短对不上的，前面写的都不要了；列表里长短对不上的不算，和它自己的详情对不上的也不算"""
            got, off = [], False
            for what, gears, version in rows:
                if what in ('加密', '自己别的'):
                    got = []
                off = what == '自己别的' or off and what not in ('自己', '空的', '加密')
                got += [(g, version) for g in gears if what == '自己' or what == '列表' and not off]
            return got

        def union(rows):
            """{哪一档: 最后一次是第几次的地址}。同一档给过两份文件的，是大的那份，谁先来都一样"""
            best = {}
            for g, version in wrote(rows):
                if g.low <= best.get(g.id, (g,))[0].low:
                    best[g.id] = g, version
            return dict(best.values())

        def way(g, version):
            """这一档的地址：打得开、打得开可是内容不一样、都打不开"""
            got = self.kinds != '签名' and self.ways[version, g, False], self.kinds != '直接' and sign and self.ways[version, g, True]
            return 'ok' if 'ok' in got else 'other' if 'other' in got else 'dead'

        def missed(g, good, rows):
            """g 没连上，用户是不是少看见一种。播放入口已经给了的（网页写着它是几帧）也算有。关掉了 HDR 的，只看普通的里面最清楚的；开着的，看最清楚的那一档有没有 HDR 的"""
            got = [(have, sure, 0), *((o.side, o.fps > 32, o.hdr) for o in good if matters(o)), *((o.side, o.fps > 32, o.hdr) for o, _ in wrote(rows) if o.file in hand)]
            if not g.hdr:
                return (g.side, g.fps > 32) > max((side, high) for side, high, hdr in got if not hdr)
            top = max(side for side, *_ in got)
            return g.side > top or g.side == top and not any(side == top and hdr and high >= (g.fps > 32) for side, high, hdr in got)

        def lost(rows, good):
            """写着、一个地址也没连上的：原来选的那一档，或者用户因此少看见一种的"""
            seen = {g: version for g, version in union(rows).items() if matters(g) and g not in good} if look else {}
            return [g for g in seen if way(g, seen[g]) == 'dead' and (g.id == self.want or missed(g, good, rows))]

        def enough(rows):
            """这些够不够用，不用再打开网页：它自己的网页说过了；或者列表里写着更清楚的，和手里一样清楚、入口又都答了"""
            seen = union(rows)
            top = max((g.side for g in seen), default=0)
            return any(what in OWN for what, *_ in rows) or (not page_only or self.want in {g.id for g in seen}) and (done or top > have or top == have > 0 and sure)

        def came(visit):
            """这一次打开有结果：它自己的网页说了；或者只等来列表，够用，也没有弹验证"""
            before, said = visit
            kinds = [what for what, *_ in said]
            return any(what in OWN for what in kinds) or '列表' in kinds and '验证' not in kinds and enough([*before, *said])

        # 三、网页该打开几次
        for n, visits in enumerate(self.rounds):
            can = look and self.browser and not self.resting and not (self.dropped[n - 1][2] if n else enough(early))        # 带签名的入口也在抖音的网站上：要验证了，就不再打开
            asks_again = visits and self.more and not came(visits[0]) and '验证' not in [what for what, *_ in visits[0][1]]         # 一口气解析很多个，一时没拿到的隔几秒再试一次
            need(len(visits) == (0 if not can else 2 if asks_again else 1), f'网页打开的次数不对（第 {n + 1} 轮）')
            tabs = self.stays[sum(map(len, self.rounds[:n])):][:len(visits)]
            need(all(b[0] - a[1] >= 4 for a, b in zip(tabs, tabs[1:])), '没拿到的马上又去开，没有隔几秒')
        opened = [visit for visits in self.rounds for visit in visits]
        for script, (_, said) in zip(self.visits, opened):
            kinds = [what for what, _ in script]        # 等到它自己的详情为止（列表里写得再全也等一下）；后面还有别的要解析的，再等等列表
            until = next((n for n, what in enumerate(kinds) if what in (*OWN, *BLANK) and not self.more), len(kinds))
            need([what for what, *_ in said] == kinds[:until + 1], '网页正要给的，没有等')
        last = opened[-1] if opened else None
        first, failed = (look and self.browser and not (came(self.rounds[n][-1]) if self.rounds[n] else enough([] if self.dropped and n else early)) for n in (0, -1))      # 没看成
        need(bool(self.tired) == bool(last and not came(last) and '验证' not in [what for what, *_ in last[1]]), '网页没拿到，要记着歇一会儿；拿到了、要验证的不算')
        known, good, _ = self.dropped[0] if self.dropped else (self.told, set(self.good), False)
        old = self.age > 600 and any(union(known)[g] == 0 for g in lost(known, good))               # 打不开的里面有早先记着的，换新的也许就好了
        need(len(self.dropped) == bool(old and not first), '早先记着的打不开，要忘掉、换新的；刚拿到的、没看成网页的不用')
        # 四、网页给的地址：用得着的才去核实，一个地址最多问两次，核实好了不再问
        need(all(matters(g) for _, g, _ in self.asked) and (look or not self.asked), '用不着的那几档也去核实了')
        ever = {(g, version) for rows in (early, *(known for known, *_ in self.dropped), self.told) for g, version in union(rows).items()}
        need({(g, version) for version, g, _ in self.asked} <= ever, '长短对不上的、加密的，也去核实了')
        need(max(self.asked.values(), default=0) <= 2 and max(self.good.values(), default=0) <= 1, '同一个地址问多了')
        need(not self.more or self.kinds or not any(s and self.ways[version, g, False] == 'ok' for version, g, s in self.asked), '一口气解析很多个，直接的地址打得开，还去问了入口')
        need(not gated or not any(s for *_, s in self.asked), '播放入口拦着，还去问带签名的入口')

        # 五、最后列出来的。同一档先后核实过两份文件的，列大的那份
        best_of = {g for g in self.good if not any(o.id == g.id and o.low < g.low for o in self.good)}
        seen, left = union(self.told), lost(self.told, set(self.good))
        usable = {g for g, version in seen.items() if look and matters(g) and way(g, version) == 'ok'}
        top, own = max((g.side for g in seen), default=0), any(what == '自己' and gears for what, gears, _ in self.told)
        why = ''                                    # 网页这边没查成的原因
        if failed or left:
            page = '验证' in [what for what, *_ in self.rounds[-1][-1][1]] if self.rounds[-1] else self.resting == 'verify' or self.dropped and self.dropped[-1][2]
            why = 'verify' if (page if failed else gated or 'sign' in self.gates) else 'timeout'
        need(error is None or '人机验证' not in error or gated or why == 'verify', '没有哪里要验证，却说要')
        # 原来选的那一档（接着下一半的）：编号对得上，给的也还是那一份文件
        mine = {answered.get({'original': 'default'}.get(self.want, self.want)), *(g.file for g in {*usable, *best_of} if g.id == self.want)} - {None}
        file = lambda f: (min(f['width'], f['height']), f['vcodec'], f['filesize'])         # noqa: E731
        files = {f['format_id']: file(f) for f in out or ()}
        if self.want in files:
            need(files[self.want] in mine, '原来选的那一档，给的是别的文件')
        elif (self.want or out is None) and not mine & {*files.values()}:
            need(not mine, '原来选的那一档拿得到，却没有')
            errors = [how for ratio, how in zip(RATIOS, self.entry) if ratio in times and how in '54db']
            blocked = gated or why == 'verify' and (page_only or out is None and errors[-1:] in ([], ['4']))         # 断了网、服务器出错的，软件自己会再试
            need(out is not None or blocked or bool(re.search('HTTP Error|Connection broken', error)) == bool(errors), '没连上、说太频繁的，没有照实说')
            need(not blocked or error and '人机验证' in error, '原来选的那一档没拿到、一档也没有，是因为要验证，却没有说')
        # 手里只有列表自带的那份低清：入口一次都没答，网页也没给出别的，也不知道有没有更清楚的。不能当成解析好了，不然几十集悄悄都下成低清
        only = given and not answered and not done and not self.good and (why or not (own and top <= have))
        if out is None:
            need(self.want and '人机验证' in error or only or not (hand or usable or self.good), '手里有，却没解析成')
            return bad
        need(not only, '只有列表自带的低清，当成解析好了')
        got, ids = collections.Counter(map(file, out)), [f['format_id'] for f in out]
        if self.want:           # 接着下一半的：上次选的那一份，照文件认。换了叫法、换了入口给的都算；别的文件不能顶它的名字
            was = {'没有了': (1, 'h264', 1), '': next((g.file for g in ALL if g.id == self.want), None) or self.file({'original': 'default'}.get(self.want, self.want))}
            was = was.get(self.had) or self.file(self.had)
            now = {'formats': [dict(f) for f in out]}
            core.same_names({'formats': [dict(format_id=self.want, vcodec=was[1], filesize=was[2], **dict(zip(('width', 'height'), (was[0] * 16 // 9, was[0])[::-1 if self.tall else 1])))]},
                            now, mock.Mock(streams=[(self.want, 0)]))
            self.out = now['formats']
            need(({f['format_id']: file(f) for f in self.out}.get(self.want) == was) == (was in got), '上次选的那一份就在手里，却没认出来')
            need(len({f['format_id'] for f in self.out}) == len(self.out) and {*map(file, self.out)} >= {f for i, f in files.items() if i != self.want}, '认出来以后，别的几档乱了')
        best = max(h for h, *_ in got)
        rows = [o for o in core.build_options({'formats': out, 'extractor_key': 'DouyinShare', 'duration': 82}) if o.kind == 'video']
        menu, first_hand = [o.tag for o in rows], [file(f) for f in out if f['format_note']]            # first_hand：原画那一份
        listed = [g for rows in (early, *(known for known, *_ in self.dropped), self.told) for g, _ in wrote(rows)]          # 网页写过的每一份，同一档不止一份的也算
        raw = [tier(h) for h, *_ in first_hand if {g.file for g in listed if g not in self.quiet}.isdisjoint(first_hand)]          # 网页没有说它是几帧的
        need(self.want or not first_hand or rows[0].tag.startswith('原画'), '原画在手里，菜单里排第一的却不是它')
        need(hand | {g.file for g in best_of} == {*got}, '核实好的丢了，或者列了没有核实过的')
        need(all(any(o.id == g.id and o.low <= g.low for o in best_of) for g in usable), '网页给的打得开，却没列上')
        need(all(n == 1 or page_only and n == 2 and f == files.get(self.want) for f, n in got.items()), '同一份列了两遍')
        need(len({*ids}) == len(ids), '编号重了')
        need(all((f['ext'], f['acodec'], bool(f['http_headers'])) == ('mp4', 'aac', True) for f in out), '少写了格式、声音或者请求头')
        real, said = {g.file: g.fps for g in self.files_of}, {g.file for g in listed if g not in self.quiet}
        need(all(f.get('fps') in (None, real.get(file(f))) for f in out), '帧数写错了')
        need(all(f.get('fps') or file(f) not in said or 'ver=' not in f['url'] and tier(file(f)[0]) in raw for f in out), '网页说过是几帧的，没有写上')
        shown = {*best_of, *(g for g in listed if g.file in got and not g.hdr and tier(g.side) not in raw)}          # 播放入口给的，网页说过它是几帧的也算
        need(all(any(tag.endswith(g.tag) for tag in menu) for g in shown), '列上了，菜单里却选不到')
        need(all(tag[-1] == 'p' or tag.endswith(tuple(g.tag for g in self.files_of if g.file in got)) for tag in menu), '菜单里写着 60 帧、HDR，其实不是')
        need(all(self.files.get(f['vd_verified_url'] or f['url']) == file(f) for f in out), '下载时先用的那个地址，没有核实过')
        # 六、「原画未确认」「抖音只给到这档」
        why = why or ('verify' if gated else '' if 'default' in answered else 'timeout')
        says = {(f.get('vd_unconfirmed'), bool(f.get('vd_all_there_is'))) for f in out if file(f)[0] == best}
        all_there_is = not why and 0 < top <= best and (own or sure and top == best)
        need(says == {(None, False) if best >= side else (why or True, all_there_is)}, '「原画未确认」「抖音只给到这档」写得不对')
        need(not any(f.get('vd_unconfirmed') for f in out if file(f)[0] < best), '「原画未确认」标到低的那几档上了')
        walls = {*self.walls.values()} if self.walls else {'https://www.douyin.com/video/' + AID}          # 「去验证」打开的，要是真的拦过人的那一页
        need(all(f.get('vd_gate') in walls if f.get('vd_unconfirmed') == 'verify' else not f.get('vd_gate') for f in out), '「去验证」打开的不是拦人的那一页')
        # 七、网页给的，记下的是哪个地址。直接的过几个小时就失效，一口气解析很多个的记带签名的入口；入口拦着时记了也用不了
        for f in out:
            if 'ver=' in f['url']:
                sign = '/aweme/v1/play/' in f['url']
                need(not (sign and gated) and (sign or not self.more or self.kinds or gated or 'sign' in self.gates) and (not sign or f['vd_verified_url']), '网页给的，记下的地址用不了')
            ratio = re.search(r'ratio=(\w+)', f['url'])         # 播放入口的：记的是问它要这一档的地址，低档的入口下次可能给另一份
            need('ver=' in f['url'] and not ratio if f['format_id'] in IDS else ratio and (ratio[1] == {'original': 'default'}.get(f['format_id'], f['format_id']) or f['format_id'] == self.want), '记下的地址不是这一档的')
        return bad


@needs('yt_dlp')
class EveryQualityTest(unittest.TestCase):
    def setUp(self):
        self.ydl = self.enterContext(core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger(), 'skip_download': True}))

    def test_rules(self):
        """几千种情况，每一种都守规矩。没守住的：{哪一条: 第几种}"""
        bad = {}
        for seed in range(3000):
            for rule in Case(seed).broken(self.ydl):
                bad.setdefault(rule, seed)
        self.assertEqual(bad, {})

    def test_found_before(self):
        """复查时一种一种找出来过的，以前都悄悄少了一档、换成了另一份，或者不说是为什么。没写的：原片 4K，入口好好答、最高 1080p，整批解析，早先没记着；早先记着的地址都打不开了（原来选的那一档除外），新的都打得开"""
        low, fast, full = [Gear(576), Gear(720)], Gear(720, 1, 60), [g for g in ALL if not g.hdr]
        hd, uhd, smooth, hdr, mine = Gear(1080, 1), Gear(2160, 1), Gear(1080, 1, 60), Gear(1080, 1, 30, 1), Gear(1080, 0, 30, 0, -1)
        usual = dict(source=2160, entry='....', default='1080p', smooth=False, verified=False, more=True, browser=True, off=False, want='', given=0, given_bad='', row=None, age=3000, resting='', sign_gate=False,
                     tall=False, part=True, tail=False, twice='', kinds='', quiet=(), near=False, had='', files_of=BOTH)
        for name, change, ids, opened in (
                ('高清的列表先到，它自己的详情一档也没写', dict(visits=[[('列表', full), ('空的', [])]]), {'2160p60-h265', '1440p-h265'}, 1),
                ('高清的列表先到，它自己的详情回了空白：不用再开一次', dict(visits=[[('列表', full), ('空白', [])]]), {'2160p60-h265', '1440p-h265'}, 1),
                ('它自己的详情说最高就 720p，后到的列表也一样：还是「抖音只给到这档」', dict(visits=[[('自己', low), ('列表', low)]]), {'540p', '720p', 'default'}, 1),
                ('它自己的详情先到，普通的列表后到', dict(source=1080, entry='gggg', verified=True, given=720, visits=[[('自己', [*low, fast]), ('列表', low)]]), {'720p', '720p60-h265'}, 1),
                ('原画给的就是 720p60：菜单里要写着 60', dict(source=1080, entry='..5.', default=fast, visits=[[('自己', [*low, fast])]]), {'540p', '720p', 'default'}, 1),
                ('早先记着的 720p60 打不开了，换新的', dict(source=1080, entry='..33', row=('自己', [*low, fast]), visits=[[('自己', [*low, fast])]]), {'720p60-h265'}, 1),
                ('头一档出错、后面几档要验证，网页也没给：说的是要验证', dict(entry='5ggg', verified=True, visits=[[], []]), None, 2),
                ('接着下原画，只有原画要验证', dict(source=1080, entry='...g', verified=True, more=False, want='original', visits=[]), None, 0),
                ('原来选的早先记着、还打得开，更清楚的那一档换了新的', dict(more=False, want='1080p-h265', row=('列表', [hd, uhd]), visits=[[('自己', [Gear(2160, 1, 60)])]]), {'1080p-h265', '2160p60-h265'}, 1),
                ('同一档先后给了两份文件，原来下的是大的那份', dict(more=False, want='1080p-h265', visits=[[('列表', [hd, uhd]), ('自己', [Gear(1080, 1, low=1), uhd])]]), {'1080p-h265', '2160p-h265'}, 1),
                ('早先记着的是小的那份，换新的时候给了大的', dict(more=False, want='1080p-h265', row=('列表', [Gear(1080, 1, low=1), uhd]), visits=[[('自己', [hd, uhd])]]), {'1080p-h265', '2160p-h265'}, 1),
                ('早先的列表长短对不上，不挡着后面对得上的', dict(row=('别的', low), visits=[[('空的', []), ('列表', full)]]), {'2160p60-h265', '1440p-h265'}, 1),
                ('入口拦着，手里是列表自带的 720p，网页又给了 720p60：算解析好了', dict(source=1080, entry='3333', given=720, visits=[[('列表', [*low, fast])]] * 2), {'720p', '720p60-h265'}, 2),
                ('入口都答了，原画就是 1080p60，列表里写着', dict(source=1080, default=smooth, row=('列表', [smooth]), visits=[]), {'1080p', 'original'}, 0),
                ('作者传的是 1080p60 的原片，网页的单子里没有它：排第一的还是原画', dict(source=1080, default='原片', smooth=True, row=('列表', [Gear(1080, 0, 60)]), visits=[]), {'1080p', 'original'}, 0),
                ('作者传的是 1080p60 的原片，网页列着它、没写几帧：排第一的还是原画', dict(source=1080, default='原片', smooth=True, row=('列表', [mine, Gear(1080, 0, 60)]), quiet={mine}, visits=[]), {'1080p', 'original'}, 0),
                ('压过的那份 60 帧的矮一点点，菜单里也是 1080p：排第一的还是原画', dict(source=1080, default='原片', smooth=True, near=True, row=('列表', [Gear(1072, 0, 60)]), visits=[]), {'1080p', 'original'}, 0),
                ('同一档写了两份，入口给的是小的那份：也知道是 60 帧', dict(source=1080, default='原片', smooth=True, row=('列表', [mine._replace(fps=60), Gear(1080, 0, 60)]), visits=[]), {'1080p', 'original'}, 0),
                ('入口已经给了 720p60，网页里它的地址过期了：不算没查到，不用再打开网页', dict(source=1080, entry='..5.', default=fast, row=('自己', [*low, fast]), visits=[[('验证', [])]]), {'720p', 'default'}, 0),
                ('原画是 720p60，早先写着；地址过期了，去换新的又要验证', dict(entry='..5.', default=fast, row=('自己', [*low, fast, uhd]), visits=[[('验证', [])]]), {'720p', 'default'}, 1),
                ('60 帧的过期了，HDR 的还打得开', dict(source=1080, entry='..33', row=('自己', [smooth, hdr]), dead=[smooth], visits=[[('自己', [smooth, hdr])]]), {'1080p60-h265', '1080p-h265-hdr'}, 1),
                ('接着下 1080p，这次原画正好是同一份', dict(source=1080, more=False, want='1080p', visits=[]), {'1080p'}, 0),
                ('接着下 1080p，和 720p 是同一份、已经问到了，只有原画要验证：不用去验证', dict(source=720, entry='...g', verified=True, more=False, want='1080p', visits=[]), {'1080p'}, 0),
                ('接着下 1080p，这次只有原画的入口答了，给的就是那一份', dict(source=1080, entry='..3.', more=False, want='1080p', had='default', visits=[]), {'1080p'}, 0),
                ('接着下原画，这次原画的入口给了低的，那一份在 1080p 的入口上', dict(source=1080, default=fast, more=False, want='original', had='1080p', visits=[]), {'original', 'default'}, 0)):
            case, stale = Case(0), change.pop('dead', [g for g in BOTH if g.id != change.get('want')])
            change.setdefault('written', change.get('source', 2160))
            vars(case).update({**usual, **change}, ways=collections.defaultdict(lambda: 'ok', {(0, g, s): 'dead' for g in stale for s in (False, True)}))
            with self.subTest(name):
                self.assertEqual((case.broken(self.ydl), sum(map(len, case.rounds))), ([], opened))
                self.assertLessEqual(ids or set(), {f['format_id'] for f in case.out or ()})
                self.assertEqual(case.out is None, ids is None)
