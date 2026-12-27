"""抖音一个作品的画质：播放入口怎么答、合集列表和作品的网页各写了哪几档、哪些地址打得开、原来选的是哪一档，随便组合，每一种都查同一套规矩（X-200）。
解析一次的是 Case；下到一半重新解析一次、接不接得上的是 Resume。
真的走 extractors.py 和 douyin_detail.py，只有网络是假的。这几处互相牵着，一条一条补，补好一条又带出一条：改了就整个走一遍。
规矩只看「给过软件什么、打不打得开、它问了什么、最后列出了什么」，不照着代码的写法来：照着写的，代码想漏的它也一样漏。"""
import collections
import copy
import io
import json
import random
import re
import sys
import tempfile
import typing
import unittest
from unittest import mock

from app import config, core, douyin_source, fastdl, human_check, task_store
from testkit import BRIDGE, needs
from . import _TMP
from .sites import _gear
from .support import _cookie, core_settings

AID, PAGE_URL, GATE = '812', 'https://www.douyin.com/video/812', b'<title>\xe9\xaa\x8c\xe8\xaf\x81\xe7\xa0\x81\xe4\xb8\xad\xe9\x97\xb4\xe9\xa1\xb5</title>'       # 验证码中间页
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
HOSTS = {'': 'v5-a', '不许带': 'v96-hcc', '要带': 'v26-web'}         # 下载服务器认不认来源（Referer），一台一个脾气（WEB-59）


def allowed(url, headers):
    """这个地址的那台下载服务器，带着这样的请求头给不给"""
    return not url.startswith(f'https://{HOSTS["不许带" if "Referer" in headers else "要带"]}.')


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
    dumb: int = 0           # 网页一直没说它是 60 帧、HDR：软件只能当成普通的，叫的也是普通的名字

    @property
    def fast(self):
        """软件知道的：是不是 60 帧，是不是 HDR"""
        return (False, False) if self.dumb else (self.fps > 32, self.hdr > 0)

    @property
    def id(self):
        fast, hdr = self.fast
        return f'{self.side}p{self.fps if fast else ""}-h26{4 + self.h265}{"-hdr" * hdr}'

    @property
    def file(self):
        """是哪一份文件：(短边, 编码, 大小)"""
        return self.side, f'h26{4 + self.h265}', 10**8 if self.low < 0 else (self.side + self.h265 + 2 * (self.fps > 32) + 4 * self.hdr - 100 * self.low) * 10

    @property
    def grade(self):
        """多清楚；一样清楚的，60 帧、HDR 是另外一种"""
        return self.side, any(self.fast)

    @property
    def tag(self):
        fast, hdr = self.fast
        return f'{tier(self.side)}p{self.fps if fast else ""}{"HDR" * hdr}'

    def row(self, version, tall=False, kinds='', quiet=False, mute=False):
        got = _gear(*(self.side * 16 // 9, self.side)[::-1 if tall else 1], self.fps, self.h265, self.file[2] // 10, **({('HDR_type', 'HDR_bit')[tall]: '10'} if self.hdr and not mute else {}), **({'FPS': 0} if quiet or mute else {}))
        a, b, sign = (f'{u}&ver={version}' for u in got['play_addr']['url_list'])
        got['play_addr']['url_list'] = {'直接': [a], '签名': [sign]}.get(kinds, [a, b, sign])
        return got


ALL = [Gear(*x) for x in ((576,), (720,), (720, 1, 60), (1080,), (1080, 0, 60), (1080, 1), (1080, 1, 60), (1080, 1, 30, 1), (1440, 1), (2160, 1), (2160, 1, 60), (1072, 0, 60))]
ORIGINALS = [Gear(side, int(side > 1080), fps, 0, -1) for side in (720, 1080, 2160) for fps in (30, 60)]         # 作者的原片，网页的单子里有时候也有它
BOTH = [*ALL, *(g._replace(low=1) for g in ALL), *ORIGINALS]
NAMES = {g.row(0)['gear_name']: g for g in BOTH}
IDS = {x.id: (g.side, g.h265) for g in BOTH for x in (g, g._replace(dumb=1))}          # 网页那几份的叫法 → 去掉几帧、HDR，是哪一种


class Case:
    """第 seed 种情况。like：同一个作品过了一阵再解析一次，作者传的、抖音压出来的还是那几份"""

    def __init__(self, seed, like=None):
        r = random.Random(seed)
        pick, self.seed = r.choice, seed
        # 作者传的原片，短边多少；分享页写着多少（0 是没写）。编码要凑成 16 的倍数，1080 的写着 1088；剪辑软件凑出来的 1072，原片真的就是 1072
        self.source, self.written = pick((*((x, x) for x in (720, 1080, 2160) * 3), (1080, 1088), (2160, 2176), (716, 716), (1072, 1072), (2152, 2152), (pick((720, 1080, 2160)), 0)))
        self.full = self.written or self.source                     # 要是写了，写的是多少
        self.entry = pick((*ENTRY, ''.join(pick('.......fF534dbxhrg') for _ in RATIOS)))
        self.smooth = r.random() < .3                               # 作者传的是 60 帧的：入口的 1080p 压过，也还是 60 帧
        could = [g for g in ALL if g.side <= self.source and not (g.hdr and self.smooth)]
        self.default = pick(('原片', '原片', '1080p', *(g for g in could if g.fps > 32), *could))        # 入口的 default 给的是哪一份
        self.near = self.smooth and getattr(self.default, 'fps', 60) > 32 and r.random() < .2       # 压过的那份矮一点点，菜单里还是 1080p
        if like:
            self.source, self.full, self.smooth, self.near = like.source, like.full, like.smooth, like.near
            self.default = like.default if r.random() < .8 else pick(('1080p', *(g for g in ALL if g.side <= self.source and not (g.hdr and self.smooth))))         # 有时候给的换成了另一份
            self.written = self.full * (r.random() < .9)            # 写没写原片多大，每次各是各的
        self.verified, self.more, self.turn = r.random() < .5, r.random() < .5, 0            # turn：同一个作品第几次解析，地址每次都不一样
        self.browser, self.off = r.random() < .92, r.random() < .04         # 有没有浏览器；设置里关掉了「抖音高清和实况图」
        # 下载时重新解析的，原来选的是哪一档：都是一个一个来
        self.want = '' if self.more else pick(('', '', '540p', '720p', '1080p', 'default', 'original', *(g.id for g in ALL if g.side <= self.source)))
        # 那一档是哪一份文件：知道的；不知道、只记着叫什么的是 None
        self.mine = random.Random(seed * 11 + 5).choice((None, *(g.file for g in BOTH if self.want in (g.id, g._replace(dumb=1).id))))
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
        self.tall, self.part, self.tail = like.tall if like else r.random() < .5, r.random() < .5, r.random() < .3
        # 哪一份在哪一台下载服务器上，那台认不认来源。expired：打不开的地址里，哪些是过期了（怎么要都回 403），别的是连不上
        fussy = random.Random(seed * 7 + 3)
        self.fussy = {**{ratio: fussy.choice(('', '不许带', '不许带', '要带')) for ratio in RATIOS}, 'given': fussy.choice(('', '要带', '不许带')),
                      **{key: fussy.choice(('要带', '要带', '', '不许带')) for key in self.ways}}
        self.expired = {key for key in ('given', *self.ways) if fussy.random() < .6}
        self.landed, self.knocks = {}, collections.Counter()        # 播放入口转去的地址：{地址: 哪一份}；知道一台的脾气以前，在它那里碰过几次钉子
        self.lock, self.twice = pick(('is_drm_source', 'is_drm', 'is_encrypted', 'drm_type')), pick(('', '', '低 高', '高 低', '高 没有', '低 验证', '高 验证'))
        self.kinds = pick(('', '', '', '直接', '签名'))              # 网页给的每一档，只有直接的地址、只有带签名的入口，还是两种都有
        few = pick((0, 0, 0, .6))
        self.quiet = {(g, version, own) for g in BOTH if g.fps == 30 for version in range(6) for own in (False, True) if r.random() < few or g in mine and self.smooth}       # 网页没写它是几帧的：第几次、是不是它自己的详情，各写各的
        # 60 帧、HDR 的，也是有时候写、有时候不写：先后哪一次写了都知道；一直没写的，软件只能当成普通的
        most = fussy.choice((0, 0, 0, .4, .8, 1))
        self.mute = {(g, version, own) for g in BOTH if g.grade[1] for version in range(6) for own in (False, True) if fussy.random() < most}
        self.files_of = [g for g in BOTH if g.low >= 0 or g in mine]
        self.told = []              # 告诉过软件、它没有忘掉的：[(谁说的, 哪几档, 第几次的地址)]
        self.rounds = [[]]          # 忘掉一次算一轮，每一轮打开了几次网页：[(打开以前知道什么, 这次说了什么)]
        self.dropped = []           # 每次忘掉的时候：[(知道什么, 已经核实好了哪几档, 抖音的网页要没要验证)]
        from yt_dlp.networking import Response, exceptions
        self.ex, self.net, self.reply_of = core.yt().extractors, exceptions, Response

    def __repr__(self):
        name = lambda g: g.id + {0: '', 1: '（低）', -1: '（原片）'}[g.low]         # noqa: E731
        show = lambda rows, n=0: ' → '.join(f'{what}{[name(g) + "（没写几帧）" * ((g, n, what in OWN) in self.quiet) + "（没写几帧、HDR）" * ((g, n, what in OWN) in self.mute) for g in gears]}' if gears else what for what, gears in rows)         # noqa: E731
        many = sum(map(len, self.rounds))
        return (f'{self.seed}: 原片 {self.source}{f"（写着 {self.written}）" * (self.written != self.source)} 入口 {self.entry} default {self.default if isinstance(self.default, str) else self.default.id}{"（60 帧）" * self.smooth}{"（矮一点点）" * self.near} 自带 {self.given}{self.given_bad} 补问 {self.twice or "一样"} '
                f'原来选的 {self.want or "没有"}{self.mine or ""} {"整批" if self.more else "单个"} {"验证过" if self.verified else "没验证过"} {"" if self.browser else "没有浏览器"} {"关掉了" if self.off else ""} '
                f'{"网页歇着：" + self.resting if self.resting else ""}\n  早先记着 {show([self.row]) + f" {self.age} 秒前" if self.row else "没有"}\n  打开网页 {[show(v, n) or "一直没来" for n, v in enumerate(self.visits[:max(1, many)], 1)]}'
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
        """解析时问一个地址。和软件里一样，隔着 douyin_source 去要"""
        try:
            return douyin_source.wrap(self.serve)(req)
        except self.net.RequestError as e:
            raise self.ex.ExtractorError(f'HTTP Error: {e}', cause=e, expected=True) from None

    def serve(self, req):
        """假的播放入口和下载服务器。入口自己不管来源，每次转到一台下载服务器的一个新地址，给不给是那一台说了算"""
        self.bare |= not {'User-Agent', 'Range'} <= {*req.headers} or req.extensions.get('timeout', 99) > 15
        at, whole = req.url, req.headers['Range'] == 'bytes=0-65535'            # whole：从头要的，别的是再要后面那一段

        def reply(h, codec, size, body=b'....ftyp', odd=''):
            info, media = json.dumps([*(h * 16 // 9, h)[::-1 if self.tall else 1], codec]).encode(), body == b'....ftyp'
            if whole:
                body += b'' if media and self.tail else info
                span = f'bytes 0-{len(body) - 1}/{size}'
                if media:
                    self.files[at] = h, codec, size
            else:
                body, span = info.ljust(100), f'bytes 100-199/{size}'
            got = io.BytesIO(body)
            got.url, got.status, got.headers = at, 200, {'Content-Length': str(size)}
            if not whole or odd or media and self.part:
                got.status, got.headers = 206, {'Content-Length': str(len(body)), 'Content-Range': span}
            if odd == '一半':
                got.headers['Content-Range'] = f'bytes 0-{len(body) + 9}/{size}'
            elif odd == '没说':
                del got.headers['Content-Range']
            elif odd == '断了':
                got.read = mock.Mock(side_effect=self.net.TransportError('断了'))
            self.replies.append(got)
            return got

        def wall(who):
            self.gates.add(who)
            self.walls[who] = at
            return reply(0, '', 99, GATE)

        def lost(status=0):
            raise self.net.HTTPError(self.reply_of(io.BytesIO(), at, {}, status)) if status else self.net.TransportError('没连上')

        def arrive(rule, *what, own=None):
            """到了一台下载服务器。它不认这样的来源就不给，换一种直接来要，给的还是这一份 what。own：网页列着的是哪一份"""
            nonlocal at
            if '/aweme/v1/play/' in at:
                at = f'https://{HOSTS[rule]}.douyinvod.com/{self.turn}-{len(self.landed)}'
                self.landed[at] = rule, what, own
            if not allowed(at, req.headers):
                self.knocks[at not in self.landed and rule] += 1
                self.replies.append(io.BytesIO())           # 换一种再要之前，这一个要关掉
                raise self.net.HTTPError(self.reply_of(self.replies[-1], at, {}, 403))
            if own and whole:
                self.good[own] += 1
            return reply(*(what if whole else what[:3]))
        if at in self.landed:
            rule, what, own = self.landed[at]
            return arrive(rule, *what, own=own)
        if 'given' in at:
            h, codec, size = Gear(self.given).file
            if self.given_bad == '打不开':
                lost(403 if 'given' in self.expired else 0)
            return (reply(0, '', 99, GATE) if self.given_bad == '要验证' else
                    arrive(self.fussy['given'], h, 'h265' if self.given_bad == '编码不一样' else codec, size + (self.given_bad == '大小不一样')))
        if 'snssdk' not in at:
            name, version = re.search(r'(\d+-\d+-\d-\d+-mp4).*ver=(\d)', at).groups()
            g, sign = NAMES[name], '/aweme/v1/play/' in at
            self.asked[int(version), g, sign] += whole
            if sign and self.sign_gate:
                return wall('sign')
            way = self.ways[int(version), g, sign]
            if way == 'dead':
                lost(403 if (int(version), g, sign) in self.expired else 0)
            return arrive(self.fussy[int(version), g, sign], g.side, g.file[1], g.file[2] + (way == 'other'), own=g if way == 'ok' else None)
        ratio = re.search(r'ratio=(\w+)', at)[1]
        how = self.entry[[*RATIOS].index(ratio)]
        self.plays[ratio] += 1
        if how in '534d' or how == 'f' and self.plays[ratio] == 1:
            lost({'3': 403, '4': 429, 'd': 0}.get(how, 502))
        if how in 'gs':
            return wall('entry')
        what = self.twice.split()[min(self.plays[ratio] - (how in 'fF'), 2) - 1] if ratio == 'default' and self.lower() and how in '.fF' else '高'
        if what == '验证' and not (how == 'F' and self.plays[ratio] == 1):
            return wall('entry')
        odd = {'h': '一半', 'r': '没说', 'b': '断了', 'F': '断了' if self.plays[ratio] == 1 else ''}.get(how, '')
        if what == '没有' and not odd:
            lost()
        return arrive(self.fussy[ratio], *(self.file(ratio) if what == '高' else self.lower()), b'....nope' if how == 'x' else b'....ftyp', odd)

    def fetch(self, url, headers):
        """下载的时候照这样的请求头去要，给不给"""
        from yt_dlp.networking import Request
        try:
            return self.request(Request(url, headers={**headers, 'Range': 'bytes=0-65535'}))
        except self.ex.ExtractorError:
            return None

    def lower(self):
        """原画补问的那两次，给得低的那次是哪一份。两次一样的、不补问的是空的"""
        side = self.file('default')[0]
        return next((g.file for g in ALL if g.side < side and not g.h265), None) if self.twice and self.written and side < self.source else None

    def item(self, gears, version, own, seconds=82, **play):
        w, h = (self.written * 16 // 9, self.written)[::-1 if self.tall else 1]
        return {'aweme_id': AID, 'mix_info': {'mix_id': '7'}, 'video': {'width': w, 'height': h, 'duration': seconds * 1000 + 34, 'play_addr': {'uri': 'v', **play}, 'bit_rate': [
            self.at(self.fussy[version, g, False], g.row(f'{version}&turn={self.turn}', self.tall, self.kinds, *((g, version, own) in few for few in (self.quiet, self.mute)))) for g in gears]}}

    @staticmethod
    def at(rule, row):
        """这一档直接的地址，在认不认来源是 rule 的那台下载服务器上"""
        row['play_addr']['url_list'] = [re.sub(r'v\d\.example\.invalid', f'{HOSTS[rule]}.douyinvod.com', u) for u in row['play_addr']['url_list']]
        return row

    def tab(self, page, _cookies, watch):
        from app import douyin_comments
        if not self.browser:
            raise douyin_comments.NoPage('没有')
        version, come, said, since = sum(map(len, self.rounds)) + 1, [], [], self.now
        self.rounds[-1].append((list(self.told), said))
        for what, gears in self.visits[version - 1]:
            at, body = 'aweme/detail/?aweme_id=' + (AID if '别人' not in what else '999'), {'aweme_detail': self.item(gears, version, True, 30 if what == '自己别的' else 82) if what in ('自己', '空的', '加密', '自己别的') else None}
            if what == '加密':
                body['aweme_detail']['video'][self.lock] = 1
            elif what in ('列表', '别的'):
                at, body = 'mix/aweme/?mix_id=7', {'aweme_list': [self.item(gears, version, False, 82 if what == '列表' else 30)]}
            elif '不给看' in what:
                body['filter_detail'] = {'aweme_id': AID, 'filter_reason': 'x'}
            elif '列表' in what:
                at, body = 'mix/aweme/?mix_id=7', {'aweme_list': [{**self.item([], version, False), 'aweme_id': '999'}] if '别人' in what else None}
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
        ie, self.info = ex.DouyinShareIE(ydl), None
        side, codec, size = self.mine or (0, '', 0)
        ydl.params.update(vd_more=self.more, vd_want={self.want: self.mine and (size, *(side * 16 // 9, side)[::-1 if self.tall else 1], codec)} if self.want else {})
        with mock.patch.dict(douyin_source._wants, clear=True), mock.patch.multiple(dd, _seen={}, _told={}, _fails=0, _again=0.0, _why='', _none=False, _asked=0.0, time=clock, forget=forgetting), \
                mock.patch.multiple(human_check, _page={}, _done={}, _jar={}, _moved=float('-inf'), time=clock), mock.patch.object(douyin_comments, 'open_tab', self.tab), \
                mock.patch.multiple(ex, time=clock, _douyin_pace=pace, _entry_pace=ex._Pace(99, 0), page_fetch=None if self.off else lambda *_a: None, _douyin_items={},
                                    mp4_info_range=lambda head, _size: (100, 199) if head == b'....ftyp' else None,
                                    probe_mp4_header=lambda head: json.loads(head[8:]) if head[4:8] == b'ftyp' and head[8:] else (0, 0, None)), \
                mock.patch.multiple(ie, create=True, _request_webpage=self.request, to_screen=lambda *_a: None):
            if self.row:
                item = self.item(self.row[1], 0, self.row[0] in OWN, 30 if '别的' in self.row[0] else 82)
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
            mine = self.at(self.fussy['given'], Gear(self.given).row(0, self.tall))['play_addr'] if self.given else None
            work = self.item([], 0, True, **{**mine, 'uri': 'v', 'url_list': [mine['url_list'][0] + 'given']} if mine else {})
            try:
                with mock.patch.object(ie, '_fetch_item', return_value=work), mock.patch.object(ex, '_look_around'):
                    self.info = ie._real_extract(PAGE_URL)
                return self.info['formats'], None
            except ex.ExtractorError as e:
                return None, str(e)
            finally:
                self.tired, self.wants = dd._fails, dict(douyin_source._wants)
                self.resting_now = pace.entry > 0, dd._why == 'verify' and dd._again > self.now         # 播放入口、抖音的网页，记没记着要歇

    def whole(self, ydl):
        """parse 以后，和软件里一样整理好的这个作品。没解析成的是 None"""
        return self.info and ydl.sanitize_info(ydl.process_ie_result({**self.info, 'extractor': 'douyin:share', 'extractor_key': 'DouyinShare'}, download=False), True)

    # ---------------------------------------------------------------- 规矩
    def broken(self, ydl):
        """哪几条规矩没守住"""
        ago = [(*self.row, 0)] if self.row else []            # 早先写着的。地址过期了，哪一份是几帧还作数
        early = ago if self.age <= 9000 and self.row and (self.row[1] or self.row[0] in OWN) else []
        self.out, self.error = out, error = self.parse(ydl)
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
            second = again and self.lower() is not None and how in '.fF' and self.twice          # 补问的那次，给的和头一次不一样
            again += second == '高 没有'            # 补问的那次没连上，再试一次
            times[ratio] = min(tries, {'.': 1 + again, 'f': 2 + again, 'F': 2 + again, 'g': 1, 's': 0}.get(how, tries))
            if how in '.fF':
                answered[ratio] = self.lower() if second == '低 验证' else self.file(ratio)          # 补问的时候才要验证的，头一次给的还算数
                gated = '验证' in (second or '')
        self.answered = answered
        need(dict(self.plays) == {k: n for k, n in times.items() if n}, '播放入口问的次数不对')
        # 哪里要验证，就歇着哪里，后面排着的不再去撞。带签名的入口两边都算
        need(self.resting_now == (gated or 'sign' in self.gates, self.resting == 'verify' or bool({'page', 'sign'} & self.gates)), '要人机验证的，没有歇着；或者没要却歇着')
        need(all(end - start <= 20 for start, end in self.stays), '网页开着等太久')
        need(not self.bare, '问的时候没带浏览器标识，或者没说只要开头那一段、最多等几秒')
        need(all(r.closed for r in self.replies) and len(self.stays) == sum(map(len, self.rounds)), '连接、网页没有关')
        stop = gated and (self.off or not self.verified)
        need(not stop or self.rounds == [[]] and not self.asked, '播放入口要验证，用户还没做过：别的网页也不去开')
        if stop and not (self.want and answered):           # 重新解析的，原来选的那一份也许已经拿到了，才往下走
            need(error and '人机验证' in error, '播放入口要验证，用户还没做过：该停在这里')
            return bad
        given = {Gear(self.given).file} if low else set()
        hand = {*answered.values(), *given}
        have = max((h for h, *_ in hand), default=0)
        done, sure = 0 < side <= have, not gated and {'1080p', 'default'} <= {*answered}          # 和原片一样清楚了；播放入口最清楚的是哪一份，问到了没有
        got = self.mine in hand                     # 原来选的那一份文件，播放入口已经给了：不用再去找，列表里同名的是另一份也一样
        page_only, sign = self.want in IDS and not got, not (self.sign_gate or gated)           # 原来选的是不是网页才给的；带签名的入口能不能用
        mine = page_only and self.mine              # 知道是哪一份文件的话，是这一份
        look = not self.off and not stop and bool(page_only or not done and (side or gated))         # 用不用得着网页给的。不知道原片多大的，入口拦着才去看

        # 二、网页给过什么：哪几档有用，打不打得开。past：早先写过、后来忘掉了的，哪一份是几帧、是不是 HDR 还记着
        past = [[*ago, *(row for rows, *_ in self.dropped[:n] for row in rows)] for n in range(len(self.dropped) + 1)]

        def spoken(rows, but=self.quiet | self.mute):
            """[(写着的每一份, 说没说它是几帧)]。几帧、是不是 HDR，照文件认：长短对不上的那份列表里写的也算"""
            return [(g, (g, version, what in OWN) not in but) for what, gears, version in rows if what != '加密' for g in gears]

        def names(*told):
            """网页这样说过以后，每一份软件当它是什么：没说过是 60 帧、HDR 的，就是普通的"""
            known = {g.file for rows in told for g, said in spoken(rows, self.mute) if said}
            return lambda g: g if g.file in known or not g.grade[1] else g._replace(dumb=1)

        def wanted(g):          # 原来选的那一份。只知道叫什么的，是那一种就算：这次写没写它是 60 帧、HDR，叫法会变，都要核实一下，是不是同一份最后照文件认
            return not got and (g.file == mine if mine else IDS[g.id] == IDS.get(self.want))

        def order(g):           # 同一档不止一份的，列哪一份：原来选的，然后是大的
            return g.file == mine, g.file[2]

        def matters(g):
            return g.file not in hand and (wanted(g) or not done and g.grade > (have, sure))         # 入口没答全：一样清楚的 60 帧、HDR 也要；入口已经给了的同一份，不用再问

        def wrote(rows):
            """[(写着的每一份, 第几次的地址, 写到这里为止)]。它自己的详情说是加密的、长短对不上的，前面写的都不要了；列表里长短对不上的不算，和它自己的详情对不上的也不算"""
            got, off = [], False
            for n, (what, gears, version) in enumerate(rows, 1):
                if what in ('加密', '自己别的'):
                    got = []
                off = what == '自己别的' or off and what not in ('自己', '空的', '加密')
                got += [(g, version, rows[:n]) for g in gears if what == '自己' or what == '列表' and not off]
            return got

        def union(rows, past):
            """{哪一档: 最后一次是第几次的地址}。同一档给过两份文件的，是原来选的、大的那份，谁先来都一样"""
            best, call = {}, names(past, rows)
            for g, version in ((call(g), version) for g, version, _ in wrote(rows)):
                if order(g) >= order(best.get(g.id, (g,))[0]):
                    best[g.id] = g, version
            return dict(best.values())

        def way(g, version):
            """这一档的地址：打得开、打得开可是内容不一样、都打不开。入口要验证的也算打不开：做完了，它给的也许就是对的"""
            g = g._replace(dumb=0)
            got = self.kinds != '签名' and self.ways[version, g, False], self.kinds != '直接' and (self.ways[version, g, True] if sign else '要验证')
            return 'ok' if 'ok' in got else 'other' if 'other' in got and '要验证' not in got else 'dead'

        def missed(g, good, *told):
            """g 没连上，用户是不是少看见一种，或者只有码率低的那一份。播放入口已经给了的（网页写过它是几帧）也算有。关掉了 HDR 的，只看普通的里面最清楚的；开着的，看最清楚的那一档有没有 HDR 的"""
            call, (fast, hdr) = names(*told), g.fast
            got = [(have, sure, 0), *((o.side, *o.fast) for o in (*filter(matters, good), *(call(o) for rows in told for o, _ in spoken(rows) if o.file in hand)) if o.id != g.id or o.file[2] >= g.file[2])]
            if not hdr:
                return (g.side, fast) > max((side, high) for side, high, hdr in got if not hdr)
            top = max(side for side, *_ in got)
            return g.side > top or g.side == top and not any(side == top and hdr and high >= fast for side, high, hdr in got)

        def lost(rows, good, past):
            """写着、一个地址也没连上的：原来选的那一档，或者用户因此少看见一种的。good：核实好了的"""
            good = {*map(names(past, rows), good)}
            seen = {g: version for g, version in union(rows, past).items() if matters(g) and g not in good} if look else {}
            return [g for g in seen if way(g, seen[g]) == 'dead' and (wanted(g) or missed(g, good, past, rows))]

        def enough(rows, past):
            """这些够不够用，不用再打开网页：它自己的网页说过了；或者列表里写着更清楚的，和手里一样清楚、入口又都答了。原来选的那一份也要在里面，只知道叫什么的，照记下的时候的叫法找"""
            seen = {g.file: (g, names(past, until)(g).id) for g, _, until in wrote(rows)}.values()
            top = max((g.side for g, _ in seen), default=0)
            return any(what in OWN for what, *_ in rows) or (not page_only or any(g.file == mine if mine else name == self.want for g, name in seen)) and (done or top > have or top == have > 0 and sure)

        def came(visit, past):
            """这一次打开有结果：它自己的网页说了；或者只等来列表，够用，也没有弹验证"""
            before, said = visit
            kinds = [what for what, *_ in said]
            return any(what in OWN for what in kinds) or '列表' in kinds and '验证' not in kinds and enough([*before, *said], past)

        # 三、网页该打开几次
        for n, visits in enumerate(self.rounds):
            can = look and self.browser and not self.resting and not (self.dropped[n - 1][2] if n else enough(early, ago))        # 带签名的入口也在抖音的网站上：要验证了，就不再打开
            asks_again = visits and self.more and not came(visits[0], past[n]) and '验证' not in [what for what, *_ in visits[0][1]]         # 一口气解析很多个，一时没拿到的隔几秒再试一次
            need(len(visits) == (0 if not can else 2 if asks_again else 1), f'网页打开的次数不对（第 {n + 1} 轮）')
            tabs = self.stays[sum(map(len, self.rounds[:n])):][:len(visits)]
            need(all(b[0] - a[1] >= 4 for a, b in zip(tabs, tabs[1:])), '没拿到的马上又去开，没有隔几秒')
        opened = [visit for visits in self.rounds for visit in visits]
        for script, (_, said) in zip(self.visits, opened):
            kinds = [what for what, _ in script]        # 等到它自己的详情为止（列表里写得再全也等一下）；后面还有别的要解析的，再等等列表
            until = next((n for n, what in enumerate(kinds) if what in (*OWN, *BLANK) and not self.more), len(kinds))
            need([what for what, *_ in said] == kinds[:until + 1], '网页正要给的，没有等')
        last = opened[-1] if opened else None
        first, failed = (look and self.browser and not (came(self.rounds[n][-1], past[n]) if self.rounds[n] else enough([] if self.dropped and n else early, past[n])) for n in (0, -1))      # 没看成
        need(bool(self.tired) == bool(last and not came(last, past[-1 if self.rounds[-1] else 0]) and '验证' not in [what for what, *_ in last[1]]), '网页没拿到，要记着歇一会儿；拿到了、要验证的不算')
        known, good, _ = self.dropped[0] if self.dropped else (self.told, {*+self.good}, False)
        old = self.age > 600 and any(union(known, ago)[g] == 0 for g in lost(known, good, ago))               # 打不开的里面有早先记着的，换新的也许就好了
        need(len(self.dropped) == bool(old and not first), '早先记着的打不开，要忘掉、换新的；刚拿到的、没看成网页的不用')
        # 四、网页给的地址：用得着的才去核实，一个地址最多问两次，核实好了不再问
        call = names(past[-1], self.told)
        need(all(matters(call(g)) for _, g, _ in self.asked) and (look or not self.asked), '用不着的那几档也去核实了')
        ever = {(g.file, version) for rows, gone in zip([known for known, *_ in self.dropped] + [self.told], past) for g, version in union(rows, gone).items()}
        need({(g.file, version) for version, g, _ in self.asked} <= ever, '长短对不上的、加密的，也去核实了')
        need(max(self.asked.values(), default=0) <= 2 and max(self.good.values(), default=0) <= 1, '同一个地址问多了')
        need(all(n == 1 for key, n in self.asked.items() if self.ways[key] != 'dead' and not (self.sign_gate if key[2] else self.fussy[key] == '不许带')), '网页给的地址没带来源去问，或者入口转去的不给、又回头问入口，多问了一次')
        need(not self.knocks['要带'] and self.knocks['不许带'] <= 3, '同一台下载服务器，知道它的脾气了还去碰钉子')           # 三个一起问的，才会一起碰
        need(not self.more or self.kinds or not any(s and self.ways[version, g, False] == 'ok' for version, g, s in self.asked), '一口气解析很多个，直接的地址打得开，还去问了入口')
        need(not gated or not any(s for *_, s in self.asked), '播放入口拦着，还去问带签名的入口')

        # 五、最后列出来的。同一档先后核实过两份文件的，列原来选的、大的那份
        good = {*map(call, +self.good)}
        best_of = {g for g in good if not any(o.id == g.id and order(o) > order(g) for o in good)}
        seen, left = union(self.told, past[-1]), lost(self.told, {*+self.good}, past[-1])
        usable = {g for g, version in seen.items() if look and matters(g) and way(g, version) == 'ok'}
        top, own = max((g.side for g in seen), default=0), any(what == '自己' and gears for what, gears, _ in self.told)
        why = ''                                    # 网页这边没查成的原因
        if failed or left:
            page = '验证' in [what for what, *_ in self.rounds[-1][-1][1]] if self.rounds[-1] else self.resting == 'verify' or self.dropped and self.dropped[-1][2]
            why = 'verify' if failed and page or left and (gated or 'sign' in self.gates) else 'timeout'         # 带签名的入口明确说了要验证的，先说这个：做完就拿得到。网页没有给也一样
        self.blocked = gated or why == 'verify'
        need(error is None or '人机验证' not in error or gated or why == 'verify', '没有哪里要验证，却说要')
        # 手里只有列表自带的那份低清：入口一次都没答，网页也没给出别的，也不知道有没有更清楚的。不能当成解析好了，不然几十集悄悄都下成低清
        only = given and not answered and not done and not self.good and (why or not (own and top <= have))
        if out is None:         # 一份也没有，要说对是为什么。断了网、服务器出错的，软件自己会再试；原来选的只有网页才给的，网页要验证就说要验证
            errors = [how for ratio, how in zip(RATIOS, self.entry) if ratio in times and how in '54db']
            blocked = gated or why == 'verify' and (page_only or errors[-1:] in ([], ['4']))
            need(blocked == ('人机验证' in error), '没解析成，要不要人机验证说得不对')
            need(blocked or bool(re.search('HTTP Error|Connection broken', error)) == bool(errors), '没连上、说太频繁的，没有照实说')
            need(only or not (hand or usable or self.good), '手里有，却没解析成')
            return bad
        need(not only, '只有列表自带的低清，当成解析好了')
        need(self.info['vd_shut'] == self.blocked, '有没有哪里要人机验证，记得不对')            # 接着下的，原来选的那一份没找到时要说
        file = lambda f: (min(f['width'], f['height']), f['vcodec'], f['filesize'])         # noqa: E731
        got, ids = collections.Counter(map(file, out)), [f['format_id'] for f in out]
        need(all(file(f) in ({g.file for g in map(call, BOTH) if g.id == i} if i in IDS else given if i == low else {answered.get('default' if i == 'original' else i)}) for i, f in zip(ids, out)), '叫的是这一档，给的是别的文件')
        best = max(h for h, *_ in got)
        rows = [o for o in core.build_options({'formats': out, 'extractor_key': 'DouyinShare', 'duration': 82}) if o.kind == 'video']
        menu, first_hand = [o.tag for o in rows], [file(f) for f in out if f['format_note']]            # first_hand：原画那一份
        line = lambda f: (tier(min(f['width'], f['height'])), max(f.get('fps') or 0, 32), f.get('dynamic_range') or 'SDR', bool(f['format_note']), f['vcodec'])         # noqa: E731
        listed = [row for rows in (ago, *(known for known, *_ in self.dropped), self.told) for row in spoken(rows)]          # 网页写过的每一份，同一档不止一份的也算
        real, said = {g.file: g.fps for g in self.files_of}, {g.file for g, fps in listed if fps}
        need(self.want or not first_hand or rows[0].tag.startswith('原画'), '原画在手里，菜单里排第一的却不是它')
        picked = [f for o in rows for f in out if f['format_id'] == o.streams[0][0]]
        need(all(f['filesize'] == max(x['filesize'] for x in out if line(x) == line(f)) for f in picked), '同一行有两份文件，菜单指的是小的那份')
        need(hand | {g.file for g in best_of} == {*got}, '核实好的丢了，或者列了没有核实过的')
        need(all(any(o.id == g.id and order(o) >= order(g) for o in best_of) for g in usable), '网页给的打得开，却没列上')
        need({*got.values()} == {1}, '同一份列了两遍')
        need(len({*ids}) == len(ids), '编号重了')
        need(all((f['ext'], f['acodec'], bool(f['http_headers'])) == ('mp4', 'aac', True) for f in out), '少写了格式、声音或者请求头')
        need(all(f.get('fps') in (None, real.get(file(f))) for f in out), '帧数写错了')
        need(all(f.get('fps') or file(f) not in said for f in out), '网页说过是几帧的，没有写上')
        shown = {*best_of, *(call(g) for g, *_ in listed if g.file in got and not g.hdr)}          # 播放入口给的，网页说过它是几帧的也算
        need(all(any(tag.endswith(g.tag) for tag in menu) for g in shown), '列上了，菜单里却选不到')
        need(all(tag[-1] == 'p' or tag.endswith(tuple(g.tag for g in self.files_of if g.file in got)) for tag in menu), '菜单里写着 60 帧、HDR，其实不是')
        need(all(self.files.get(f['vd_verified_url'] or f['url']) == file(f) for f in out), '下载时先用的那个地址，没有核实过')
        need(all(allowed(f['vd_verified_url'] or f['url'], f['http_headers']) for f in out), '照列出来的请求头去下，那台服务器不给')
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
            need('ver=' in f['url'] and not ratio if f['format_id'] in IDS else ratio and ratio[1] == {'original': 'default'}.get(f['format_id'], f['format_id']), '记下的地址不是这一档的')
        # 八、下载：先用核实过的那个地址，过期了退回入口。网都好好的，照列出来的请求头去要，两个都要给；软件重开过、不记得哪一台是什么脾气了，也一样
        later = copy.copy(self)
        vars(later).update(entry='....', given_bad='', sign_gate=False, twice='', ways=collections.defaultdict(lambda: 'ok'))
        for wants in (self.wants, {}):
            with mock.patch.dict(douyin_source._wants, wants, clear=True):
                need(all(later.fetch(url, f['http_headers']) for f in out for url in (f['vd_verified_url'], f['url']) if url), '照列出来的请求头去下，有一个地址不给')
        return bad


class Resume:
    """下到一半，地址过期了：重新解析一次，照原来选的那一份接着下。两次解析各碰到什么、两次之间设置改没改、软件关没关过，随便组合。
    电脑的、手机的，走的都是真的代码：这次拿得到原来那一份的都要接上，拿不到的要说对是为什么"""

    def __init__(self, ydl, folder):
        sys.path.insert(0, BRIDGE)
        import android_bridge
        from app.history import History, video_key
        self.ydl, self.folder, self.b, self.history = ydl, folder, android_bridge, History(':memory:')
        self.history.add_parse('video', video_key({'id': AID, 'extractor_key': 'DouyinShare', 'webpage_url': PAGE_URL}), '', '', '', PAGE_URL)
        self.manager = core.DownloadManager(core_settings, lambda t: None, lambda *_: None)
        self.stop = mock.Mock(**{'is_cancelled.return_value': False})

    def answer(self, want, got, error):
        """重新解析一次，网站给的就是这个。want：要说清楚原来选的是哪一份（重开以后接上了再过期一次的，那时已经知道是哪一份了，不看）。找运行环境、另开一个线程去等，和这里要查的无关，太慢，不走"""
        asked = []

        def extract(opts, *_a, **_k):
            asked.append(opts['vd_want'])
            if asked[0] != want:
                raise AssertionError(f'原来选的是哪一份，说的是 {asked}')
            if error:
                raise core.yt().DownloadError('ERROR: ' + error)
            return copy.deepcopy(got)
        return mock.patch.multiple(core, extract=extract, ensure_js_runtime=lambda *_a: None, base_options=lambda *_a: {})

    def task(self, info, opt, saved=''):
        """电脑上的一个任务。saved：关掉软件再打开的，存下的时候是暂停着、失败了，还是以前的版本留下的（2.9.8 没记几帧、是不是原画和 HDR；2.9.0 连原来有哪几档都没记，只能照名字）"""
        task = core.DownloadTask(core.ParsedVideo(PAGE_URL, info, '标题', '抖音', 82, '', [opt]), opt, self.folder)
        if saved:
            task.status = core.PAUSED if saved == '暂停' else core.FAILED
            with mock.patch.object(config, 'read_json', return_value=json.loads(json.dumps(task_store._snapshot([task])))):
                task, = task_store.load()
            if saved == '2.9.8':
                task.video.info['formats'] = [{k: v for k, v in f.items() if k not in ('format_note', 'fps', 'dynamic_range')} for f in task.video.info['formats']]
            elif saved == '2.9.0':
                del task.video.info['formats']
        return task

    def reopened(self, token, choice):
        """手机重开以后：任务里只记着一串对照用的，没有原来的各档。接上以后再过期一次，也还接得上"""
        said = json.loads(self.b.video_resume(token, self.folder, self.stop))
        if 'key' not in said:
            raise ValueError(said['error'])
        info, options, at = self.b.results.selection(said['key'], said['choice'])
        if said['choice'] != choice or said['restart'] or at < 0:
            raise AssertionError('接上的不是原来选的那一行')
        info = self.b._refresh_info(said['key'], options[at], self.stop, True)
        self.b.release_result(said['key'])
        return info

    def broken(self, seed):
        """第 seed 种，哪几条规矩没守住"""
        with mock.patch.multiple(self.b, _history=self.history, _core=core, _show_hdr=True, _codec_pref='compat'), mock.patch.object(fastdl, 'cancellable', lambda work, _stopped: work()), \
                mock.patch.object(self.ydl, 'pre_process', lambda info, *_a: (info, None)):
            return self._broken(seed)

    def _broken(self, seed):
        r, bad, b = random.Random(seed), [], self.b
        pick, settings = r.choice, lambda: dict(_show_hdr=r.random() < .7, _codec_pref=pick(('compat', 'compat', 'quality', 'best')))

        def need(ok, why):
            if not ok:
                bad.append(why)

        def files(info):
            return {f['format_id']: tuple(f.get(k) for k in ('width', 'height', 'vcodec', 'filesize')) for f in info.get('formats') or []}

        def written(info):          # 每一行怎么写的：是不是原画、HDR、几帧
            return {f['format_id']: tuple(f.get(k) or None for k in ('format_note', 'dynamic_range', 'fps')) for f in info['formats']}

        def which(f):
            return *(f.get(k) for k in ('width', 'height', 'vcodec', 'filesize')), blank and f['format_id']

        def says(info):             # 最清楚的那几行怎么说的：「原画未确认」「抖音只给到这档」，为什么，去哪里验证
            return {tuple(f.get(k) or None for k in ('vd_unconfirmed', 'vd_all_there_is', 'vd_gate')) for f in info['formats'] if side(f) == side(*info['formats'])}

        def side(*formats):
            return max(min(f['width'], f['height']) for f in formats)

        def address(f):
            return f.get('url'), f.get('vd_verified_url'), f.get('http_headers')

        def coded(fid):             # 编号里写着的：是不是原画、HDR，几帧
            fast = re.match(r'\d+p(\d+)-', fid)
            return '原画' if fid == 'original' else None, 'HDR10' if fid.endswith('-hdr') else 'SDR', int(fast[1]) if fast else None

        def menu(info, **how):
            return {o.tag: o.streams[0][0] for o in core.build_options(info, how['_codec_pref'], hdr=how['_show_hdr']) if o.kind == 'video' and o.streams}
        one = Case(seed)
        one.want, now = '', settings()
        one.parse(self.ydl)
        if not (first := one.whole(self.ydl)):
            return bad
        blank = r.random() < .06            # 服务器没说有多大的
        for f in first['formats'] if blank else ():
            f['filesize'] = None
        if r.random() < .5:                 # 从短剧、合集里勾的，名字是照集数起的；重新解析给的是抖音的文案
            first.update(title='她回来了 第 3 集', fulltitle='她回来了 第 3 集', uploader='原来的作者')
        with mock.patch.multiple(b, **now):
            info, options = b._phone_options(copy.deepcopy(first))
        rows = [o for o in options if len(o.streams) == 1]
        if not rows:
            return bad
        key = b.results.remember((info, options))
        self.said = [f'第一次 {one!r}\n  菜单 {[o.tag for o in options]} {now}']
        old = {'电脑': first, '手机': info}
        for n in range(2):                  # 同一张卡片先后下两种，后一种用的是前一种重新解析以后的那份信息
            opt, stale = pick(rows), r.random() < .5
            fid, choice, now = opt.streams[0][0], b.results._choice(opt), settings()
            w, h, codec, size = mine = files(first)[fid]
            answers = {}
            for known in {not blank, False}:        # 知道原来选的是哪一份文件，还是只记着叫什么。两种都解析一遍
                two = Case(seed * 4 + n, like=one)
                two.want, two.more, two.given, two.turn, two.mine = fid, False, 0, n + 1, (min(w, h), codec, size) if known else None
                bad += [f'重新解析：{x}' for x in two.broken(self.ydl)]
                again, error = two.whole(self.ydl), two.error
                for f in again['formats'] if again and blank else ():
                    f['filesize'] = None
                self.said.append(f'选的 {fid} {mine}，重新解析 {two!r}\n  给了 {files(again) if again else error} {now}')
                answers[known] = {fid: (size, w, h, codec) if known else None}, again, error, two
            saved, token = pick(('暂停', '失败', '2.9.8', '2.9.0')), b.video_resume_token(key, choice)
            for who in ('电脑', '电脑重开', '手机', '手机重开'):
                task = self.task(old['电脑'], opt, saved if who == '电脑重开' else '')
                was, legacy = old['手机'] if who == '手机' else task.video.info, who == '电脑重开' and saved == '2.9.0'
                want, again, error, two = answers[not (blank or legacy or who == '手机重开')]
                bare = who == '电脑重开' and saved == '2.9.8'         # 以前的版本留下的，只有编号里还写着
                have = again and (mine in files(again).values() if not blank else files(again).get(fid) == mine)
                if legacy:
                    have = again and (fid in files(again) or fid in two.answered and fid != 'default')
                try:
                    with self.answer(want, again, error), mock.patch.multiple(b, **now):
                        # 电脑：排着队的任务，手里拿的是它开始时的那份，这中间同一张卡片别的任务先换过了。接在卡片现在的那份后面
                        got = self.manager._reparse(task, first if who == '电脑' and stale else was, core._Logger()) if '电脑' in who else b._refresh_info(key, opt, self.stop, True) if who == '手机' else self.reopened(token, choice)
                    text = '' if got else '没有接上'
                except AssertionError as e:
                    got, text = None, str(e)
                except Exception as e:  # noqa: BLE001
                    got, text = None, f'{type(e).__name__}: {e}'
                self.said.append(f'  {who}：{files(got) if got else text}')
                need(bool(got) == bool(have), f'{who}：原来那一份这次拿得到，却没接上' if have else f'{who}：这次没有原来那一份，却当成接上了')
                if not got:
                    need(have or text != '没有接上', f'{who}：没拿到原来那一份，没有说')
                    need(have or ('人机验证' in text) == ('人机验证' in error if error else two.blocked), f'{who}：没拿到原来那一份，原因说得不对')
                    continue
                new, a = files(got), files(was)
                need(fid in new if legacy else new.get(fid) == mine, f'{who}：接上的是别的文件')
                need(len(new) == len(got['formats']), f'{who}：编号重了')
                need(all(i in new or x in a.values() for i, x in files(again).items()), f'{who}：这次多出来的没有了')
                fresh, before = {which(f): f for f in again['formats']}, {f['format_id']: f for f in was.get('formats') or ()}
                need(all(address(f) == address(fresh.get(which(f)) or before.get(f['format_id'], {})) for f in got['formats']), f'{who}：接上以后用的不是这次的地址')
                need(who == '手机重开' or all(got.get(k) == was.get(k) for k in core._IDENTITY_KEYS), f'{who}：标题、作者变了，下了一半的文件名对不上')
                need(legacy or fid not in new or written(got)[fid][:2] == (coded(fid) if bare else written(first)[fid])[:2], f'{who}：是不是原画、HDR，和选的时候不一样了')        # 文件名、「详细信息」里要写
                known = [{**f, 'fps': coded(fid)[2]} for f in first['formats']] if bare or who == '手机重开' else () if legacy else old['电脑' if '电脑' in who else '手机']['formats']         # 只剩编号的，几帧也只有写在编号里的还知道
                rate = {which(f): f['fps'] for f in (*(f for f in known if '重开' not in who or f['format_id'] == fid), *again['formats']) if f.get('fps')}       # 是几帧：先后两次，哪一次知道都算
                need(all((f.get('fps') or 30) == rate.get(which(f), 30) for f in got['formats']), f'{who}：几帧写得不对')
                if '重开' in who:           # 只剩正在下的这一种，没有卡片
                    continue
                need(all(new.get(i) == a[i] for i in a), f'{who}：同一张卡片的别的任务，悄悄换成了别的文件，或者没有了')
                need({i: x[:2] for i, x in written(got).items() if i in a} == {i: x[:2] for i, x in written(was).items()}, f'{who}：原来那几行写的变了：是不是原画、HDR')
                need(all(side(f) == side(*got['formats']) or not f.get('vd_unconfirmed') for f in got['formats']), f'{who}：列着更清楚的，还写着「原画未确认」')
                # 以前查全了的不能变成没查全，这次没给到那么清楚的也不算数；以前没查全的，照这次说的。一样清楚的几行，说法都一样
                then, this = (min(says(x), key=str) for x in (was, again))
                # 这次最清楚的和原来的一档重名，没有列出来的：再查一次就看得到，要这么说
                top, gave, full = side(*got['formats']), side(*again['formats']), two.written and two.source or was.get('vd_source_side') or 0         # full：知道的话，作者传的有多清楚
                unsure = then[0] and not then[1] or not then[0] and not was.get('vd_source_side')           # 原来没查全；或者不知道作者传的有多清楚，谈不上全不全
                need(says(got) == {('timeout', None, None) if gave > top else this if top > side(*was['formats']) or unsure and this[0] and full > top else then}, f'{who}：「原画未确认」「抖音只给到这档」写得不对，或者两行说法打架')
                need(('没查到' in core.preview_note(got) or '没有给' in core.preview_note(got)) == any(isinstance(x[0], str) for x in says(got)), f'{who}：卡片上那句话，和清晰度后面写的对不上')
                need(not any(isinstance(x[0], str) for x in says(got)) or (got['vd_source_side'] or 0) > top, f'{who}：说作者传的更清楚，写的却不比列着的大（或者是 0P）')
                for how in (dict(_show_hdr=x, _codec_pref=now['_codec_pref']) for x in (True, False)):
                    before, after = menu(was, **how), menu(got, **how)
                    rows_of = {i: next(iter(menu({**got, 'formats': [f for f in got['formats'] if f['format_id'] == i]}, **how)), '') for i in before.values()}        # 原来的每一行，现在叫什么
                    need(all(after.get(tag) == i if tag.startswith('原画') else tag in after for i, tag in rows_of.items()), f'{who}：重新列一遍，原来的那几行没有了，或者原画指的是别的文件')
                    need(before == after or a != new or written(was) != written(got), f'{who}：什么也没有变，重新列出来却不一样')
                    need(how['_show_hdr'] or not any(f['dynamic_range'] == 'HDR10' for f in got['formats'] if f['format_id'] in after.values()), f'{who}：关掉了 HDR，菜单里还有')
                    tall = [(tier(min(new[i][:2])), tag.startswith('原画')) for tag, i in after.items()]           # 从上到下，每一行是几 P、是不是原画
                    need(tall[:1] == [max(tall)] if tall else not before, f'{who}：重新列一遍，排第一的不是最清楚的；或者一样清楚，原画却不在最前面')
                s = core_settings()
                need(who != '电脑' or task.video.options == core.build_options(got, s.codec_preference, hdr=s.show_hdr), f'{who}：手里的变了，卡片上列着的没跟着变')
                old[who] = got
        b.release_result(key)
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

    def test_resume(self):
        """下到一半重新解析的，也是几千种，每一种都守规矩"""
        with tempfile.TemporaryDirectory(dir=_TMP) as folder:
            resume, bad = Resume(self.ydl, folder), {}
            for seed in range(1500):
                for rule in resume.broken(seed):
                    bad.setdefault(rule, seed)
            resume.history.conn.close()
        self.assertEqual(bad, {})

    def test_hidden_better_one(self):
        """这次给的原画更清楚，可是名字被原来那一份占着，没有列出来：说得出作者传的有多清楚，网站没写也一样。原来写成「作者传的是 0P」"""
        def one(fid, side):
            return dict(format_id=fid, url=f'https://a.invalid/{side}', width=side * 16 // 9, height=side, quality=side, filesize=side * 10, vcodec='h265',
                        format_note='原画' if fid == 'original' else None, dynamic_range='SDR')
        for told in (0, 2160):
            info = {'formats': [one('1080p', 1080), one('original', 1440)], 'vd_source_side': 0}
            for best, given in ((2160, {'1080p'}), (1440, {'1080p', 'original'})):          # 再过期一次，这次又只给了原来的
                new = {'formats': [one('1080p', 1080), one('original', best)], 'vd_source_side': told}
                with self.subTest(told=told, best=best):
                    self.assertEqual(core.renewed_formats(info, new), given)
                    self.assertEqual([f['height'] for f in new['formats']], [1080, 1440])
                    self.assertEqual(core.preview_note(new), '作者传的是 4K，抖音这次没有给，可以再查一次')
                info = new

    def test_learned_while_given_less(self):
        """早先不知道作者传的有多清楚，手里有 1080p。下 720p 时重新解析，这次最高只给了 720p，却查明了原片是 4K、网页要人机验证：1080p 照旧，卡片上说得出还有更清楚的、去哪里验证。
        原来一个字也没有。以前查全了的不受影响"""
        def one(fid, side, **said):
            return dict(format_id=fid, url=f'https://a.invalid/{side}', width=side * 16 // 9, height=side, quality=side, filesize=side * 10, vcodec='h264', dynamic_range='SDR', **said)
        page = 'https://www.douyin.com/video/1'
        for was, side, want in (({}, 0, 'verify'), ({'vd_unconfirmed': 'timeout'}, 2160, 'verify'), ({'vd_unconfirmed': True, 'vd_all_there_is': True}, 1440, '')):
            old, new = {'formats': [one('720p', 720), one('1080p', 1080, **was)], 'vd_source_side': side}, {'formats': [one('720p', 720, vd_unconfirmed='verify', vd_gate=page)], 'vd_source_side': 2160}
            with self.subTest(was):
                self.assertEqual(core.renewed_formats(old, new), {'720p'})
                self.assertEqual(([f['height'] for f in new['formats']], core.unseen(new), core.gate(new)), ([720, 1080], want, page if want else ''))
                self.assertEqual(core.preview_note(new).startswith('作者传的是 4K，抖音的网页要人机验证'), bool(want))

    def test_found_before(self):
        """复查时一种一种找出来过的，以前都悄悄少了一档、换成了另一份，或者不说是为什么。没写的：原片 4K，入口好好答、最高 1080p，整批解析，早先没记着；早先记着的地址都打不开了（原来选的那一档除外），新的都打得开"""
        low, fast, full = [Gear(576), Gear(720)], Gear(720, 1, 60), [g for g in ALL if not g.hdr]
        hd, uhd, smooth, hdr, mine = Gear(1080, 1), Gear(2160, 1), Gear(1080, 1, 60), Gear(1080, 1, 30, 1), Gear(1080, 0, 30, 0, -1)
        usual = dict(source=2160, entry='....', default='1080p', smooth=False, verified=False, more=True, browser=True, off=False, want='', mine=None, given=0, given_bad='', row=None, age=3000, resting='', sign_gate=False,
                     tall=False, part=True, tail=False, twice='', kinds='', quiet=set(), mute=set(), near=False, files_of=BOTH)
        for name, change, ids, opened in (
                ('高清的列表先到，它自己的详情一档也没写', dict(visits=[[('列表', full), ('空的', [])]]), {'2160p60-h265', '1440p-h265'}, 1),
                ('高清的列表先到，它自己的详情回了空白：不用再开一次', dict(visits=[[('列表', full), ('空白', [])]]), {'2160p60-h265', '1440p-h265'}, 1),
                ('它自己的详情说最高就 720p，后到的列表也一样：还是「抖音只给到这档」', dict(visits=[[('自己', low), ('列表', low)]]), {'540p', '720p', 'default'}, 1),
                ('它自己的详情先到，普通的列表后到', dict(source=1080, entry='gggg', verified=True, given=720, visits=[[('自己', [*low, fast]), ('列表', low)]]), {'720p', '720p60-h265'}, 1),
                ('原画给的就是 720p60：菜单里要写着 60', dict(source=1080, entry='..5.', default=fast, visits=[[('自己', [*low, fast])]]), {'540p', '720p', 'default'}, 1),
                ('早先记着的 720p60 打不开了，换新的', dict(source=1080, entry='..33', row=('自己', [*low, fast]), visits=[[('自己', [*low, fast])]]), {'720p60-h265'}, 1),
                ('入口都是 403，手里只有自带的 720p；它自己的网页写着 720p60，没连上：没查成，不能当成就这么清楚', dict(entry='3333', given=720, age=100, row=('自己', [*low, fast]), visits=[[], []]), None, 0),
                ('头一档出错、后面几档要验证，网页也没给：说的是要验证', dict(entry='5ggg', verified=True, visits=[[], []]), None, 2),
                ('接着下的，只有原画要验证、用户没做过：前面几档已经拿到了，说不定就是那一份', dict(source=1080, entry='...g', more=False, want='original', visits=[]), {'1080p'}, 0),
                ('接着下的，一档也没拿到就要验证', dict(source=1080, entry='gggg', more=False, want='1080p', visits=[]), None, 0),
                ('原来选的早先记着、还打得开，更清楚的那一档换了新的', dict(more=False, want='1080p-h265', row=('列表', [hd, uhd]), visits=[[('自己', [Gear(2160, 1, 60)])]]), {'1080p-h265', '2160p60-h265'}, 1),
                ('接着下普通的 1080p，它的地址还打得开、入口给的和原片一样清楚：另一份 HDR 的过期了，不为它再开网页', dict(source=1080, more=False, want='1080p-h265', mine=hd.file, row=('自己', [hd, hdr]), dead=[hdr], visits=[[('验证', [])]]), {'1080p-h265'}, 0),
                ('接着下的那份播放入口已经给了，列表里同名的是另一份：不为它开网页', dict(source=1080, more=False, default=hd, want='1080p-h265', mine=hd.file, row=('列表', [Gear(1080, 1, low=1)]), visits=[[('验证', [])]]), {'1080p'}, 0),
                ('接着下的是码率低的那份，这次两份都列着：要原来的那份', dict(source=1080, more=False, want='1080p-h265', mine=Gear(1080, 1, low=1).file, visits=[[('自己', [hd, Gear(1080, 1, low=1)])]]), {'1080p-h265'}, 1),
                ('接着下的是码率低的那份，手里先核实好了大的，换新的网页才列着它：要原来的那份', dict(more=False, entry='..33', want='1080p-h265', mine=Gear(1080, 1, low=1).file, row=('自己', [hd, uhd]), dead=[uhd], visits=[[('自己', [Gear(1080, 1, low=1), uhd])]]), {'1080p-h265', '2160p-h265'}, 1),
                ('同一档先后给了两份文件，原来下的是大的那份', dict(more=False, want='1080p-h265', visits=[[('列表', [hd, uhd]), ('自己', [Gear(1080, 1, low=1), uhd])]]), {'1080p-h265', '2160p-h265'}, 1),
                ('早先记着的是小的那份，换新的时候给了大的', dict(more=False, want='1080p-h265', row=('列表', [Gear(1080, 1, low=1), uhd]), visits=[[('自己', [hd, uhd])]]), {'1080p-h265', '2160p-h265'}, 1),
                ('早先的列表长短对不上，不挡着后面对得上的', dict(row=('别的', low), visits=[[('空的', []), ('列表', full)]]), {'2160p60-h265', '1440p-h265'}, 1),
                ('入口拦着，手里是列表自带的 720p，网页又给了 720p60：算解析好了', dict(source=1080, entry='3333', given=720, visits=[[('列表', [*low, fast])]] * 2), {'720p', '720p60-h265'}, 2),
                ('入口都答了，原画就是 1080p60，列表里写着', dict(source=1080, default=smooth, row=('列表', [smooth]), visits=[]), {'1080p', 'original'}, 0),
                ('作者传的是 1080p60 的原片，网页的单子里没有它：排第一的还是原画', dict(source=1080, default='原片', smooth=True, row=('列表', [Gear(1080, 0, 60)]), visits=[]), {'1080p', 'original'}, 0),
                ('作者传的是 1080p60 的原片，网页列着它、没写几帧：排第一的还是原画', dict(source=1080, default='原片', smooth=True, row=('列表', [mine, Gear(1080, 0, 60)]), quiet={(mine, 0, False)}, visits=[]), {'1080p', 'original'}, 0),
                ('压过的那份 60 帧的矮一点点，菜单里也是 1080p：排第一的还是原画', dict(source=1080, default='原片', smooth=True, near=True, row=('列表', [Gear(1072, 0, 60)]), visits=[]), {'1080p', 'original'}, 0),
                ('同一档写了两份，入口给的是小的那份：也知道是 60 帧', dict(source=1080, default='原片', smooth=True, row=('列表', [mine._replace(fps=60), Gear(1080, 0, 60)]), visits=[]), {'1080p', 'original'}, 0),
                ('入口已经给了 720p60，网页里它的地址过期了：不算没查到，不用再打开网页', dict(source=1080, entry='..5.', default=fast, row=('自己', [*low, fast]), visits=[[('验证', [])]]), {'720p', 'default'}, 0),
                ('入口已经给了 1080p60，网页里过期的是另一种编码的 1080p60：一样清楚，也不用再打开网页', dict(entry='..3.', default=smooth, row=('自己', [*low, Gear(1080, 0, 60), smooth]), visits=[[('验证', [])]]), {'720p', 'default'}, 0),
                ('原画是 720p60，早先写着；地址过期了，去换新的又要验证', dict(entry='..5.', default=fast, row=('自己', [*low, fast, uhd]), visits=[[('验证', [])]]), {'720p', 'default'}, 1),
                ('第二次打开的网页才写明是 HDR：还是那一份，不列成两行', dict(entry='..33', row=('列表', [hdr, uhd]), dead=[uhd], mute={(hdr, 0, False)}, visits=[[('自己', [hdr, uhd])]]), {'1080p-h265-hdr', '2160p-h265'}, 1),
                ('长短对不上的那份列表先写明是 HDR，自己的详情没写：照知道的叫，菜单里才选得到', dict(entry='..33', visits=[[('自己', [hdr, uhd]), ('别的', [hdr])]], mute={(hdr, 1, True)}), {'1080p-h265-hdr', '2160p-h265'}, 1),
                ('接着下 1080p，这次才写明它是 60 帧，入口又一样清楚：还是要拿来', dict(source=1080, more=False, want='1080p-h265', visits=[[('自己', [smooth])]]), {'1080p60-h265'}, 1),
                ('带签名的入口要验证，直接的地址给的是别的文件：说的是要验证', dict(sign_gate=True, other=[uhd], visits=[[('自己', [uhd])]]), {'default'}, 1),
                ('60 帧的过期了，HDR 的还打得开', dict(source=1080, entry='..33', row=('自己', [smooth, hdr]), dead=[smooth], visits=[[('自己', [smooth, hdr])]]), {'1080p60-h265', '1080p-h265-hdr'}, 1),
                ('接着下 1080p，这次原画正好是同一份：还叫 1080p，2.9.0 留下的只认得名字', dict(source=1080, more=False, want='1080p', visits=[]), {'1080p'}, 0),
                ('作者传的就 720p，那次只有 1080p 的入口答上来；这次几档都给了这一份，照样叫 1080p', dict(source=720, more=False, want='1080p', visits=[]), {'1080p'}, 0)):
            case, stale, odd = Case(0), change.pop('dead', [g for g in BOTH if g.id != change.get('want')]), change.pop('other', [])
            change.setdefault('written', change.get('source', 2160))
            vars(case).update({**usual, **change}, ways=collections.defaultdict(lambda: 'ok', {**{(0, g, s): 'dead' for g in stale for s in (False, True)}, **{(1, g, False): 'other' for g in odd}}))
            with self.subTest(name):
                self.assertEqual((case.broken(self.ydl), sum(map(len, case.rounds))), ([], opened))
                self.assertLessEqual(ids or set(), {f['format_id'] for f in case.out or ()})
                self.assertEqual(case.out is None, ids is None)
