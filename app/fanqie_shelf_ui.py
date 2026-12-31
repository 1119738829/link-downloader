"""番茄书架。书目和缩略图只在内存里使用，选书后交给原来的整本解析流程。"""
import threading
from contextlib import suppress

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

from . import fanqie, icons
from .theme import c
from .ui import Modal, plain_tip
from .ui_kit import button, label


class BookshelfDialog(Modal):
    _loaded = Signal(object, str)
    _cover = Signal(object, int, QImage)

    def __init__(self, parent):
        super().__init__(parent)
        self.settings = parent.settings
        self.selected = []
        self.auto_download = False
        self._books = []
        self._account = ''
        self._requested = set()
        self._pending = 0
        self.setWindowTitle('我的番茄书架')
        self.resize(620, 680)
        self.setMinimumSize(490, 390)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 14)
        box.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label('我的番茄书架', 'sectionTitle'))
        self.total = label('', 'meta')
        top.addWidget(self.total)
        top.addStretch()
        self.action = button('登录番茄小说', self._account_action, 'small')
        top.addWidget(self.action)
        self.refresh = button('刷新', lambda: self._load(True), 'small', '从番茄重新读取书架', 'refresh')
        top.addWidget(self.refresh)
        box.addLayout(top)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索书名或分组…')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        box.addWidget(self.search)
        self.message = label('', 'metaStrong', wrap=True)
        self.message.setAlignment(Qt.AlignCenter)
        box.addWidget(self.message, 1)
        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        self.list.setIconSize(QSize(54, 72))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.itemClicked.connect(self._toggle)
        QShortcut(Qt.Key_Space, self.list, lambda: self._toggle(self.list.currentItem()), context=Qt.WidgetShortcut)
        self._visible = QTimer(self, singleShot=True, interval=80)
        self._visible.timeout.connect(self._covers)
        self.list.verticalScrollBar().valueChanged.connect(lambda: self._visible.start())
        box.addWidget(self.list, 1)
        foot = QHBoxLayout()
        self.count = label('', 'metaStrong')
        foot.addWidget(self.count)
        self.clear = button('清空选择', self._clear, 'small')
        foot.addWidget(self.clear)
        foot.addStretch()
        self.parse = button('加入解析', lambda: self._submit(False), tip='先解析，再逐本选择 TXT 或 EPUB')
        fmt = 'EPUB' if self.settings.novel_epub else 'TXT'
        self.download = button(f'下载 {fmt}', lambda: self._submit(True), 'primary', '按默认小说格式解析并下载')
        foot.addWidget(self.parse)
        foot.addWidget(self.download)
        box.addLayout(foot)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        self._loaded.connect(self._show_books)
        self._cover.connect(self._set_cover)
        self._load(False)

    def _load(self, refresh):
        self._show_books(None, '正在读取番茄书架…', loading=True)

        def work():
            try:
                data, error = fanqie.bookshelf(self.settings, refresh=refresh), ''
            except fanqie.LoginRequired as exc:
                data, error = exc, '请先登录番茄小说，再打开书架'
            except fanqie.FanqieError as exc:
                data, error = exc, str(exc)
            except Exception:
                data, error = None, '未能读取书架，请检查网络后重试'
            with suppress(RuntimeError):
                self._loaded.emit(data, error)
        threading.Thread(target=work, daemon=True).start()

    def _account_action(self):
        from . import login_ui
        win = self.parentWidget()
        if self._verify:
            if login_ui.verify(win, fanqie._SHELF, fanqie._SHELF, host=self):
                self._load(True)
        else:
            self.reject()
            win.login_for_url(fanqie._SHELF, then=win._fanqie_shelf)

    def _show_books(self, data, message, loading=False):
        self._books = []
        self._account = ''
        self._requested.clear()
        self.list.clear()
        self.total.clear()
        self.search.setEnabled(False)
        self.list.hide()
        self.message.show()
        self._count()
        self.message.setText(message)
        self._verify = isinstance(data, fanqie.FanqieError) and data.verify_page == fanqie._SHELF
        self.action.setText('去验证' if self._verify else '登录番茄小说')
        self.action.setVisible(self._verify or isinstance(data, fanqie.LoginRequired))
        self.refresh.setEnabled(not loading)
        self.refresh.setText('重试' if not loading and message else '刷新')
        if not data or isinstance(data, fanqie.FanqieError):
            return
        if not self._current(data['account']):
            self.message.setText('番茄登录已变化，请重新读取书架')
            return
        self._account = data['account']
        self._books = data['books']
        skipped = data['skipped']
        self.total.setText(f'共 {len(self._books)} 本' + (f' · 已跳过 {skipped} 项' if skipped else ''))
        self.total.setToolTip('只列出番茄网页版支持的书籍')
        if not self._books:
            self.message.setText('书架中暂无可在网页版阅读的书')
            return
        self.search.setEnabled(True)
        self.search.setFocus()
        placeholder = QPixmap(self.list.iconSize())
        placeholder.fill(c('subtle'))
        with QPainter(placeholder) as painter:
            painter.drawPixmap(15, 24, icons.pixmap('book', c('text3'), 24))
        icon = QIcon(placeholder)
        for book in self._books:
            text = book['title'] + ('\n' + book['group'] if book['group'] else '')
            item = QListWidgetItem(icon, text, self.list)
            item.setToolTip(plain_tip(text))
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            item.setCheckState(Qt.Unchecked)
        self._filter()

    def _filter(self):
        if not self._books:
            return
        term = self.search.text().strip().casefold()
        found = False
        for i in range(len(self._books)):
            item = self.list.item(i)
            item.setHidden(term not in item.text().casefold())
            found |= not item.isHidden()
        self.list.setVisible(found)
        self.message.setVisible(not found)
        self.message.setText('没有匹配的书，试试其他关键词')
        self.list.scrollToTop()
        self._count()
        self._visible.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._visible.start()

    def _covers(self):
        if not self.list.isVisible() or self._visible.isActive() or self._pending >= 4:
            return
        viewport = self.list.viewport().rect()
        first = self.list.indexAt(viewport.topLeft()).row()
        for i in range(max(first, 0), self.list.count()):
            item = self.list.item(i)
            if item.isHidden() or i in self._requested:
                continue
            rect = self.list.visualItemRect(item)
            if rect.top() > viewport.bottom():
                break
            url = self._books[i]['cover']
            if url and rect.intersects(viewport):
                self._pending += 1
                self._requested.add(i)
                threading.Thread(target=self._fetch, args=(self._books, i, url), daemon=True).start()
                if self._pending >= 4:
                    break

    def _fetch(self, books, index, url):
        image = QImage()
        with suppress(Exception):
            cover = fanqie._image((url,), self.settings)
            if cover:
                image = QImage.fromData(cover[0]).scaled(108, 144, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        with suppress(RuntimeError):
            self._cover.emit(books, index, image)

    def _set_cover(self, books, i, image):
        self._pending -= 1
        if books is self._books and not image.isNull():
            self.list.item(i).setIcon(QIcon(QPixmap.fromImage(image)))
        self._covers()

    def _toggle(self, item):
        if item and not item.isHidden():
            item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)
            self._count()

    def _clear(self):
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.Unchecked)
        self._count()

    def _checked(self):
        return [i for i in range(self.list.count()) if self.list.item(i).checkState() == Qt.Checked]

    def _count(self):
        checked = self._checked()
        hidden = sum(self.list.item(i).isHidden() for i in checked)
        self.count.setText(f'已选 {len(checked)} 本' + (f'（含隐藏的 {hidden} 本）' if hidden else ''))
        for b in (self.clear, self.parse, self.download):
            b.setEnabled(bool(checked))

    @staticmethod
    def _current(account):
        try:
            return bool(account) and fanqie.shelf_current(account)
        except (fanqie.FanqieError, OSError):
            return False

    def _submit(self, download):
        if not self._current(self._account):
            self._show_books(None, '番茄登录已变化，请重新读取书架')
            return
        self.selected = [self._books[i]['url'] for i in self._checked()]
        if self.selected:
            self.auto_download = download
            self.accept()
