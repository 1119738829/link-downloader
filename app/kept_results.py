"""解析页：排着队的可以先停着，换好网络再继续；关掉软件以后，解析结果还在（X-199）。存什么、存在哪见 result_store.py。"""
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from . import core, explain, login_check
from .config import DATA
from .result_store import ResultStore, clean, has_password, open_list, public, slim

log = logging.getLogger('app')
HEAD = dict(state='wait', auto=False, listed=False, playlet=None, extra=None, pick=None, picked=None, why=None, raw='', outdated=False)


class KeptResults:
    def _kept_init(self):
        self._kept = ResultStore(os.path.join(DATA, 'results.db'))
        self._kept_io = ThreadPoolExecutor(max_workers=1, thread_name_prefix='results')     # 一件一件按先后写
        self._kept_order = None         # 写进去的先后；None = 这次还没有过卡片
        self._kept_bad = set()          # 没写进去的编号（盘满了、正被别的程序占着），过一会儿再写；None = 先后没写进去
        self._kept_again = 0.0          # 什么时候可以再写
        self._kept_opening = []         # 正在读出来：摆好以后接着做什么
        self._kept_done = False         # 正在退出，不再存了
        self._parse_gate = threading.Lock()     # 轮到了、开始解析，和点「暂停解析」，只算一个
        self._kept_last, self._kept_older = self._kept.ids()        # 还没摆出来的：上次摆着的、上次就没摆出来的

    @property
    def _kept_n(self):
        """上次留下来、还没摆出来的有几个"""
        return len(self._kept_last) + len(self._kept_older)

    # ------------------------------------------------------------ 暂停解析
    @staticmethod
    def _queued(row):
        """排着队、还没轮到的"""
        return row.state == 'parsing' and not row.held and row.begun != row.run

    def _toggle_parse(self):
        with self._parse_gate:
            queued = [r for r in self.rows.values() if self._queued(r)]
            for row in queued:
                row.run += 1            # 队里的那一个不算数了，轮到时自己会走
        if not queued:
            queued = [r for r in self.rows.values() if r.held]
            self._render_later(queued)
            self._look_again(*[r.token for r in queued])
            return
        self._render_later(queued)
        for row in queued:
            if row.before:              # 「再查一次」还没轮到的：原来的结果还在
                row.state, row.video, row.before = 'ok', row.before, None
            elif row.collection:
                row.state = 'list'
            else:
                row.held = True
        self._update_res_label()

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

    @staticmethod
    def _kept_head(row):
        head = {'url': row.url, 'state': 'wait' if row.state == 'parsing' else row.state, 'auto': row.auto_download, 'listed': row.from_collection,
                'playlet': row.playlet, 'extra': clean(row.extra), 'pick': row.pick, 'picked': row.picked,
                'why': asdict(row.why) if row.why else None, 'raw': row.error_raw, 'outdated': row.outdated}
        if head['state'] == 'list' and public(row.collection) is None:
            head['state'] = 'wait'          # B站 的稍后再看、私密收藏夹：只留链接，照重开以后的登录重新读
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
            if self._is_private(row) or row.extra or has_password(row.url):
                row.kept = None         # 不留的
                continue
            ids.append(row.sid)
            old = row.kept
            if old and old[0]['state'] != 'wait' and (row.state == 'parsing' and not row.held or row.state == 'error' and row.collection):
                head, video, col = dict(old[0], auto=row.auto_download), *old[1:]       # 正在重新解析、列表这次没读成：存着的还是原来那一份。取消了自动下载要跟着改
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
            self._kept_opening, self.fresh, shown = [], False, 0
            for part in parts:                  # 上次、上上次都有同一个链接的，用上次的。同一次里的都要：一条推文里有好几个视频
                before = {row.url: row for row in self.rows.values()}
                for card in cards:
                    if card[0] in part:
                        shown += self._place_kept(before, *card)
            self._kept_last, self._kept_older = [], [sid for sid in self._kept_older if sid not in parts[1]]
            if cards:
                self._kept_order = ()           # 摆出来以后全去掉了，存着的也要跟着去掉
            if not shown:
                self.notify('上次的都已经在列表里了' if cards else '上次的解析结果读不出来了，要重新解析', 'info' if cards else 'error')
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
            if head['state'] not in ('ok', 'list') or row.before or row.collection or not (wait or row.held or row.state == 'error'):
                return False
            if wait:
                row.sid, row.kept, row.before, row.collection = sid, (head, video, col), video, col
                row.pick, row.picked = head['pick'], head['picked']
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
        row.from_collection, row.playlet, row.extra = head['listed'], head['playlet'], head['extra']
        row.pick, row.picked, row.auto_download = head['pick'], head['picked'], head['auto']
        if video and not self._held(row):       # 已经解析好的不接着自动下载，只有「等查到更高的再下」的还等着
            row.auto_download = False
        if why:
            row.why, row.error, row.error_raw, row.outdated = why, why.text, head['raw'], head['outdated']
        row.kept = self._kept_head(row), video, col

    def _drop_kept_pixiv(self, keep_login, again):
        """换了 Pixiv 账号：上次留下来、还没摆出来的也去掉，和摆着的一样，keep_login 时留着等登录的。again：正在摆出来的，摆好了再去一遍"""
        if self._kept_opening:
            self._kept_opening.append(again)
        elif self._kept_n:
            def old(head):
                return login_check.key_of(head['url']) == 'pixiv.net' and not (
                    keep_login and head.get('state') == 'error' and (head.get('why') or {}).get('act') in (explain.LOGIN, explain.AGAIN))

            def work():
                gone = self._kept.drop(old)
                self.bridge.ui_call.emit(lambda: show(gone))

            def show(gone):
                self._kept_last, self._kept_older = ([x for x in ids if x not in gone] for ids in (self._kept_last, self._kept_older))
                self._update_res_label()
            self._kept_io.submit(work)
