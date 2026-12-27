"""抖音一个作品的画质：播放入口怎么答、合集列表里写了什么、作品的网页怎么给、原来选的是哪一档，随便组合，每一种都查同一套规矩（X-200）。
真的走 extractors.py 和 douyin_detail.py，只有网络是假的。这几处互相牵着，一条一条补，补好一条又带出一条：改了就整个走一遍。"""
import collections
import io
import json
import random
import re
import unittest
from unittest import mock

from app import core, human_check
from testkit import needs
from .sites import _gear
from .support import _cookie

AID, GATE = '812', b'<title>\xe9\xaa\x8c\xe8\xaf\x81\xe7\xa0\x81\xe4\xb8\xad\xe9\x97\xb4\xe9\xa1\xb5</title>'       # 验证码中间页
RATIOS = '540p', '720p', '1080p', 'default'
CASES = {
    'source': (720, 1080, 2160),                    # 作者传的原片
    # 播放入口的四档各怎么答：. 好好答，f 头一次没连上，5 3 4 一直是 502、403、429，x 给的不是视频，g 要人机验证，s 早就拦着
    'entry': ('....', '..f.', '...f', '..33', '...5', '..5.', '5...', '..xx', '4444', '5555', '3333', 'gggg', '.ggg', '..gg', 'ssss'),
    'default': ('原片', '1080p', '小'),              # 入口的 default 给的是哪一份
    'given': (0, 576, 720),                         # 合集的列表里自带的那份多清楚，0 = 没有
    'row': ('', '列表', '低的列表', '自己'),          # 早先记着的是谁说的
    'truth': (0, 720, 1080, 2160),                  # 作品自己的网页写到多清楚，0 = 没有能用的
    'page': ('自己', '列表 自己', '低的列表 自己', '自己 列表', '自己 低的列表', '低的列表', '验证', '没给', '没有浏览器'),       # 打开作品的网页，先后来了什么
    'verified': (False, True), 'more': (False, True),
    'want': ('', '720p60-h265', '1080p-h264', '2160p-h265', '1080p', 'original'),       # 重新解析时，原来选的是哪一档
    'cdn': ('好', '早先的打不开', '都打不开', '低的打不开'), 'old': (100, 3000)}          # 网页给的直接的地址；早先记着的有多久了
ALL = [_gear(h * 16 // 9, h, fps, codec, h * 10 + codec) for h, codec, fps in (
    (576, 0, 30), (720, 0, 30), (720, 1, 60), (1080, 0, 30), (1080, 1, 30), (1440, 1, 30), (2160, 1, 30))]


def _side(gear):
    return gear['play_addr']['height']


def _id(gear):
    return f'{_side(gear)}p{gear["FPS"] if gear["FPS"] > 32 else ""}-h26{4 + gear["is_h265"]}'


def _file(gear):
    """这一档是哪一份文件：(短边, 编码, 大小)"""
    return _side(gear), f'h26{4 + gear["is_h265"]}', gear['play_addr']['data_size']


def _upto(most):
    return [g for g in ALL if _side(g) <= most]


def _top(gears):
    return max(map(_side, gears), default=0)


class Case:
    """第 seed 种情况"""

    def __init__(self, seed):
        r = random.Random(seed)
        for k, choices in CASES.items():
            setattr(self, k, r.choice(choices))
        if r.random() < .5:
            self.want = ''
        if self.want:                               # 下载时重新解析的，都是一个一个来
            self.more = False
        if not self.more or self.given > self.source:
            self.given = 0
        self.how, self.now = dict(zip(RATIOS, self.entry)), 1e5
        self.tabs, self.plays, self.gates, self.fresh = 0, collections.Counter(), set(), set()
        self.own, self.low = _upto(min(self.truth, self.source)), _upto(720)
        self.ex = core.yt().extractors

    def file(self, ratio):
        """播放入口的这一档，真的是哪一份。540p 到 1080p 和网页里 H.264 的那几档是同样的文件"""
        if ratio == 'default' and self.default == '原片':
            return self.source, 'h265' if self.source > 1080 else 'h264', 10**8
        if ratio == 'default' and self.default == '小':              # 720p、60 帧的，网页里也有这一份
            return _file(ALL[2])
        return max(_file(g) for g in ALL if _side(g) <= min(self.source, {'540p': 576, '720p': 720}.get(ratio, 1080)) and not g['is_h265'])

    def request(self, req, *_a, **_k):
        def reply(h, codec, size, body=b'....ftyp'):
            got = io.BytesIO(body + json.dumps([h * 16 // 9, h, codec]).encode())
            got.url, got.status, got.headers = req.url, 200, {'Content-Length': str(size)}
            return got

        def lost(status):
            raise self.ex.ExtractorError('HTTP Error', cause=mock.Mock(status=status), expected=True)
        if 'snssdk' not in req.url:
            gear = next(g for g in ALL if g['gear_name'] in req.url)
            if not (self.opens(gear) or 'given' in req.url and self.cdn != '都打不开'):
                lost(0)
            return reply(*_file(gear))
        ratio = re.search(r'ratio=(\w+)', req.url)[1]
        how = self.how[ratio]
        self.plays[ratio] += 1
        if how in '534' or how == 'f' and self.plays[ratio] == 1:
            lost({'3': 403, '4': 429}.get(how, 502))
        if how in 'gs':
            self.gates.add('entry')
            return reply(0, '', 99, GATE)
        return reply(*self.file(ratio), b'....nope' if how == 'x' else b'....ftyp')

    def opens(self, gear):
        return self.cdn == '好' or self.cdn == '早先的打不开' and _id(gear) in self.fresh or self.cdn == '低的打不开' and _side(gear) == _top(self.own)

    def tab(self, _url, _cookies, _watch):
        from app import douyin_comments
        if self.page == '没有浏览器':
            raise douyin_comments.NoPage('没有')
        self.tabs += 1
        come = []
        for what in self.page.split():
            gears = {'自己': self.own, '列表': self.own, '低的列表': self.low}.get(what)
            if gears is not None:
                at, body = ('detail/?aweme_id=' + AID, {'aweme_detail': self.item(gears)}) if what == '自己' else ('mix/aweme/?mix_id=7', {'aweme_list': [self.item(gears)]})
                come += [(gears, 'https://www-hj.douyin.com/aweme/v1/web/' + at.replace('detail/', 'aweme/detail/', 1), body), None]

        def turn(_self, timeout):
            self.now += timeout
            got = come.pop(0) if come else None
            if got:
                self.fresh |= set(map(_id, got[0]))
                return got[1], 200, json.dumps({'status_code': 0, **got[2]})

        def shown(*_a):
            self.gates |= {'page'} if self.page == '验证' else set()
            return 'yes' if self.page == '验证' else ''
        return type('Tab', (), {'next': turn, 'readPosts': shown, 'closePosts': lambda *_a: None})()

    def item(self, gears, **play):
        return {'aweme_id': AID, 'mix_info': {'mix_id': '7'}, 'video': {
            'width': self.source * 16 // 9, 'height': self.source, 'duration': 82034, 'play_addr': {'uri': 'v', **play}, 'bit_rate': gears}}

    def parse(self, ydl):
        """→ (列出来的各档, 报错)"""
        from app import douyin_comments, douyin_detail as dd
        clock = mock.Mock(monotonic=lambda: self.now, time=lambda: self.now, sleep=lambda s: setattr(self, 'now', self.now + max(0, s)))
        ex, pace = self.ex, self.ex._Pace(99, 0)
        ie = ex.DouyinShareIE(ydl)
        ydl.params.update(vd_more=self.more, vd_want=[self.want] if self.want else [])
        with mock.patch.multiple(dd, _seen={}, _fails=0, _again=0.0, _why='', _none=False, _asked=0.0, time=clock), \
                mock.patch.multiple(human_check, _page={}, _done={}, _jar={}, _moved=float('-inf'), time=clock), mock.patch.object(douyin_comments, 'open_tab', self.tab), \
                mock.patch.multiple(ex, time=clock, _douyin_pace=pace, _entry_pace=ex._Pace(99, 0), page_fetch=lambda *_a: None, _douyin_items={}, mp4_info_range=lambda *_a: None,
                                    probe_mp4_header=lambda head: json.loads(head[8:]) if head[4:8] == b'ftyp' else (0, 0, None)), \
                mock.patch.multiple(ie, create=True, _request_webpage=self.request, to_screen=lambda *_a: None):
            if self.row:
                dd.keep(self.item(self.low if self.row == '低的列表' else self.own), own=self.row == '自己')
            self.now += self.old
            if self.verified:
                human_check.passed('douyin.com', [_cookie('ttwid', 'new', '.douyin.com')])
            self.now += 5
            if self.entry == 'ssss':
                pace.entry = self.now + 60
            mine = next((g['play_addr'] for g in ALL if _side(g) == self.given), None)
            try:
                return ie._extract_formats(AID, self.item([], **{**mine, 'uri': 'v', 'url_list': [mine['url_list'][0] + 'given']} if mine else {})['video']), None
            except ex.ExtractorError as e:
                return None, str(e)

    def broken(self, ydl):
        """哪几条规矩没守住"""
        out, error = self.parse(ydl)
        bad = []

        def need(ok, why):
            if not ok:
                bad.append(why)
        given = self.given if self.cdn != '都打不开' else 0             # 列表里自带的打得开，那一档就不去问入口了
        asks = [r for r in RATIOS if not given or r != {576: '540p', 720: '720p'}[given]]
        if any(self.how[r] in 'gs' for r in asks) and not self.verified:
            need(error and '人机验证' in error and not self.tabs, '播放入口要验证，用户还没做过：该停在这里，别的网页也不去开')
            return bad
        answered = {r: self.file(r) for r in asks if self.how[r] in '.f'}
        hand = {*answered.values(), *(_file(g) for g in ALL if _side(g) == given and not g['is_h265'])}
        have = max((h for h, *_ in hand), default=0)
        done, sure = have >= self.source, {'1080p', 'default'} <= {*answered}       # 和原片一样清楚了；播放入口最好的那一份问到了没有
        want = self.want if '-' in self.want else ''                    # 网页才给的那种
        lists = [g for g in ({'列表': self.own, '低的列表': self.low}.get(x) for x in [self.row, *(self.page.split() if self.tabs else ())]) if g]       # 见过的列表
        own = self.own if self.row == '自己' or self.tabs and '自己' in self.page else None          # 见过它自己的网页，写着哪几档
        row = self.own if self.row == '自己' else {'列表': self.own, '低的列表': self.low}.get(self.row)        # 早先记着的
        fits = row and (not want or want in map(_id, row)) and (done or _top(row) > have or _top(row) == have and sure)
        enough = done and not want or self.row == '自己' or fits
        self.fresh, fresh = set(), self.fresh
        stale = row and self.old > 600 and not all(self.opens(g) for g in row if _id(g) == want or not done and _side(g) in (have, _top(row)))        # 早先记着的地址打不开了：可以再开一次
        self.fresh = fresh
        need(stale or not (enough and self.tabs), '手里的够用，不用打开作品的网页')
        need(enough or self.tabs or self.page == '没有浏览器', '手里的不够用，却没去看作品的网页')
        need(self.tabs <= (2 if self.more else 1) + bool(stale), '网页开多了')
        need(all(n <= (3 if r == 'default' else 2) for r, n in self.plays.items()), '播放入口问多了')

        there = {_id(g): g for g in (max(lists, key=_top, default=[]) if own is None else own)}         # 说得最准的那一份里有哪几档
        better = [g for g in there.values() if _side(g) > have]
        if out is None:
            need('人机验证' not in error or self.gates or self.entry == 'ssss', '没有哪里要验证，却说要')
            need(not (want in there and self.opens(there[want]) and (own or done or fits)), '原来选的那一档打得开，却没解析成')
            if not self.want:
                need(not answered and not done, '手里有，却没解析成')
                need(not any(map(self.opens, better)), '网页给的更清楚、打得开，却没解析成')
                need(not (own and given and _top(own) == have), '它自己的网页说就这么清楚，手里就是，却没解析成')
            return bad
        got, ids = {(f['height'], f['vcodec'], f['filesize']) for f in out}, [f['format_id'] for f in out]
        best = max(h for h, *_ in got)
        first = next(f for f in out if f['height'] == best)
        why = first.get('vd_unconfirmed')
        need(hand <= got, '手里核实好的丢了')
        need(len(got) == len(out) or want in ids, '同一份列了两遍')
        need(len({*ids}) == len(ids), '编号重了')
        need(all(bool(f.get('vd_unconfirmed')) == (best < self.source) for f in out if f['height'] == best), '「原画未确认」标错了')
        if first.get('vd_all_there_is'):            # 说「抖音只给到这档」：原片问过了，它自己的网页列着没有更高的，或者播放入口都答了、列表也这么写
            need('default' in answered and (own and best >= _top(own) or sure and best in map(_top, lists)), '说只给到这档，其实不知道')
        elif best < self.source and self.page != '没有浏览器':
            need(isinstance(why, str) or 'default' in answered and all(_side(g) <= best for g in better), '没查成，没有写为什么')
            need(not (own and best >= _top(own) and sure and isinstance(why, bool)), '查过了，没有更高的，没有说')
        if not done:
            need(all(_file(g) in got for g in better if self.opens(g)), '更清楚的没列上')
            need(sure or all(_file(g) in got for g in there.values() if _side(g) == have and g['FPS'] > 32 and self.opens(g)), '入口没有都答，一样清楚、60 帧的没列上')
        need(not (self.tabs and self.page == '验证' and best < self.source and self.row != '自己') or why == 'verify', '网页要验证，没有说')
        need(not (want in there and self.opens(there[want])) or want in ids, '原来选的那一档没拿来用')
        need(answered or done or best > given or own, '只有列表自带的低清，当成解析好了')
        return bad


@needs('yt_dlp')
class EveryQualityTest(unittest.TestCase):
    def test_rules(self):
        """几千种情况，每一种都守规矩。没守住的：{哪一条: 第几种}"""
        bad = {}
        with core.new_ydl({'quiet': True, 'no_warnings': True, 'logger': core._Logger(), 'skip_download': True}) as ydl:
            for seed in range(3000):
                for rule in Case(seed).broken(ydl):
                    bad.setdefault(rule, seed)
        self.assertEqual(bad, {})
