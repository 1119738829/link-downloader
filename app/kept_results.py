"""解析页：排着队的可以先停着，换好网络再继续；关掉软件以后，解析结果还在（X-199）。存什么、存在哪见 result_store.py。"""
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from . import core, explain, login_check
from .config import DATA
from .result_store import ResultStore, clean, open_list, slim

log = logging.getLogger('app')


class KeptResults:
    def _kept_init(self):
        self._kept = ResultStore(os.path.join(DATA, 'results.db'))
        self._kept_io = ThreadPoolExecutor(max_workers=1, thread_name_prefix='results')     # 一件一件按先后写
        self._kept_order = None         # 写进去的先后；None = 这次还没有过卡片
        self._kept_opening = []         # 正在读出来：摆好以后接着做什么
        self._kept_done = False         # 正在退出，不再存了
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
        queued = [r for r in self.rows.values() if self._queued(r)]
        if not queued:
            self._look_again(*[token for token, r in self.rows.items() if r.held])
            return
        for row in queued:
            row.run += 1                # 队里的那一个不算数了，轮到时自己会走
            if row.before:              # 「再查一次」还没轮到的：原来的结果还在
                row.state, row.video, row.before = 'ok', row.before, None
            elif row.collection:
                row.state = 'list'
            else:
                row.held = True
            self._render_result(row)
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
        return {'url': row.url, 'state': 'wait' if row.state == 'parsing' else row.state, 'auto': row.auto_download, 'listed': row.from_collection,
                'playlet': row.playlet, 'extra': clean(row.extra), 'pick': row.pick, 'picked': row.picked,
                'why': asdict(row.why) if row.why else None, 'raw': row.error_raw, 'outdated': row.outdated}

    def _keep_again(self, row):
        """列表里又读了几页：东西还是那一份，内容变了"""
        row.kept = None
        self._update_res_label()

    def _sync_kept(self):
        """有变化的卡片存一份。顶上那一行每次刷新时看一遍，退出时再看一遍"""
        if self._kept_opening or self._kept_done:       # 上次的正在摆出来：摆好了再看
            return
        ids = []
        for row in sorted(self.rows.values(), key=lambda r: self.res_list.indexOf(r.card)):
            if self._is_private(row):
                continue
            ids.append(row.sid)
            if row.kept and row.kept[0]['state'] != 'wait' and (row.state == 'parsing' and not row.held or row.state == 'error' and row.collection):
                continue                # 正在重新解析、列表这次没读成：存着的还是原来那一份
            head, video, col = self._kept_head(row), row.video, row.collection
            old = row.kept
            same = old and old[1] is video and old[2] is col
            if same and old[0] == head:
                continue
            row.kept = head, video, col
            self._kept_io.submit(self._keep, row.sid, head, video, col, not same)
        if not ids and self._kept_order is None:
            return
        if ids and self._kept_last:             # 没点「回到上次的」，先解析了别的：上次的留着，再上一次的不要了，不然越攒越多
            self._kept_older = []
        order = ids, self._kept_last + self._kept_older
        if order != self._kept_order:
            self._kept_order = order
            self._kept_io.submit(self._kept.arrange, *order)

    def _keep(self, sid, head, video, col, whole):
        """在后台存一张。whole：解析出来的东西也变了，不只是改了选择"""
        try:
            body = None
            if whole:
                body = {'info': slim(video.info), 'locked': video.locked, 'col': clean(video.collection)} if head['state'] == 'ok' else {
                    'col': clean(col)} if head['state'] == 'list' else {}
            self._kept.put(sid, head, body)
        except Exception:  # noqa: BLE001 - 存不成整份的（正好别的地方在改它），至少把链接留下
            log.exception('这张卡片只留下了链接')
            self._kept.put(sid, dict(head, state='wait'), {})

    def _kept_stop(self):
        """退出时：把还没写完的写完"""
        self._kept_done = True
        self._kept_io.shutdown()
        self._kept.close()

    # ------------------------------------------------------------ 摆出来
    def _open_kept(self, then=None):
        """把上次留下来的摆成卡片，接在已有的下面。then：摆好以后接着做什么"""
        first = not self._kept_opening
        self._kept_opening.append(then)
        if not first:
            return
        ids = self._kept_last + self._kept_older

        def work():
            cards = []
            try:
                for sid in ids:
                    if one := self._kept.one(sid):
                        cards.append(self._kept_card(sid, *one))
            except Exception:  # noqa: BLE001 - 读不出来也要回话，不能让按钮点了没反应
                log.exception('读不出上次的解析结果')
            self.bridge.ui_call.emit(lambda: show(cards))

        def show(cards):
            before = {row.url: row for row in self.rows.values()}
            n = len(self.rows)
            for sid, head, *rest in cards:
                if row := before.get(head['url']):      # 这次又解析过：没解析成的换成上次成了的，别的不重复摆
                    if head['state'] not in ('ok', 'list') or row.state != 'error' and not row.held:
                        continue
                    self._remove_result(before.pop(head['url']).token)
                    n -= 1
                self._show_kept(sid, head, *rest)
            jobs, self._kept_opening = self._kept_opening, []
            self._kept_last, self._kept_older, self.fresh = [], [], False
            if len(self.rows) == n:
                self.notify('上次的都已经在列表里了' if cards else '上次的解析结果读不出来了，要重新解析', 'info' if cards else 'error')
            self._update_parse_mode()
            self._update_res_label()
            self._go('parse')
            for job in jobs:
                if job:
                    job()
        self._kept_io.submit(work)

    def _kept_card(self, sid, head, body):
        """在后台：存着的 → 视频、列表、为什么没解析成功。读不出来的当成还没解析"""
        video = col = why = None
        try:
            if head['state'] == 'ok':
                video = core.Parser._make(head['url'], body['info'], self.settings, body['locked'])
                video.collection = open_list(body['col'])
            elif head['state'] == 'list':
                col = open_list(body['col'])
            elif head['state'] == 'error':
                why = explain.Why(**head['why'])
        except Exception:  # noqa: BLE001 - 换了版本，以前存的对不上
            log.exception('这张卡片要重新解析')
            head['state'] = 'wait'
        return sid, head, video, col, why

    def _show_kept(self, sid, head, video, col, why):
        row = self.rows[self._new_row(head['url'])]
        row.sid, row.state, row.video, row.collection = sid, head['state'], video, col
        if row.state == 'wait':
            row.state, row.held = 'parsing', True
        row.from_collection, row.playlet, row.extra = head['listed'], head['playlet'], head['extra']
        row.pick, row.picked = (tuple(v) if isinstance(v, list) else v for v in (head['pick'], head['picked']))
        row.auto_download = head['auto']
        if video and not self._held(row):       # 已经解析好的不接着自动下载，只有「等查到更高的再下」的还等着
            row.auto_download = False
        if why:
            row.why, row.error, row.error_raw, row.outdated = why, why.text, head['raw'], head['outdated']
        row.kept = self._kept_head(row), video, col

    def _drop_kept_pixiv(self, again):
        """换了 Pixiv 账号：上次留下来、还没摆出来的也去掉。没解析成的留着，登录好了可以重试。again：正在摆出来的，摆好了再去一遍"""
        if self._kept_opening:
            self._kept_opening.append(again)
        elif self._kept_n:
            def work():
                gone = self._kept.drop(lambda head: head['state'] != 'error' and login_check.key_of(head['url']) == 'pixiv.net')
                self.bridge.ui_call.emit(lambda: show(gone))

            def show(gone):
                self._kept_last, self._kept_older = ([x for x in ids if x not in gone] for ids in (self._kept_last, self._kept_older))
                self._update_res_label()
            self._kept_io.submit(work)
