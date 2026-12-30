"""侧栏最近下载的缩略图与详情。只有点「重新解析」时才把链接交回解析页。"""
import logging
import os

import shiboken6
from PySide6.QtCore import QBuffer, QIODevice, QObject, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QGridLayout, QHBoxLayout

from . import details, library_ui, ui
from .fmt import fmt_ago
from .task_files import group_folders
from .ui_kit import button, label, set_btn_icon
from .widgets import CoverView, ElidedLabel, compose_thumb, cover_url, save_cover_bytes


class _Artwork(QObject):
    """每行只在首次画到屏幕上时读取一次。详情复用缩略图的加载结果，原图只在保存时再读。"""
    ready = Signal(object)

    def __init__(self, win, rec):
        super().__init__()
        self.win, self.rec = win, rec
        self.meta = rec.get('recent_meta') or {}
        self.url = cover_url({'thumbnail': self.meta.get('thumb')})
        self.pm = None
        self.started = self.finished = False

    def load(self):
        if self.started or getattr(self.win, '_shutting_down', False):
            return
        self.started = True
        if self.win.library_covers is None:
            self.win.library_covers = library_ui.LibraryCovers(self.win.thumbs, self.win)
        covers = self.win.library_covers
        # 复用视频库的线程池，不堵住历史查询，也不为侧栏另开常驻线程。
        covers.pool.submit(self._read, covers)

    def _read(self, covers):
        image = None
        try:
            data = covers.thumbs.raw_data(self.url) if self.url else None
            raw = QImage.fromData(data) if data else QImage()
            if raw.isNull():
                image = covers.read_image(covers.key(self.rec), self.rec, {'dur': self.meta.get('dur')})
            else:
                image = compose_thumb(raw, library_ui.COVER_W, library_ui.COVER_H)
        except Exception as exc:  # noqa: BLE001 - 一个坏封面不影响其它记录
            logging.getLogger(__name__).info('读取最近下载封面失败：%s', type(exc).__name__)
        if not getattr(self.win, '_shutting_down', False):
            self.win.bridge.ui_call.emit(lambda: self._show(image))

    def _show(self, image):
        self.finished = True
        if image is not None:
            self.pm = QPixmap.fromImage(image)
        self.ready.emit(self.pm)

    def save(self):
        title, target = (self.rec['title'] or '')[:80], self.win.settings.download_dir
        groups = group_folders(self.rec.get('platform'), self.rec.get('uploader'), self.win.settings.subfolder)
        fallback = self.pm.toImage()

        def work():
            try:
                data = self.win.thumbs.raw_data(self.url) if self.url else None
                if not data or QImage.fromData(data).isNull():
                    buf = QBuffer()
                    buf.open(QIODevice.WriteOnly)
                    if not fallback.save(buf, 'JPG', 95):
                        raise OSError('封面图片转换失败')
                    data = bytes(buf.data())
                return save_cover_bytes(data, target, title, groups), ''
            except OSError as exc:
                return '', str(exc)

        def done(result):
            path, error = result
            if path:
                self.win._cover_saved(path)
            else:
                self.win.notify(f'保存封面失败：{error}', 'error')
        self.win._bg(work, done, '保存封面')


class RecentItem(ui.NavItem):
    """窄侧栏给标题让出空间，收起和恢复不重复读取图片。"""

    def __init__(self, win, rec):
        super().__init__(rec['title'] or rec['url'], height=36, font_px=13)
        self.art = _Artwork(win, rec)
        self.thumb = CoverView(38, 22, radius=5, parent=self)
        self.thumb.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.thumb.set_placeholder(ui.px_metrics(10).elidedText(rec.get('platform') or '—', Qt.ElideRight, 34))
        self.thumb.move(10, (self.height() - self.thumb.height()) // 2)
        self.art.ready.connect(self.thumb.set_pixmap)
        self.clicked.connect(self._details)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = self.art.win.sidebar.width() >= 240
        self.leading_offset = self.thumb.width() + 10 if wide else 0
        self.thumb.setVisible(wide)

    def paintEvent(self, event):
        if not self.thumb.isHidden():
            self.art.load()
        super().paintEvent(event)

    def _details(self):
        _show_recent(self.art)


def _show_recent(art):
    win, rec, meta = art.win, art.rec, art.meta
    dlg = ui.Dialog(win.central, '详细信息', width=468)
    close = ui.IconButton('x', '关闭', size=28, icon_size=16)
    close.clicked.connect(dlg.close_panel)
    dlg.head.addWidget(close)

    cover = CoverView(416, 234, radius=12)
    cover.set_placeholder('正在读取封面…')
    save = button('保存封面', lambda: dlg.finish('save'), icon='download', icon_role='on_accent')
    save.setStyleSheet('QPushButton { color: white; background: rgba(23,23,22,185); border: 1px solid rgba(255,255,255,40);'
                       ' border-radius: 8px; padding: 5px 10px; } QPushButton:hover { background: rgba(23,23,22,235); }')
    save.hide()
    overlay = QHBoxLayout(cover)
    overlay.setContentsMargins(10, 10, 10, 10)
    overlay.addWidget(save, 0, Qt.AlignRight | Qt.AlignBottom)
    dlg.body.addWidget(cover)
    dlg.body.addSpacing(2)
    dlg.body.addWidget(ElidedLabel(rec['title'] or rec['url'], 'dialogTitle'))
    source = QHBoxLayout()
    source.addWidget(ui.PlatformTag(rec['platform']))
    author = meta.get('author') or rec.get('uploader')
    source.addWidget(ElidedLabel('  ·  '.join(filter(None, [author, fmt_ago(rec['ts'])])), 'meta'), 1)
    dlg.body.addLayout(source)
    dlg.body.addWidget(ui.HLine())
    fields = QGridLayout()
    fields.setVerticalSpacing(3)
    fields.setHorizontalSpacing(10)
    values = []
    for i, name in enumerate(('图片' if rec.get('count') else '时长', '清晰度', '编码', '大小')):
        fields.setColumnStretch(i, 1)
        fields.addWidget(label(name, 'meta'), 0, i)
        values.append(ElidedLabel('', 'rowLabel'))
        fields.addWidget(values[-1], 1, i)
    dlg.body.addLayout(fields)
    missing = label('文件已不在原位置，可以重新解析后下载。', 'metaError')
    missing.hide()
    dlg.body.addWidget(missing)

    retry = dlg.add_button('重新解析', 'retry')
    retry.setEnabled(bool(rec.get('url')))
    set_btn_icon(retry, 'refresh', 'text2')
    launch = dlg.add_button('打开', 'open', 'primary')
    set_btn_icon(launch, 'play', 'on_primary')
    launch.setEnabled(False)
    # 去掉普通确认框左侧的弹性空白，让两个操作等宽铺开。
    dlg.bar.setStretch(1, 0)
    dlg.bar.setStretchFactor(retry, 1)
    dlg.bar.setStretchFactor(launch, 1)

    def fill(media):
        if not shiboken6.isValid(dlg):
            return
        info = {name: text for name, text, _kind in details.rows(rec, meta, media)}
        for widget, value in zip(values, (info.get('图片') or info.get('时长'), info.get('下载的是'),
                                         info.get('画面编码') or info.get('声音编码'), info.get('大小'))):
            short, mark, more = (value or '—').partition('（')       # 只下了一段的：「0:30（完整视频 10:00）」，这一格窄，先写这个文件自己的
            widget.set_full_text(short, extra=mark + more)

    def loaded(pm):
        if pm is not None:
            cover.set_pixmap(pm)
            cover.setCursor(Qt.ArrowCursor)
            save.show()
        else:
            cover.set_placeholder('暂无封面')
            cover.setFixedHeight(84)
            if dlg.isVisible():
                dlg.panel.layout().activate()
                dlg._layout()

    def checked(exists):
        if not shiboken6.isValid(dlg):
            return
        launch.setEnabled(exists)
        if not exists:
            missing.show()
            dlg.panel.layout().activate()
            dlg._layout()
        elif not rec.get('count'):          # 下载时记下来的是整个视频的，只下了一段、转过格式的要看文件自己
            win._bg(lambda: library_ui.probe(rec['filepath']), fill, '读取视频信息')

    fill({})
    if art.finished:
        loaded(art.pm)
    else:
        art.ready.connect(loaded)
        dlg.closed.connect(lambda: art.ready.disconnect(loaded))
        art.load()
    win._bg(lambda: bool(rec['filepath']) and os.path.exists(rec['filepath']), checked, '检查下载文件')
    action = dlg.exec()
    if action == 'open':
        win._open_recent(rec)
    elif action == 'retry':
        win._reparse_url(rec['url'], renew=True)
    elif action == 'save':
        art.save()
