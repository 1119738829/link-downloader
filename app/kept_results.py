"""解析页：排着队和正在解析的可以先停着，换好网络再继续；网站要人机验证了，自己停住（X-200）；关掉软件以后，解析结果还在（X-199）；
同一个链接再解析，直接用上次的结果（X-204）。存什么、存在哪见 result_store.py、parse_cache.py。"""
import logging
import math
import os
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

from . import core, explain, login_check, pacing
from .config import DATA
from .favorites import Favorites
from .parse_cache import ParseCache
from .result_store import ResultStore, clean, has_password, open_list, public, slim

log = logging.getLogger('app')
HEAD = dict(state='wait', gate='', busy='', again=False, auto=False, listed=False, playlet=None, extra=None, pick=None, picked=None, why=None, raw='', outdated=False,
            title='', cached=0, episode='')


@dataclass
class _Stop:
    """一个网站停住的那一次"""
    upto: int               # 到第几个为止都算在里面
    gate: bool              # 要人机验证，不然是说太频繁
    url: str
    why: explain.Why
    at: float               # 什么时候停住的
    told: bool = False      # 提示过了：用户自己关掉的，个数再变也不弹回来
    held: bool = False      # 有停着的了：以后一个也没有了，这一次就过去了


@dataclass
class _One:
    """原来就查全了的那一张，重新解析时要人机验证（见 _ask_verify）"""
    row: object
    run: int                # 第几次解析
    text: str
    go: object              # 点「去验证」做什么
    waits: bool = True      # 还没摆到提示条上，或者被停住的那条盖住了


class KeptResults:
    def _kept_init(self):
        self._kept = ResultStore(os.path.join(DATA, 'results.db'))
        self._kept_io = ThreadPoolExecutor(max_workers=1, thread_name_prefix='results')     # 一件一件按先后写
        self._kept_order = None         # 写进去的先后；None = 这次还没有过卡片
        self._kept_bad = set()          # 没写进去的编号（盘满了、正被别的程序占着），过一会儿再写；None = 先后没写进去
        self._kept_again = 0.0          # 什么时候可以再写
        self._kept_opening = []         # 正在读出来：摆好以后接着做什么
        self._kept_done = False         # 正在退出，不再存了
        self._repicked = set()          # 打开软件以后换过「清晰度」（video）、小说存成哪一种（text）的：还没摆出来的，上次自己挑的跟着不算
        self._parse_gate = threading.Lock()     # 轮到了、开始解析，和点「暂停解析」，只算一个
        self._asked = 0                 # 一共去解析过多少个
        self._busy_run, self._passed = Counter(), {}    # {网站: 连着几个说太频繁}；{网站: 用户什么时候做完验证、说要接着来的}
        self._stopped, self._stop_note = {}, ''         # {(网站, 是不是要人机验证): 停住的那一次}，后停住的在后面；提示条上怎么说的
        self._one = None                # 提示条上要说的那一张解析好的（_One）
        self._kept_heads = {}
        self._kept_last, self._kept_older = self._kept.ids(self._kept_heads)
        self._parsed = self.parser.cache = ParseCache(os.path.join(DATA, 'parsed.db'), lambda: self.settings.keep_parsed, lambda: core.login_marks(self.settings))
        self.favorites = Favorites(os.path.join(DATA, 'favorites.db'), self._parsed)
        self.manager.reparsed = lambda url: self._drop_parsed([url])        # 下载时才发现地址过期，已经重新解析过了：留着的那一份也过期了
        self._kept_io.submit(self._parsed.load)
        self._clean_parsed()

    @property
    def _kept_n(self):
        """上次留下来、还没摆出来的有几个"""
        if not self.rows or not (self._kept_last or self._kept_older):
            return len(self._kept_last) + len(self._kept_older)
        # 已在列表里的不再计入底下的「还有上次的」。移除当前卡片后，仍可找回上次的。
        before = {r.url: r for r in self.rows.values()}
        return sum(self._can_place(before.get(url), ready)
                   for sid in self._kept_last + self._kept_older
                   for url, ready in [self._kept_heads[sid]])

    @staticmethod
    def _can_place(row, ready):
        return row is None or bool(ready and not row.before and not row.collection and
                                   (row.held or row.state in ('parsing', 'error')))

    def _kept_less(self, gone):
        """上次留下来、还没摆出来的，存着的里面去掉了这几张"""
        self._kept_last, self._kept_older = ([x for x in ids if x not in gone] for ids in (self._kept_last, self._kept_older))
        self._update_res_label()

    # ------------------------------------------------------------ 同一个链接再解析
    def _clean_parsed(self):
        """到时间的清掉（设置里的「解析结果留多久」）：每分钟看一次，改了设置马上看一次。上次留下来、还没摆出来的只留标题和链接，正摆着的不动"""
        def work():
            self._parsed.sweep()
            if gone := self._kept.expire(self._kept_last + self._kept_older, self.settings.keep_parsed):
                self.bridge.ui_call.emit(lambda: self._kept_less(gone))
            self._kept.touch()
        try:
            self._kept_io.submit(work)
        except RuntimeError:                # 正在退出，下载那边才叫到这里
            pass

    def _forget_parsed(self, site=''):
        """这个网站的登录变了，看得到的可能不一样了：以前解析的不再拿来用。空的是全部"""
        self._parsed.forget(site)
        self._clean_parsed()

    def _drop_parsed(self, urls):
        """作品已失效或下载时重新解析过，不再使用旧地址。"""
        self._parsed.drop(*urls)
        self._clean_parsed()

    # ------------------------------------------------------------ 暂停解析
    @staticmethod
    def _can_pause(row):
        """本地缓存直接读，已另行确认过的实况补全单独管理"""
        return row.state == 'parsing' and not row.held and not row.recall and not row.ks_progress

    def _queued(self, row):
        """排着队、还没轮到的"""
        return self._can_pause(row) and row.begun != row.run

    def _toggle_parse(self):
        """照按钮上写着的做：正要点「暂停解析」，最后一个刚好轮到了，不能变成全部继续"""
        if self.hold_btn.text().startswith('继续'):
            self._go_on()
        else:
            self._hold_queued()

    def _go_on(self, site=''):
        """继续解析：先停着的都接着来，重新解析到一半停下来的、等着做人机验证的也算（说要验证的那一张、「再查画质」没轮到的），不用再单独点。
        site：只要因为它说太频繁停住的，用户自己停的、别的网站的不动"""
        rows = list(self.rows.values())
        gates = {r.gate for r in rows} - {''}
        self._look_again(*[r.token for r in rows if (r.held and r.busy == site if site else r.held or r.again or r.gate or
                                                     r.state == 'error' and r.why.act == explain.VERIFY and pacing.site(r.url) in gates)])

    def _fresh(self, *sites):
        """用户做完了验证、说要接着来：这几个网站从头数。在这以前问出去、这时候才回话的不算数（见 _on_parse_failed）"""
        for site in sites:
            self._passed[site] = time.monotonic()
            self._busy_run.pop(site, None)

    def _hold_queued(self, site='', gate=False, every=False, upto=math.inf, only=None):
        """网站拦住只停它排着队的。用户自己点的（site 为空），在途的也停，only 指单独这一张。
        gate：它要人机验证，不然是说太频繁；
        every：信息已经在手里的也停，不然它们照样解析得出来，不用跟着停；upto：到第几个为止，后来新加的不算"""
        with self._parse_gate:
            if site:
                rows = [r for r in self.rows.values() if self._queued(r) and r.asked <= upto
                        and pacing.site(r.url) == site and (every or not core.at_hand(r.url))]
            else:
                rows = [r for r in self.rows.values() if (only is None or only is r) and self._can_pause(r)]
            for row in rows:
                row.run += 1            # 排队时、发请求前会再查，已经问出去的迟到回话也不再接受
        if rows:
            self.parser.wake()
        self._hold(rows, site, gate)
        if gate:                        # 早先因为说太频繁停住的，也改成等验证：做完了一起接着来
            waits = [r for r in self.rows.values() if r.busy == site]
            for row in waits:
                row.gate, row.busy = site, ''
            self._render_later(waits)
        return len(rows)

    def _hold(self, rows, site='', gate=False):
        """这几张先停着。用户自己点的，site 是空的"""
        self._render_later(rows)
        for row in rows:
            row.gate, row.busy = (site, '') if gate else ('', site)
            row.again = not site and bool(row.before or row.collection)
            if row.before:              # 「再查一次」的：原来的结果还在
                row.state, row.video, row.before, row.kept = 'ok', row.before, None, None
                if not core.unseen(row.video.info):         # 原来就查全了的（重开以后同一批又粘贴了一遍）：不用再去问
                    row.gate = row.busy = ''
            elif row.collection:
                row.state = 'list'
            else:
                row.state, row.held = 'parsing', True
        self._update_res_label()

    def _stop_of(self, row, site):
        """这一张是哪一次停住以前就加进来的，照后停住的算。后来新加的、停住以后用户做完验证或者说过要接着来的，都没有"""
        return next((stop for (at, _gate), stop in reversed(self._stopped.items())
                     if at == site and row.asked <= stop.upto and stop.at > self._passed.get(site, -1)), None)

    def _stop_rest(self, row, why):
        """这一张没解析成。是因为网站要人机验证（连着两个说太频繁也算）的话，后面排着的再去问也一样：都先停着，不让用户看着几十张一起失败。
        返回后面停住了几个。None = 这一张自己也算先停着：一起加进来的里面，已经有一张写着要验证了"""
        site, level = pacing.site(row.url), explain.stops(why)
        self._busy_run[site] += level == 1
        if not (site and level) or level == 1 and self._busy_run[site] < 2:
            return 0
        gate, stop = level == 2, self._stop_of(row, site)
        late = stop and (stop.gate or not gate)         # 停住以前就加进来的，这时候才没成：还算那一次，后来新加的不跟着停
        if not late:
            for kind in {gate, False}:          # 早先因为说太频繁停住的，也改成等验证（_hold_queued）；等着验证的不因为后来说太频繁就算了
                self._stopped.pop((site, kind), None)
            stop = self._stopped[site, gate] = _Stop(self._asked, gate, row.url, why, time.monotonic())
        n = self._hold_queued(site, stop.gate, core.at_hand(row.url), stop.upto)        # 信息在手里的也没成，别的在手里的也一样
        if late and n:                  # 先停住了一小批，这时候剩下的也停了：要再说一次
            stop.told = False
        return None if late and gate else n

    def _stop_again(self):
        """上次的摆出来了，里面有停在人机验证上的：那条提示也摆出来。停着的全是解析好的、读过的列表时，别处没有「去验证」可点"""
        for site in {r.gate for r in self.rows.values()} - {'', *(site for site, gate in self._stopped if gate)}:
            rows = list(self.rows.values())         # 拦人的是哪个网页：说要验证的那一张上记着；「再查一次」时碰到的，原来的结果还在，也记着
            row = next((r for r in rows if r.state == 'error' and r.why.act == explain.VERIFY and pacing.site(r.url) == site), None) or \
                next((r for r in sorted(rows, key=lambda r: r.gate != '') if r.state == 'ok' and self._at_gate(r, site)), None) or next(r for r in rows if r.gate == site)
            why = row.why or explain.Why(f'{login_check.name_of(site)}要求人机验证', page=core.gate(row.video and row.video.info))
            stop = _Stop(0, True, row.url, why, time.monotonic())           # 只管摆出来的这些：重开以后先粘贴的不算，它们停住了的照旧先说它们
            self._stopped = {(site, True): stop, **self._stopped}

    def _stop_up(self):
        """提示条上正说着哪些停住了"""
        return bool(self._stop_note) and not self.notice.isHidden() and self.notice.label.text() == self._stop_note

    def _ask_verify(self, row, text, page):
        """原来就查全了的，重新解析时要人机验证：结果还留着，卡片上没有「去验证」，在提示条上给（_tell_stopped）"""
        run = row.run

        def go():
            self.notice.hide()
            self.verify_for_url(row.url, page, then=lambda: self._look_again(row.token) if self.rows.get(row.token) is row and row.run == run else None)
        self._one = _One(row, run, text, go)
        if self._stop_up():         # 正说着哪些停住了：不去盖掉它，先说一声，等它收起来再摆
            self.notify(text, 'error')

    def _tell_stopped(self):
        """停住了：提示条上写着现在停着几个（正在解析的那一两个随后没成，也算进来）。都接着来了、移除了就收起来，用户自己关掉的不再弹。
        停着好几次的（几个网站，或者同一个网站先要验证、后来的又说太频繁），先说后停住的那个，它好了再说前面的，最后说 _ask_verify 的那一张：它又解析了、移除了也收起来"""
        one, on = self._one, bool(self._one) and self.notice._on_click is self._one.go
        if one and (self.rows.get(one.row.token) is not one.row or one.row.run != one.run):
            one = self._one = None
            if on:
                self.notice.hide()
        last = None
        for (site, gate), stop in list(self._stopped.items()):
            rows = [r for r in self.rows.values() if r.asked <= stop.upto]
            if n := sum((r.gate if gate else r.held and r.busy) == site for r in rows):
                last, stop.held = (site, stop, n), True
            elif stop.held or not any(r.state == 'parsing' and not r.held and pacing.site(r.url) == site for r in rows):
                del self._stopped[site, gate]
        up = self._stop_up()
        if last and (up or not last[1].told):
            site, stop, n = last
            url, why = stop.url, stop.why
            if one and pacing.site(one.row.url) == site:            # 同一个网站的，这一条上就有「去验证」
                one = self._one = None
            elif one and on and not self.notice.isHidden():
                one.waits = True
            self._stop_note = re.sub('，(过一会儿|请稍后)再试$', '', why.head) + (f'，剩下的 {n} 个先停着' if stop.gate else f'：剩下的 {n} 个先停着，过几分钟再点「继续解析」')
            self.notice.show_notice(self._stop_note, *('去验证', lambda: self.verify_for_url(url, why.page)) if stop.gate else ('继续解析', lambda: self._go_on(site)))
            if not stop.told and self.settings.notify_done and not self.isActiveWindow():
                self._tray_message('解析先停住了', self._stop_note)
            stop.told = True
        elif up and not last:
            self.notice.hide()
        if one and one.waits and not self._stop_up():
            one.waits = False
            self.notice.show_notice(one.text, '去验证', one.go)

    # ------------------------------------------------------------ 存
    @staticmethod
    def _is_private(row):
        """从 Pixiv 私密收藏来的：不记解析记录，也不存"""
        if row.private_pick or (row.collection or {}).get('private'):
            return True
        if 'pixiv.net' not in row.url.lower():
            return False
        from . import pixiv_lists
        return pixiv_lists.is_private_tab((pixiv_lists.match(row.url) or {}).get('tab'))

    def _stays(self, row):
        """关掉软件以后还留着的"""
        return not (self._is_private(row) or row.extra or has_password(row.url))

    def _mine(self, head, video):
        """上次自己挑的是哪一种。后来换过「清晰度」、小说存成哪一种的，和已经摆着的一样，照新换的选"""
        if 'quality' in self._repicked and self._video_choice(video, head['picked']):
            return None
        return None if self._ruled_by(head['picked'], video) in self._repicked else head['picked']

    @staticmethod
    def _kept_head(row):
        head = {'url': row.url, 'state': 'wait' if row.state == 'parsing' else row.state, 'gate': row.gate, 'busy': row.busy if row.held else '', 'again': row.again,
                'auto': row.auto_download, 'listed': row.from_collection, 'episode': row.episode,
                'playlet': row.playlet, 'extra': clean(row.extra), 'pick': row.pick, 'picked': row.picked,
                'why': asdict(row.why) if row.why else None, 'raw': row.error_raw, 'outdated': row.outdated,
                'title': row.video.title if row.video else (row.collection or {}).get('title') or row.title, 'cached': row.cached}
        if head['state'] == 'list' and public(row.collection) is None:
            head.update(state='wait', title='')         # B站 的稍后再看、私密收藏夹：只留链接，照重开以后的登录重新读
        return head

    def _keep_again(self, row):
        """列表里又读了几页、小说少了几章：东西还是那一份，内容变了"""
        row.kept = None
        self._update_res_label()

    def _sync_kept(self, last=False):
        """有变化的卡片存一份。顶上那一行每次刷新时看一遍，退出时再看一遍（last）"""
        if self._kept_done:
            return
        bad = set()
        if self._kept_bad and (last or time.monotonic() >= self._kept_again):
            bad, self._kept_again = self._kept_bad.copy(), time.monotonic() + 30
            self._kept_bad -= bad
        ids = []
        for row in sorted(self.rows.values(), key=lambda r: self.res_list.indexOf(r.card)):
            if not self._stays(row):
                row.kept = None
                continue
            ids.append(row.sid)
            old = row.kept
            if old and old[0]['state'] != 'wait' and (row.state == 'parsing' and not row.held or row.state == 'error' and row.collection):
                head, video, col = {**old[0], 'auto': row.auto_download, 'again': old[0]['again'] and row.state == 'parsing'}, *old[1:]
                # 正在重新解析、列表这次没读成：存着的还是原来那一份。取消了自动下载、接着读过了的要跟着改
            else:
                head, video, col = self._kept_head(row), row.video, row.collection
            same = old and old[1] is video and old[2] is col and row.sid not in bad
            if same and old[0] == head:
                continue
            row.kept = head, video, col
            body = None if same else {}
            if not same and head['state'] in ('ok', 'list'):        # 列表随时会接着往下读、切到私密收藏：现在就抄一份，不能等写的时候再看
                body = {'col': clean(public(video.collection if head['state'] == 'ok' else col))}
            self._kept_io.submit(self._keep, row.sid, head, body, video)
        if not ids and self._kept_order is None:
            return
        if ids and self._kept_last and not self._kept_opening:      # 没点「回到上次的」，先解析了别的：上次的留着，再上一次的不要了，不然越攒越多
            self._kept_older = []
        order = ids, self._kept_last + self._kept_older
        if order != self._kept_order or None in bad:
            self._kept_order = order
            self._kept_io.submit(self._keep_order, *order)

    def _keep(self, sid, head, body, video):
        """在后台存一张。body：不只是改了选择，解析出来的东西也变了"""
        try:
            if body and head['state'] == 'ok':
                body.update(info=slim(video.info), locked=video.locked)
            done = self._kept.put(sid, head, body)
        except Exception as e:  # noqa: BLE001 - 存不成整份的，至少把链接留下。正好别的地方在改它的，过一会儿再存
            log.exception('这张卡片只留下了链接')
            self._kept.put(sid, dict(head, state='wait'), {})
            done = not isinstance(e, RuntimeError)
        if not done:
            self._kept_bad.add(sid)

    def _keep_order(self, *order):
        if not self._kept.arrange(*order):
            self._kept_bad.add(None)

    def _kept_stop(self):
        """退出时：把还没写完的写完"""
        self._kept_done = True
        self._kept_io.shutdown()
        self._kept.close()
        self._parsed.close()

    # ------------------------------------------------------------ 摆出来
    def _open_kept(self, then=None, older=True):
        """把上次留下来的摆成卡片，接在已有的下面。then：摆好以后接着做什么；older：上次就没摆出来的也要"""
        if self._kept_opening:
            self._kept_opening.append(then)
            return
        run = self._kept_opening = [then]
        parts = [set(self._kept_last), set(self._kept_older if older else ())]
        ids = [sid for sid in self._kept_last + self._kept_older if sid in parts[0] | parts[1]]

        def work():
            cards = []
            for sid in ids:
                if self._kept_opening is not run or self._kept_done:        # 清空了、正在退出
                    return
                try:
                    if one := self._kept.one(sid):
                        cards.append(self._kept_card(sid, *one))
                except Exception:  # noqa: BLE001 - 一张读不出来，别的照样
                    log.exception('上次的解析结果有一张读不出来')
            self.bridge.ui_call.emit(lambda: self._kept_opening is run and not self._kept_done and show(cards))

        def show(cards):
            self._kept_opening, self.fresh, shown = [], False, set()
            for part in parts:                  # 上次、上上次都有同一个链接的，用上次的。同一次里的都要：一条推文里有好几个视频
                before = {row.url: row for row in self.rows.values()}
                for card in cards:
                    if card[0] in part and self._place_kept(before, *card):
                        shown.add(card[0])
            self._kept_last, self._kept_older = [], [sid for sid in self._kept_older if sid not in parts[1]]
            if cards:
                self._kept_order = ()           # 摆出来以后全去掉了，存着的也要跟着去掉
            self._stop_again()
            if not shown:
                self.notify('上次的都已经在列表里了' if cards else '上次的解析结果读不出来了，要重新解析', 'info' if cards else 'error')
            elif older and not self._stopped:
                restored = [r for r in self.rows.values() if r.sid in shown and not r.before]
                if restored:
                    n = len(restored)
                    self.notify(f'已从缓存恢复 {n} 条' if all(r.state in ('ok', 'list') for r in restored) else f'已恢复 {n} 个解析结果')
            self._update_parse_mode()
            self._update_res_label()
            self._go('parse')
            for job in run:
                if job:
                    job()
        self._kept_io.submit(work)

    def _stop_opening(self):
        """清空了：正在读的不再往外摆，留着下次"""
        self._kept_opening = []

    def _place_kept(self, before, sid, head, video, col, why):
        """摆一张。before：{链接: 已经有的卡片}。这次又解析过的不重复摆：没解析成的换成上次成了的，正在解析的先用上次的垫着。返回摆了没有"""
        if row := before.get(head['url']):
            wait = row.state == 'parsing' and not row.held
            if not self._can_place(row, head['state'] in ('ok', 'list')):
                return False
            if wait:
                if video:
                    video.episode = row.episode
                row.sid, row.kept, row.before, row.collection, row.cached = sid, (head, video, col), video, col, head['cached']
                row.pick, row.picked = head['pick'], None if row.auto_download else self._mine(head, video)        # 这次又从选集里勾了自动下载的，照这次的来
                return True
            self._remove_result(before.pop(head['url']).token)
        self._show_kept(sid, head, video, col, why)
        return True

    def _kept_card(self, sid, head, body):
        """在后台：存着的 → 视频、列表、为什么没解析成功。读不出来的当成还没解析"""
        video = col = why = None
        head = {**HEAD, **head}
        head.update({k: tuple(head[k]) for k in ('pick', 'picked') if isinstance(head[k], list)})
        try:
            if head['state'] == 'ok':
                video = core.Parser._make(head['url'], body['info'], self.settings, body['locked'])
                if core.needs_hdr(video.info, video.options, self.settings.show_hdr):       # 「显示 HDR」关掉了：和刚解析时一样先说清楚，不能变成只下声音
                    raise ValueError(core.HDR_ONLY_MSG)
                video.collection = open_list(body['col'])
                video.episode = head['episode']
            elif head['state'] == 'list':
                col = open_list(body['col'])
            elif head['state'] == 'error':
                why = explain.Why(**head['why'])
        except Exception:  # noqa: BLE001 - 换了版本，以前存的对不上
            log.info('这张卡片要重新解析', exc_info=True)
            head['state'], video = 'wait', None
        return sid, head, video, col, why

    def _show_kept(self, sid, head, video, col, why):
        row = self.rows[self._new_row(head['url'])]
        row.sid, row.state, row.video, row.collection = sid, head['state'], video, col
        if row.state == 'wait':
            row.state, row.held = 'parsing', True
        row.from_collection, row.playlet, row.extra, row.title, row.cached = (head[k] for k in ('listed', 'playlet', 'extra', 'title', 'cached'))
        row.episode = head['episode']
        row.gate, row.busy, row.again, row.pick, row.auto_download = (head[k] for k in ('gate', 'busy', 'again', 'pick', 'auto'))
        row.picked = self._mine(head, video)
        if video and not self._held(row):       # 已经解析好的不接着自动下载，只有「等查到更高的再下」的还等着
            row.auto_download = False
        if why:
            row.why, row.error, row.error_raw, row.outdated = why, why.text, head['raw'], head['outdated']
        row.kept = {**self._kept_head(row), 'picked': head['picked']}, video, col       # 自己挑的不算了，存着的也要跟着改

    def _drop_kept_pixiv(self, keep_login, again):
        """换了 Pixiv 账号：上次留下来、还没摆出来的也去掉，和摆着的一样，keep_login 时留着等登录的。again：正在摆出来的，摆好了再去一遍"""
        if self._kept_opening:
            self._kept_opening.append(again)
        elif self._kept_last or self._kept_older:
            def old(head):
                return login_check.key_of(head['url']) == 'pixiv.net' and not (
                    keep_login and head.get('state') == 'error' and (head.get('why') or {}).get('act') in (explain.LOGIN, explain.AGAIN))

            def work():
                gone = self._kept.drop(old)
                self.bridge.ui_call.emit(lambda: self._kept_less(gone))
            self._kept_io.submit(work)
