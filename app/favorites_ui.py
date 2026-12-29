"""本机收藏夹，和平台自己的收藏、下载分区分开。"""
from collections import Counter

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from . import core, icons, ui
from .favorites import favorite_url
from .folder_dialog import TextDialog
from .theme import c
from .ui_kit import COLUMN, button, centered, clear_widget, label, scroll_area
from .widgets import ElidedLabel, TitleLink


class FavoriteButton(ui.IconButton):
    def __init__(self, win, url, title, platform, uploader=''):
        super().__init__('star', size=30, icon_size=20)
        self.win, self.url = win, url
        self.data = dict(url=url, title=title, platform=platform, uploader=uploader)
        self.clicked.connect(self.toggle_link)
        self.sync()

    def sync(self):
        on = self.win.favorites.contains(self.url)
        tip = '取消收藏' if on else '收藏'
        self.color_role = 'accent' if on else 'text2'
        self.setAccessibleName(tip)
        self.set_icon('star_filled' if on else 'star', tip)

    def toggle_link(self):
        self.win.pages['favorites'].request('toggle', **self.data)


def favorite_heading(win, column, widget, url, title, platform, uploader=''):
    clean = favorite_url(url)
    if title == url:
        title = clean
    url = clean
    if not url:
        column.addWidget(widget)
        return
    line = QHBoxLayout()
    line.setSpacing(6)
    line.addWidget(widget, 1)
    if isinstance(widget, TitleLink):
        line.addStretch()
    line.addWidget(FavoriteButton(win, url, title, platform, uploader))
    column.addLayout(line)


class FavoritesPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.setObjectName('page')
        self.win = win
        self.data = dict(items=[], folders=[], bytes=0)
        self.picking, self.picked, self.limit = False, set(), 100
        self.count = label('', 'meta')
        self.pick = button('多选', lambda: self.set_picking(not self.picking))
        self.clear = button('清理缓存', self.clear_cache, tip='只清收藏夹的解析缓存，保留收藏和分类')
        head = win._page_header('收藏夹', [self.pick, self.clear], self.count)
        layout = head.layout()
        layout.addSpacing(6)
        self.search = QLineEdit()
        self.search.setObjectName('search')
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText('搜索标题、作者、平台、分类或链接')
        self.search_icon = self.search.addAction(icons.icon('search', c('text3')), QLineEdit.LeadingPosition)
        self.timer = QTimer(self, singleShot=True, interval=140)
        self.search.textChanged.connect(lambda: self.timer.start())
        self.timer.timeout.connect(self.reset_view)
        layout.addWidget(self.search)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.category = ui.Combo()
        self.category.setMinimumWidth(106)
        self.category.setMaximumWidth(270)
        self.category.currentIndexChanged.connect(self.reset_view)
        controls.addWidget(self.category, 1)
        self.manage = ui.IconButton('more', '重命名或删除当前分类')
        self.manage.setEnabled(False)
        self.manage.clicked.connect(self.manage_folder)
        controls.addWidget(self.manage)
        controls.addWidget(button('新建分类', self.new_folder, icon='folder_plus'))
        controls.addStretch(1)
        self.sort = ui.Combo()
        self.sort.addItems(['最近收藏', '最早收藏', '按标题', '按平台'])
        self.sort.currentIndexChanged.connect(self.reset_view)
        controls.addWidget(self.sort)
        layout.addLayout(controls)
        self.actions = clear_widget()
        actions = QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        self.all_btn = button('全选', self.select_all)
        self.move = button('移至分类', lambda: self.move_menu(self.move, list(self.picked)))
        self.remove = button('取消收藏', self.remove_selected, 'danger')
        actions.addWidget(self.all_btn)
        actions.addStretch(1)
        actions.addWidget(self.move)
        actions.addWidget(self.remove)
        self.actions.hide()
        layout.addWidget(self.actions)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(centered(head, COLUMN, (32, 0, 32, 0)))
        body = clear_widget()
        self.rows = QVBoxLayout(body)
        self.rows.setContentsMargins(0, 0, 0, 24)
        self.rows.setSpacing(4)
        pad = 32 - ui.SCROLL_LANE
        self.scroll = scroll_area(centered(body, COLUMN, (pad, 0, pad, 0)), bar='fluent_center')
        outer.addWidget(self.scroll, 1)

    def request(self, op, **kw):
        def work():
            action = op
            if op == 'toggle':
                action = 'remove' if self.win.favorites.contains(kw['url']) else 'add'
            return action, self.win.favorites.run(dict(op=action, **kw))

        def finish(response):
            op, result = response
            if result.get('error'):
                self.win.notify(result['error'], 'error')
                return
            self.data = result
            if op in ('add', 'remove'):
                for star in self.win.findChildren(FavoriteButton):
                    star.sync()
            if op != 'list':
                self.picked.clear()
                self.picking = False
                self.win.notify({'add': '已收藏，可在收藏夹里分类', 'remove': '已取消收藏', 'clear': '已清理缓存，收藏和分类都在',
                                 'create': '已新建分类', 'delete': '已删除分类，原有收藏移到「未分类」', 'move': '已移至所选分类',
                                 'rename': '已重命名分类', 'retitle': '已重命名收藏'}[op], 'ok')
            if self.win.page == 'favorites':
                self.update_folders()
                self.render()
        # 和解析缓存的载入、清理排在一起。退出时等它写完，不取消还在排队的星标和分类变更。
        self.win._bg(work, finish, '操作收藏夹', pool=self.win._kept_io)

    def update_folders(self):
        self.search_icon.setIcon(icons.icon('search', c('text3')))
        current = self.category.currentData()
        totals = Counter(item['folder'] for item in self.data['items'])
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItem(f'全部 · {len(self.data["items"])}', -1)
        for fid, name in self.folders().items():
            self.category.addItem(f'{name} · {totals[fid]}', fid)
        self.category.setCurrentIndex(max(0, self.category.findData(current)))
        self.category.blockSignals(False)

    def folders(self):
        return {0: '未分类', **{s['id']: s['name'] for s in self.data['folders']}}

    def visible_items(self):
        key, folder = self.search.text().strip().casefold(), self.category.currentData()
        folders = self.folders()
        items = [r for r in self.data['items'] if folder in (None, -1, r['folder']) and
                 (not key or key in folders.get(r['folder'], '').casefold() or any(key in r[k].casefold() for k in ('title', 'uploader', 'platform', 'url')))]
        order = self.sort.currentIndex()
        if order == 1:
            items.reverse()
        elif order > 1:
            items.sort(key=lambda r: r['title' if order == 2 else 'platform'].casefold())
        return items

    def reset_view(self):
        self.picked.clear()
        self.limit = 100
        self.scroll.verticalScrollBar().setValue(0)
        self.render()

    def render(self):
        self.win._clear_layout(self.rows)
        self.manage.setEnabled((self.category.currentData() or 0) > 0)
        self.pick.setText('完成' if self.picking else '多选')
        self.pick.setEnabled(bool(self.data['items']))
        self.actions.setVisible(self.picking)
        self.clear.setEnabled(bool(self.data['bytes']))
        self.matches = self.visible_items()
        self.picked.intersection_update(r['url'] for r in self.matches)
        self.update_count()
        folders = self.folders()
        for row in self.matches[:self.limit]:
            self.rows.addWidget(self.make_row(row, folders))
        if not self.matches:
            message = '还没有收藏。在解析结果旁点星标，就能把链接留在这里。' if not self.data['items'] else (
                '没有匹配的收藏，试试别的关键词。' if self.search.text() else '这个分类还没有收藏。可从「全部」里选择链接移入。')
            self.rows.addSpacing(46)
            hint = label(message, 'meta')
            hint.setWordWrap(True)
            hint.setAlignment(Qt.AlignCenter)
            self.rows.addWidget(hint)
        if len(self.matches) > self.limit:
            self.rows.addWidget(button('显示更多', self.more))
        self.rows.addStretch(1)

    def more(self):
        self.limit += 100
        self.render()

    def open_link(self, url):
        # 进收藏夹之后缓存也可能刚好过期。首页还留着成功的旧卡片时，点标题要再读一次。
        existing = any(r.url == url and r.state == 'ok' and not r.private_pick for r in self.win.rows.values())
        self.win._reparse_url(url, renew=existing and not self.win._parsed.has(url))

    def make_row(self, row, folders):
        url = row['url']
        card = ui.Card(radius=12)
        line = QHBoxLayout(card)
        line.setContentsMargins(12, 8, 10, 8)
        if self.picking:
            box = QCheckBox()
            box.setAccessibleName('选择收藏 ' + row['title'])
            box.setChecked(url in self.picked)
            box.toggled.connect(lambda on: self.select(url, on))
            line.addWidget(box)
        if row['platform']:
            tag = ui.PlatformTag(row['platform'])
            tag.setMaximumWidth(100)
            line.addWidget(tag)
        col = QVBoxLayout()
        col.setSpacing(2)
        title = TitleLink(row['title'], 'rowLabel')
        title.set_full_text(row['title'], row['title'] + '\n' + url + '\n点击解析')
        title.clicked.connect(box.click if self.picking else lambda: self.open_link(url))
        col.addWidget(title)
        meta = (folders.get(row['folder'], '未分类'), row['uploader'], '有缓存' if row['cached'] else '')
        col.addWidget(ElidedLabel('  ·  '.join(x for x in meta if x), 'meta'))
        line.addLayout(col, 1)
        if not self.picking:
            move = ui.IconButton('folder_move', '移至分类')
            move.clicked.connect(lambda: self.move_menu(move, [url]))
            line.addWidget(move)
            line.addWidget(FavoriteButton(self.win, url, row['title'], row['platform'], row['uploader']))
            menu = ui.IconButton('more', '复制链接、重命名、重新解析')
            menu.clicked.connect(lambda: self.item_menu(row, menu.mapToGlobal(QPoint(0, menu.height()))))
            line.addWidget(menu)
            card.setContextMenuPolicy(Qt.CustomContextMenu)
            card.customContextMenuRequested.connect(lambda pos: self.item_menu(row, card.mapToGlobal(pos)))
        return card

    def set_picking(self, on):
        self.picking = on
        self.picked.clear()
        self.render()

    def select(self, url, on):
        (self.picked.add if on else self.picked.discard)(url)
        self.update_count()

    def select_all(self):
        self.picked = set() if len(self.picked) == len(self.matches) else {r['url'] for r in self.matches}
        self.render()

    def update_count(self):
        n, total = len(self.picked), len(self.matches)
        self.count.setText(f'已选择 {n} / {total} 条' if self.picking else
                           f'{total} 条  ·  收藏夹缓存 {core.fmt_size(self.data["bytes"]) if self.data["bytes"] else "0 B"}')
        self.all_btn.setText('取消全选' if n and n == total else '全选')
        self.move.setEnabled(bool(n))
        self.remove.setEnabled(bool(n))

    def remove_selected(self):
        if self.picked and ui.confirm(self.win, f'取消收藏这 {len(self.picked)} 条链接？', '保留下载文件和历史记录。', '取消收藏', danger=True):
            self.request('remove', urls=list(self.picked))

    def clear_cache(self):
        if ui.confirm(self.win, '清理收藏夹缓存？', '只清除收藏的解析缓存，保留链接、分类、首页卡片和已下载的文件。下次打开时会重新解析。', '清理缓存'):
            self.request('clear')

    def new_folder(self, checked=False, urls=()):
        dlg = TextDialog(self.win, '新建分类', placeholder='例如 学习、旅行、音乐')
        if dlg.exec():
            self.request('create', name=dlg.value, urls=urls)

    def manage_folder(self):
        fid = self.category.currentData()
        name = self.folders().get(fid)
        if not fid or not name:
            return

        def rename():
            dlg = TextDialog(self.win, '重命名分类', name)
            if dlg.exec():
                self.request('rename', folder=fid, name=dlg.value)

        def remove():
            if ui.confirm(self.win, '删除分类？', '其中的链接会移到「未分类」，不会取消收藏。', '删除分类', danger=True):
                self.request('delete', folder=fid)
        menu = ui.popup_menu(self.win)
        menu.addAction('重命名分类…', rename)
        menu.addAction('删除分类…', remove)
        menu.exec(self.manage.mapToGlobal(QPoint(0, self.manage.height())))

    def move_menu(self, btn, urls):
        menu = ui.popup_menu(self.win)
        for fid, name in self.folders().items():
            menu.addAction(name.replace('&', '&&'), lambda f=fid: self.request('move', folder=f, urls=urls))
        menu.addSeparator()
        menu.addAction('新建分类…', lambda: self.new_folder(urls=urls))
        menu.exec(btn.mapToGlobal(QPoint(0, btn.height())))

    def item_menu(self, row, pos):
        url = row['url']

        def rename():
            dlg = TextDialog(self.win, '重命名收藏', row['title'])
            if dlg.exec():
                self.request('retitle', url=url, title=dlg.value)

        def copy():
            QGuiApplication.clipboard().setText(url)
            self.win.notify('已复制链接', 'ok')
        menu = ui.popup_menu(self.win)
        menu.addAction('复制链接', copy)
        menu.addAction('重命名收藏…', rename)
        menu.addAction('重新解析', lambda: self.win._reparse_url(url, renew=True))
        menu.exec(pos)
