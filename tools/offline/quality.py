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
# 播放入口的四档各怎么答：. 好好答，f 头一次没连上，5 3 4 一直是 502、403、429，x 给的不是视频，g 要人机验证（后面几档也不用再问），s 早就拦着
ENTRY = '....', '....', '....', '..f.', '..5.', '..3.', '..33', '..xx', '5555', '3333', 'gggg', '..gg', '...g', 'ssss'
# 打开一次作品的网页，先后来了什么。自己：作品自己的详情；空的：详情里一档也没写；空白：回了空的；不给看：空的，还说了为什么；别的：列表里写的长短对不上
PAGE = ('自己', '自己', '列表 自己', '自己 列表', '列表', '列表 空白', '列表 不给看', '列表 空的', '空的 列表', '别的 自己', '自己 别的', '空白', '不给看', '空的', '验证', '列表 验证', '自己 验证', '')
OWN = '自己', '空的', '不给看'                      # 它自己的网页说的，写没写各档都算


class Gear(typing.NamedTuple):
    """网页里列着的一档"""
    side: int
    h265: int = 0
    fps: int = 30
    hdr: int = 0

    @property
    def id(self):
        return f'{self.side}p{self.fps if self.fps > 32 else ""}-h26{4 + self.h265}{"-hdr" * self.hdr}'

    @property
    def file(self):
        """是哪一份文件：(短边, 编码, 大小)"""
        return self.side, f'h26{4 + self.h265}', (self.side + self.h265 + 2 * (self.fps > 32) + 4 * self.hdr) * 10

    @property
    def grade(self):
        """多清楚；一样清楚的，60 帧、HDR 是另外一种"""
        return self.side, self.fps > 32 or self.hdr > 0

    @property
    def tag(self):
        return f'{self.side}p{self.fps if self.fps > 32 else ""}{"HDR" * self.hdr}'

    def row(self, version):
        got = _gear(self.side * 16 // 9, self.side, self.fps, self.h265, self.file[2] // 10, **({'HDR_type': '1', 'HDR_bit': '10'} if self.hdr else {}))
        got['play_addr']['url_list'] = [f'{u}&ver={version}' for u in got['play_addr']['url_list']]
        return got


ALL = [Gear(*x) for x in ((576,), (720,), (720, 1, 60), (1080,), (1080, 1), (1080, 1, 60), (1080, 1, 30, 1), (1440, 1), (2160, 1), (2160, 1, 60))]
NAMES = {g.row(0)['gear_name']: g for g in ALL}
IDS = {g.id: g for g in ALL}


class Case:
    """第 seed 种情况"""

    def __init__(self, seed):
        r = random.Random(seed)
        pick, self.seed = r.choice, seed
        self.source = pick((720, 1080, 2160))                       # 作者传的原片
        self.entry = pick((*ENTRY, ''.join(pick('.....f534xg') for _ in RATIOS)))
        self.default = pick(('原片', '原片', '1080p', *(g for g in ALL if g.side <= self.source and g.fps > 32), *(g for g in ALL if g.side <= self.source and not g.hdr)))        # 入口的 default 给的是哪一份
        self.verified, self.more = r.random() < .5, r.random() < .5
        self.browser, self.off = r.random() < .92, r.random() < .04         # 有没有浏览器；设置里关掉了「抖音高清和实况图」
        # 下载时重新解析的，原来选的是哪一档：都是一个一个来
        self.want = '' if self.more else pick(('', '', '540p', '720p', '1080p', 'original', *(g.id for g in ALL if g.side <= self.source)))
        self.given = pick([0, *(h for h in (576, 720) if h <= self.source)]) if self.more else 0       # 合集的列表里自带的那份多清楚
        self.given_ok = r.random() < .8

        def some():                                                 # 这一次写了哪几档
            most, few = pick((720, 1080, 2160, 2160)), pick((1, 1, .6))
            return [g for g in ALL if g.side <= min(most, self.source) and r.random() < few]

        def visit():
            return [(what, some() if what in ('自己', '列表', '别的') else []) for what in pick(PAGE).split()]
        self.row, self.age = pick([None, None, ('列表', some()), ('列表', some()), ('自己', some())]), pick((100, 3000, 9500))        # 早先记着的，有多久了
        self.visits, self.resting = [visit() for _ in range(5)], pick(('', '', '', '', '', '', 'verify', 'timeout'))
        if not self.browser:                                        # 没有浏览器的，哪来早先记着的
            self.row, self.resting = None, ''
        # 网页给的地址，第几次给的、直接的还是带签名的，各自打得开、打不开、给的是别的文件
        good, other = pick(((1, 0), (1, 0), (1, 0), (.7, .1), (.5, 0), (0, 0)))
        stale, self.sign_gate = pick((0, 0, .5, 1)), r.random() < .15           # stale：早先记着的有多少已经打不开了
        self.ways = {(v, g, sign): 'dead' if v == 0 and r.random() < stale else 'ok' if x < good else 'other' if x < good + other else 'dead'
                     for v in range(6) for g in ALL for sign in (False, True) for x in [r.random()]}
        self.now, self.plays, self.gates, self.good, self.asked = 1e5, collections.Counter(), set(), collections.Counter(), collections.Counter()
        self.told = []              # 告诉过软件、它没有忘掉的：[(谁说的, 哪几档, 第几次的地址)]
        self.rounds = [[]]          # 忘掉一次算一轮，每一轮打开了几次网页：[(打开以前知道什么, 这次说了什么)]
        self.dropped = []           # 每次忘掉的时候：[(知道什么, 已经核实好了哪几档, 抖音的网页要没要验证)]
        self.ex = core.yt().extractors

    def __repr__(self):
        show = lambda rows: ' → '.join(f'{what}{[g.id for g in gears]}' if gears else what for what, gears in rows)         # noqa: E731
        many = sum(map(len, self.rounds))
        return (f'{self.seed}: 原片 {self.source} 入口 {self.entry} default {self.default if isinstance(self.default, str) else self.default.id} 自带 {self.given}{"" if self.given_ok else "（打不开）"} '
                f'原来选的 {self.want or "没有"} {"整批" if self.more else "单个"} {"验证过" if self.verified else "没验证过"} {"" if self.browser else "没有浏览器"} {"关掉了" if self.off else ""} '
                f'{"网页歇着：" + self.resting if self.resting else ""}\n  早先记着 {show([self.row]) + f" {self.age} 秒前" if self.row else "没有"}\n  打开网页 {[show(v) or "一直没来" for v in self.visits[:max(1, many)]]}'
                f'\n  打不开的 {sorted({(v, g.id, "签名" if s else "直接", way) for (v, g, s), way in self.ways.items() if way != "ok" and v <= many}) or "没有"} 签名入口{"要验证" if self.sign_gate else "不拦"}')

    # ---------------------------------------------------------------- 假的网络
    def file(self, ratio):
        """播放入口的这一档，真的是哪一份"""
        if ratio == 'default' and self.default == '原片':
            return self.source, 'h265' if self.source > 1080 else 'h264', 10**8
        if ratio == 'default' and self.default != '1080p':
            return self.default.file
        return max(g.file for g in ALL if g.side <= min(self.source, RATIOS[ratio] or 1080) and not g.h265)

    def request(self, req, *_a, **_k):
        def reply(h, codec, size, body=b'....ftyp'):
            got = io.BytesIO(body + json.dumps([h * 16 // 9, h, codec]).encode())
            got.url, got.status, got.headers = req.url, 200, {'Content-Length': str(size)}
            return got

        def lost(status):
            raise self.ex.ExtractorError('HTTP Error', cause=mock.Mock(status=status), expected=True)
        if 'given' in req.url:
            return reply(*next(g for g in ALL if g.side == self.given).file) if self.given_ok else lost(0)
        if 'snssdk' not in req.url:
            name, version = re.search(r'(\d+-\d+-\d-\d+-mp4).*ver=(\d)', req.url).groups()
            g, sign = NAMES[name], '/aweme/v1/play/' in req.url
            self.asked[int(version), g, sign] += 1
            if sign and self.sign_gate:
                self.gates.add('sign')
                return reply(0, '', 99, GATE)
            way = self.ways[int(version), g, sign]
            if way == 'dead':
                lost(0)
            if way == 'ok':
                self.good[g] += 1
            return reply(g.side, g.file[1], g.file[2] + (way == 'other'))
        ratio = re.search(r'ratio=(\w+)', req.url)[1]
        how = self.entry[[*RATIOS].index(ratio)]
        self.plays[ratio] += 1
        if how in '534' or how == 'f' and self.plays[ratio] == 1:
            lost({'3': 403, '4': 429}.get(how, 502))
        if how in 'gs':
            self.gates.add('entry')
            return reply(0, '', 99, GATE)
        return reply(*self.file(ratio), b'....nope' if how == 'x' else b'....ftyp')

    def item(self, gears, version, seconds=82, **play):
        return {'aweme_id': AID, 'mix_info': {'mix_id': '7'}, 'video': {'width': self.source * 16 // 9, 'height': self.source, 'duration': seconds * 1000 + 34,
                                                                       'play_addr': {'uri': 'v', **play}, 'bit_rate': [g.row(version) for g in gears]}}

    def tab(self, _url, _cookies, _watch):
        from app import douyin_comments
        if not self.browser:
            raise douyin_comments.NoPage('没有')
        version, come, said = sum(map(len, self.rounds)) + 1, [], []
        self.rounds[-1].append((list(self.told), said))
        for what, gears in self.visits[version - 1]:
            at, body = 'aweme/detail/?aweme_id=' + AID, {'aweme_detail': self.item(gears, version) if what in ('自己', '空的') else None}
            if what in ('列表', '别的'):
                at, body = 'mix/aweme/?mix_id=7', {'aweme_list': [self.item(gears, version, 82 if what == '列表' else 30)]}
            elif what == '不给看':
                body['filter_detail'] = {'aweme_id': AID, 'filter_reason': 'x'}
            come += [what] if what == '验证' else [((what, gears, version), 'https://www-hj.douyin.com/aweme/v1/web/' + at, body), None]

        def turn(_self, timeout):
            self.now += timeout
            got = come.pop(0) if come and come[0] != '验证' else None
            if got:
                self.told.append(got[0])
                said.append(got[0])
                return got[1], 200, json.dumps({'status_code': 0, **got[2]})

        def shown(*_a):
            if come[:1] == ['验证']:
                self.gates.add('page')
                said.append(('验证', [], version))
                return 'yes'
            return ''
        return type('Tab', (), {'next': turn, 'readPosts': shown, 'closePosts': lambda *_a: None})()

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
                                    mp4_info_range=lambda *_a: None, probe_mp4_header=lambda head: json.loads(head[8:]) if head[4:8] == b'ftyp' else (0, 0, None)), \
                mock.patch.multiple(ie, create=True, _request_webpage=self.request, to_screen=lambda *_a: None):
            if self.row:
                dd.keep(self.item(self.row[1], 0), own=self.row[0] == '自己')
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
            mine = next((g.row(0)['play_addr'] for g in ALL if g.side == self.given), None)
            try:
                return ie._extract_formats(AID, self.item([], 0, **{**mine, 'uri': 'v', 'url_list': [mine['url_list'][0] + 'given']} if mine else {})['video']), None
            except ex.ExtractorError as e:
                return None, str(e)
            finally:
                self.tired = dd._fails

    # ---------------------------------------------------------------- 规矩
    def broken(self, ydl):
        """哪几条规矩没守住"""
        early = [(*self.row, 0)] if self.row and self.age <= 9000 and (self.row[1] or self.row[0] == '自己') else []
        self.out, _ = out, error = self.parse(ydl)
        bad = []

        def need(ok, why):
            if not ok:
                bad.append(why)
        # 一、播放入口：问了哪几档，各该问几次，答上来的是哪几份
        low = {576: '540p', 720: '720p'}[self.given] if self.given and self.given_ok else ''        # 列表里自带的打得开，这一档就不问入口了
        answered, times, gated = {}, {}, False
        for ratio, how in zip(RATIOS, self.entry):
            if ratio == low or gated:
                continue
            gated = how in 'gs'
            tries, again = 3 if ratio == 'default' else 2, ratio == 'default' and self.file(ratio)[0] < self.source         # 原画给的比原片小，补问一次
            times[ratio] = {'.': 1 + again, 'f': 2 + again, 'g': 1, 's': 0}.get(how, tries)
            if how in '.f':
                answered[ratio] = self.file(ratio)
        need(dict(self.plays) == {k: n for k, n in times.items() if n}, '播放入口问的次数不对')
        if gated and (self.off or not self.verified):
            need(error and '人机验证' in error and self.rounds == [[]] and not self.asked, '播放入口要验证，用户还没做过：该停在这里，别的网页也不去开')
            return bad
        given = {g.file for g in ALL if low and g.side == self.given and not g.h265}
        hand = {*answered.values(), *given}
        have = max((h for h, *_ in hand), default=0)
        done, sure = have >= self.source, {'1080p', 'default'} <= {*answered}       # 和原片一样清楚了；播放入口最清楚的是哪一份，问到了没有
        gear, sign = IDS.get(self.want), not (self.sign_gate or gated)              # 原来选的是网页才给的哪一档；带签名的入口能不能用
        look = not self.off and (gear or not done)                                  # 用不用得着网页给的

        # 二、网页给过什么：哪几档有用，打不打得开
        def matters(g):
            return g == gear or not done and g.grade > (have, sure)                 # 入口没答全：一样清楚的 60 帧、HDR 也要

        def union(rows):
            """{哪一档: 最后一次是第几次的地址}。长短对不上的不算"""
            return {g: version for what, gears, version in rows if what in ('自己', '列表') for g in gears}

        def way(g, version):
            """这一档的地址：打得开、打得开可是内容不一样、都打不开"""
            got = self.ways[version, g, False], sign and self.ways[version, g, True]
            return 'ok' if 'ok' in got else 'other' if 'other' in got else 'dead'

        def lost(rows, good):
            """写着、一个地址也没连上的：原来选的那一档，或者比核实好的（good）都清楚的"""
            seen = {g: version for g, version in union(rows).items() if matters(g) and g not in good} if look else {}
            best = max([(have, sure), *(g.grade for g in good if matters(g))])
            return [g for g in seen if way(g, seen[g]) == 'dead' and (g == gear or g.grade > best)]

        def enough(rows):
            """这些够不够用，不用再打开网页：它自己的网页说过了；或者列表里写着更清楚的，和手里一样清楚、入口又都答了"""
            seen = union(rows)
            top = max((g.side for g in seen), default=0)
            return any(what in OWN for what, *_ in rows) or (not gear or gear in seen) and (done or top > have or top == have > 0 and sure)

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
        opened = [visit for visits in self.rounds for visit in visits]
        for script, (_, said) in zip(self.visits, opened):
            kinds = [what for what, _ in script]        # 等到它自己的详情为止（列表里写得再全也等一下）；后面还有别的要解析的，再等等列表
            until = next((n for n, what in enumerate(kinds) if what in (*OWN, '空白') and not self.more), len(kinds))
            need([what for what, *_ in said] == kinds[:until + 1], '网页正要给的，没有等')
        last = opened[-1] if opened else None
        failed = look and self.browser and not (came(self.rounds[-1][-1]) if self.rounds[-1] else enough([] if self.dropped else early))      # 没看成
        need(bool(self.tired) == bool(last and not came(last) and '验证' not in [what for what, *_ in last[1]]), '网页没拿到，要记着歇一会儿；拿到了、要验证的不算')
        known, good, _ = self.dropped[0] if self.dropped else (self.told, set(self.good), False)
        old = self.age > 600 and any(union(known)[g] == 0 for g in lost(known, good))               # 打不开的里面有早先记着的，换新的也许就好了
        need(len(self.dropped) == bool(old and (self.dropped or not failed)), '早先记着的打不开，要忘掉、换新的；刚拿到的不用')
        # 四、网页给的地址：用得着的才去核实，一个地址最多问两次，核实好了不再问
        need(all(matters(g) for _, g, _ in self.asked) and (look or not self.asked), '用不着的那几档也去核实了')
        need(max(self.asked.values(), default=0) <= 2 and max(self.good.values(), default=0) <= 1, '同一个地址问多了')
        need(not self.more or not any(s and self.ways[version, g, False] == 'ok' for version, g, s in self.asked), '一口气解析很多个，直接的地址打得开，还去问了入口')

        # 五、最后列出来的
        seen, left = union(self.told), lost(self.told, set(self.good))
        usable = {g for g, version in seen.items() if look and matters(g) and way(g, version) == 'ok'}
        top, own = max((g.side for g in seen), default=0), any(what == '自己' and gears for what, gears, _ in self.told)
        why = ''                                    # 网页这边没查成的原因
        if failed or left:
            page = '验证' in [what for what, *_ in self.rounds[-1][-1][1]] if self.rounds[-1] else self.resting == 'verify' or self.dropped and self.dropped[-1][2]
            why = 'verify' if (page if failed else gated or 'sign' in self.gates) else 'timeout'
        need(error is None or '人机验证' not in error or gated or why == 'verify', '没有哪里要验证，却说要')
        listed = {f['format_id'] for f in out or ()}
        if out is None or self.want and self.want not in listed:
            ratio = answered.get(self.want)
            need(not (gear in usable or gear in self.good or ratio and [*answered.values()].count(ratio) == 1), '原来选的那一档拿得到，却没有')
            errors = [how for ratio, how in zip(RATIOS, self.entry) if ratio in times and how in '54']
            blocked = gated or why == 'verify' and (gear or out is None and errors[-1:] != ['5'])          # 服务器出错的，软件自己会再试
            need(not (self.want and blocked) or error and '人机验证' in error, '原来选的那一档没拿到，是因为要验证，却没有说')
        # 手里最清楚的就是列表自带的那份低清，入口一次都没答，也不知道有没有更清楚的：不能当成解析好了，不然几十集悄悄都下成低清
        only = given and not answered and not done and not any(g.side > have for g in self.good) and (why or not (own and top <= have))
        if out is None:
            need(self.want and '人机验证' in error or only or not (hand or usable or self.good), '手里有，却没解析成')
            return bad
        need(not only, '只有列表自带的低清，当成解析好了')
        got, ids = collections.Counter((f['height'], f['vcodec'], f['filesize']) for f in out), [f['format_id'] for f in out]
        best = max(h for h, *_ in got)
        menu = [o.tag for o in core.build_options({'formats': out, 'extractor_key': 'DouyinShare', 'duration': 82}) if o.kind == 'video']
        need(hand | {g.file for g in self.good} == {*got}, '核实好的丢了，或者列了没有核实过的')
        need(usable <= {*self.good}, '网页给的打得开，却没列上')
        need(max(got.values()) == 1 or gear and got[gear.file] == 2, '同一份列了两遍')
        need(len({*ids}) == len(ids), '编号重了')
        need(all(any(tag.endswith(g.tag) for tag in menu) for g in self.good), '列上了，菜单里却选不到')
        # 六、「原画未确认」「抖音只给到这档」
        why = why or ('verify' if gated else '' if 'default' in answered else 'timeout')
        says = {(f.get('vd_unconfirmed'), bool(f.get('vd_all_there_is'))) for f in out if f['height'] == best}
        all_there_is = not why and 0 < top <= best and (own or sure and top == best)
        need(says == {(None, False) if best >= self.source else (why or True, all_there_is)}, '「原画未确认」「抖音只给到这档」写得不对')
        need(not any(f.get('vd_unconfirmed') for f in out if f['height'] < best), '「原画未确认」标到低的那几档上了')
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
        """复查时一种一种找出来过的，以前都悄悄少了一档，或者不说是为什么。没写的：原片 4K，入口好好答、最高 1080p，整批解析，早先没记着，地址都打得开"""
        low, fast, full = [Gear(576), Gear(720)], Gear(720, 1, 60), [g for g in ALL if not g.hdr]
        usual = dict(source=2160, entry='....', default='1080p', verified=False, more=True, browser=True, off=False, want='', given=0, given_ok=True, row=None, age=3000, resting='', sign_gate=False)
        for name, change, ids, opened in (
                ('高清的列表先到，它自己的详情一档也没写', dict(visits=[[('列表', full), ('空的', [])]]), {'2160p60-h265', '1440p-h265'}, 1),
                ('高清的列表先到，它自己的详情回了空白：不用再开一次', dict(visits=[[('列表', full), ('空白', [])]]), {'2160p60-h265', '1440p-h265'}, 1),
                ('它自己的详情先到，普通的列表后到', dict(source=1080, entry='gggg', verified=True, given=720, visits=[[('自己', [*low, fast]), ('列表', low)]]), {'720p', '720p60-h265'}, 1),
                ('原画给的就是 720p60：菜单里要写着 60', dict(source=1080, entry='..5.', default=fast, visits=[[('自己', [*low, fast])]]), {'540p', '720p', 'default'}, 1),
                ('早先记着的 720p60 打不开了，换新的', dict(source=1080, entry='..33', row=('自己', [*low, fast]), visits=[[('自己', [*low, fast])]]), {'720p60-h265'}, 1),
                ('接着下原画，只有原画要验证', dict(source=1080, entry='...g', verified=True, more=False, want='original', visits=[]), None, 0),
                ('原来选的早先记着、还打得开，更清楚的那一档换了新的', dict(more=False, want='1080p-h265', row=('列表', [Gear(1080, 1), Gear(2160, 1)]), visits=[[('自己', [Gear(2160, 1, 60)])]]), {'1080p-h265', '2160p60-h265'}, 1)):
            case = Case(0)
            vars(case).update({**usual, **change}, ways=collections.defaultdict(lambda: 'ok', {(0, g, s): 'dead' for g in ALL if g.id != change.get('want') for s in (False, True)}))
            with self.subTest(name):
                self.assertEqual((case.broken(self.ydl), sum(map(len, case.rounds))), ([], opened))
                self.assertLessEqual(ids or set(), {f['format_id'] for f in case.out or ()})
                self.assertEqual(case.out is None, ids is None)
