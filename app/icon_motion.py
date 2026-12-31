"""桌面端的图标微动效。只在交互时启动 Qt 动画，静止帧仍走 icons 的位图缓存。"""
import ctypes
import sys

from PySide6.QtCore import QAbstractAnimation, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QPushButton, QStyle

from . import common_glyphs, icons, menu_glyphs, section_glyphs, theme
from .glyph_kit import GLYPHS, Pen, bump

del common_glyphs, section_glyphs  # 导入时 @glyph 已把画法登记到 GLYPHS。


# 登记过的才动。加号、普通文字、状态提示不参与悬停动画。
MS = {name: ms for name, (_, ms) in GLYPHS.items()} | dict.fromkeys(menu_glyphs.SUPPORTED, 580)
SUPPORTED = frozenset(MS)
SPARK, SPARK_MS = 'spark', 2700         # 应用标志，画法在 ui.Spark


def enabled():
    """跟随 Windows 辅助功能里的「动画效果」。只在触发时查询，不在绘制时访问系统。"""
    if sys.platform == 'win32':
        on = ctypes.c_int()
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0):  # SPI_GETCLIENTAREAANIMATION
            return bool(on.value)
    return True


class _Pulse(QAbstractAnimation):
    """按需绑定在控件上；同一控件至多一个短动画，由 Qt 统一计时。"""
    ms = 600
    name = previous = None

    def duration(self):
        return self.ms

    def updateCurrentTime(self, _time):
        w = self.parent()
        if isinstance(w, QMenu):
            action = w.activeAction()
            if action is not None:
                w.update(w.actionGeometry(action))
        elif w is not None:
            w.update()


def start(widget, name, previous=None):
    if (name not in SUPPORTED and name != SPARK) or not widget.isEnabled() or not widget.isVisible() or widget.visibleRegion().isEmpty():     # 滚动区域外面看不见的也不放
        return
    # 设置里既有导航项，也有普通按钮和弹出菜单。由面板统一指定图标静止。
    parent = widget
    while parent is not None:
        if parent.property('staticIcons'):
            return
        parent = parent.parentWidget()
    if not enabled():
        return
    anim = getattr(widget, '_glyph_motion', None)
    if anim is None:
        anim = widget._glyph_motion = _Pulse(widget)
    elif not previous and _playing(widget, name):
        return              # 正在放同一个：让它放完，指针来回蹭不会一顿一顿地重来
    anim.stop()
    anim.name, anim.previous = name, previous
    anim.ms = 330 if previous else MS.get(name, SPARK_MS)
    anim.start()


def stop(widget):
    anim = getattr(widget, '_glyph_motion', None)
    if anim and anim.state() == QAbstractAnimation.Running:
        anim.stop()
        widget.update()


def _playing(widget, name):
    anim = getattr(widget, '_glyph_motion', None)
    if anim and anim.name == name and anim.state() == QAbstractAnimation.Running and widget.isEnabled():
        return anim


def draw(p, name, t, color, width, collapsed=False):
    """画动效的一帧，只画 24×24 图标里面；不缩放按钮或更改布局。"""
    if name in GLYPHS:
        GLYPHS[name][0](Pen(p, name, t, color, width, collapsed))
    else:
        menu_glyphs.paint(p, name, t, color, width)


def progress(widget, name):
    """正在放这个动效时是 0～1，没在放是 None。"""
    anim = _playing(widget, name)
    return anim.currentTime() / anim.duration() if anim else None


def paint(widget, painter, name, rect, color, width=1.75):
    anim = _playing(widget, name)
    if not anim:
        icons.paint(painter, name, rect, color, width)
        return
    t = anim.currentTime() / anim.duration()
    painter.save()
    try:
        painter.setRenderHint(QPainter.Antialiasing)
        rect = icons.aligned(rect, painter.device().devicePixelRatioF())
        painter.translate(rect.topLeft())
        painter.scale(rect.width() / 24, rect.height() / 24)
        painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        if anim.previous:
            # 暂停和继续切换时收拢成一点再展开，避免切换任务状态时整行闪动。
            g = Pen(painter, anim.previous if t < .42 else name, t, color, width)
            g.scale(1 - .85 * bump(t, 0, .84) + .12 * bump(t, .68, 1))
            g.original()
        else:
            draw(painter, name, t, color, width, name == 'sidebar' and widget.property('sidebarCollapsed'))
    finally:
        painter.restore()


def _style_icon(widget, option, spec, *, active=True):
    """只替换这一帧的 QStyleOption 图像，不改 QAction 的图标、快捷键或尺寸。"""
    if not spec:
        return
    name, color, size = spec
    dpr = widget.devicePixelRatioF()
    width = 1.75
    if isinstance(widget, QMenu):
        size = widget.style().pixelMetric(QStyle.PM_SmallIconSize, option, widget)
        width = 1.62
        if color == theme.c('text2'):
            color = theme.c('text')
    else:
        size = option.iconSize.width() or size
    # 用控件所在屏幕的实际像素直接栅格化。静止与动画使用相同的尺寸、颜色与线宽。
    if not active or not _playing(widget, name):
        option.icon = QIcon(icons.pixmap(name, color, size, dpr, width))
        return
    n = icons.pixels(size, dpr)
    pm = QPixmap(n, n)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    with QPainter(pm) as p:
        paint(widget, p, name, QRectF(0, 0, n / dpr, n / dpr), color, width)
    option.icon = QIcon(pm)


class MotionButton(QPushButton):
    """保留原生按钮的文字、焦点、布局和样式表。"""
    _spec = None

    def setIcon(self, icon):
        old = self._spec
        self._spec = getattr(icon, '_glyph', None)
        super().setIcon(icon)
        if self._spec and self._spec[0] == 'check' and old and old[0] != 'check':
            start(self, 'check')

    def enterEvent(self, event):
        super().enterEvent(event)
        if self._spec and self._spec[0] != 'check':
            start(self, self._spec[0])

    def initStyleOption(self, option):
        super().initStyleOption(option)
        _style_icon(self, option, self._spec)


class MotionMenu(QMenu):
    """每次只动当前菜单项，禁用项和不带图标的文字行不参与。"""
    _current = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hovered.connect(self._hover)
        self.aboutToHide.connect(self._reset)

    def addAction(self, *args, **kwargs):
        action = super().addAction(*args, **kwargs)
        spec = getattr(args[0], '_glyph', None) if args else None
        if spec:
            action.setProperty('_glyph', spec)
        return action

    def addMenu(self, *args):
        """addMenu(图标, 文字) 建出来的子菜单，自己那一行和里面的每一项也一样会动。"""
        if len(args) != 2:
            return super().addMenu(*args)
        icon, title = args
        sub = MotionMenu(self)
        sub.setTitle(title)
        sub.setIcon(icon)
        action = super().addMenu(sub)
        if spec := getattr(icon, '_glyph', None):
            action.setProperty('_glyph', spec)
        return sub

    def _reset(self):
        self._current = None
        stop(self)

    def _hover(self, action):
        if action is self._current:
            return
        self._reset()
        spec = action.property('_glyph')
        if spec and spec[0] != 'check' and action.isEnabled() and not action.isSeparator():
            self._current = action
            start(self, spec[0])

    def leaveEvent(self, event):
        self._reset()
        super().leaveEvent(event)

    def initStyleOption(self, option, action):
        super().initStyleOption(option, action)
        active = action is self._current and bool(option.state & QStyle.State_Selected)
        _style_icon(self, option, action.property('_glyph'), active=active)
