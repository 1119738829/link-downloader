"""桌面端的图标微动效。只在交互时启动 Qt 动画，静止帧仍走 icons 的位图缓存。"""
import ctypes
import math
import sys

from PySide6.QtCore import QAbstractAnimation, QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QPushButton, QStyle

from . import icons, menu_glyphs, theme


# 使用白名单。加号、应用标志、普通文字、状态提示不参与悬停动画。
SUPPORTED = menu_glyphs.SUPPORTED | {
    'download', 'arrow_up', 'sidebar', 'sliders', 'search', 'clock', 'folder', 'folder_move',
    'trash', 'more', 'scissors', 'pause', 'play', 'play_circle', 'refresh', 'sun', 'check',
    'copy', 'image', 'danmaku', 'subtitles', 'bell', 'star', 'external', 'cloud_up', 'edit',
    'list', 'grid', 'chat', 'record', 'sparkle',
}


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
    if name not in SUPPORTED or not widget.isEnabled() or not widget.isVisible() or widget.visibleRegion().isEmpty():     # 滚动区域外面看不见的也不放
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
    anim.stop()
    anim.name, anim.previous = name, previous
    anim.ms = 330 if previous else 640 if name in ('download', 'more', 'trash') else 580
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


def _wave(t, begin=0., end=1.):
    return math.sin(math.pi * (t - begin) / (end - begin)) ** 2 if begin < t < end else 0.


def _turn(p, angle, x=12., y=12.):
    p.translate(x, y)
    p.rotate(angle)
    p.translate(-x, -y)


def _scale(p, sx, sy, x=12., y=12.):
    p.translate(x, y)
    p.scale(sx, sy)
    p.translate(-x, -y)


def _original(p, name, color, width):
    p.setOpacity(p.opacity() * color.alphaF())
    icons._renderer(name, color.name(), width).render(p, QRectF(0, 0, 24, 24))


def _download(p, t):
    # 箭头先提起、落下。接触时托盘弯曲，随后比箭头晚一点回弹。
    dy = -2.7 * _wave(t, 0, .4) + 4.2 * _wave(t, .23, .8) - 1.1 * _wave(t, .66, 1)
    p.drawLine(QLineF(12, 4.5 + dy, 12, 15 + dy))
    for x in (7.2, 16.8):
        p.drawLine(QLineF(x, 10.5 + dy, 12, 15.3 + dy))
    bend = _wave(t, .32, .83) - .18 * _wave(t, .72, 1)
    y = 19.5 - 5.5 * bend
    tray = QPainterPath(QPointF(5 - 2 * bend, y))
    tray.cubicTo(5.2 - 2 * bend, 19.5 + 5 * bend, 18.8 + 2 * bend, 19.5 + 5 * bend, 19 + 2 * bend, y)
    p.drawPath(tray)


def _trash(p, t):
    p.save()
    _scale(p, 1., 1 - .09 * _wave(t, 0, .34) + .04 * _wave(t, .3, .73), y=20)
    body = QPainterPath(QPointF(6.5, 7))
    body.lineTo(7.3, 18.3)
    body.quadTo(7.4, 20, 9.1, 20)
    body.lineTo(14.9, 20)
    body.quadTo(16.6, 20, 16.7, 18.3)
    body.lineTo(17.5, 7)
    p.drawPath(body)
    for x in (10, 14):
        p.drawLine(QLineF(x, 11, x, 16.5))
    p.restore()
    _turn(p, -24 * _wave(t, .06, .93) - 5 * _wave(t, .23, .54), 5, 7)
    p.drawLine(QLineF(4.5, 7, 19.5, 7))
    lid = QPainterPath(QPointF(9, 7))
    lid.lineTo(9, 5.5)
    lid.quadTo(9, 4, 10.5, 4)
    lid.lineTo(13.5, 4)
    lid.quadTo(15, 4, 15, 5.5)
    lid.lineTo(15, 7)
    p.drawPath(lid)


def _folder(p, t):
    flap = _wave(t, .05, .95) - .1 * _wave(t, .75, 1)
    back = QPainterPath(QPointF(3.5, 18))
    back.lineTo(3.5, 7)
    back.quadTo(3.5, 5.5, 5, 5.5)
    back.lineTo(9, 5.5)
    back.lineTo(11, 7.7)
    back.lineTo(19, 7.7)
    back.quadTo(20.5, 7.7, 20.5, 9.2)
    back.lineTo(20.5, 18)
    back.quadTo(20.5, 19.5, 19, 19.5)
    back.lineTo(5, 19.5)
    back.quadTo(3.5, 19.5, 3.5, 18)
    p.drawPath(back)
    p.setOpacity(p.opacity() * min(1., max(0., flap * 3)))
    y = 9 + 3 * flap
    front = QPainterPath(QPointF(3.7, 18))
    front.lineTo(3.7 + 2 * flap, y)
    front.lineTo(20.5 + 2 * flap, y)
    front.lineTo(20.5, 18)
    p.drawPath(front)


def _draw(p, name, t, color, width, collapsed=False):
    """仅绘制 24×24 图标内部；不缩放按钮或更改布局。"""
    if name in menu_glyphs.SUPPORTED:
        menu_glyphs.paint(p, name, t, color, width)
    elif name == 'download':
        _download(p, t)
    elif name == 'trash':
        _trash(p, t)
    elif name == 'folder':
        _folder(p, t)
    elif name == 'sidebar':
        shift = _wave(t, .08, .84) - .17 * _wave(t, .66, 1)
        x = 9.5 + (5 if collapsed else -4.2) * shift
        p.drawRoundedRect(QRectF(3.5, 4.5, 17, 15), 2.5, 2.5)
        p.drawLine(QLineF(x, 4.5, x, 19.5))
    elif name == 'sliders':
        for i, (x, y, dx) in enumerate(((9, 7, 6), (15, 17, -6))):
            u = t - .09 * i
            x += dx * (_wave(u, .06, .82) - .13 * _wave(u, .67, .91))
            p.drawLine(QLineF(3, y, x - 2.5, y))
            p.drawLine(QLineF(x + 2.5, y, 21, y))
            p.drawEllipse(QPointF(x, y), 2.5, 2.5)
    elif name == 'more':
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        for i, x in enumerate((6, 12, 18)):
            u = t - i * .135
            squash = _wave(u, 0, .21) + _wave(u, .51, .73)
            y = 12 + .8 * squash - 4.6 * _wave(u, .14, .62)
            p.drawEllipse(QPointF(x, y), 1.4 + .35 * squash, 1.4 - .36 * squash)
    elif name == 'scissors':
        angle = 29 * _wave(t, .1, .59) + 23 * _wave(t, .54, .94)
        for sign in (-1, 1):
            p.save()
            _turn(p, sign * angle)
            p.drawEllipse(QPointF(6.5, 12 + sign * 5), 2.5, 2.5)
            p.drawLine(QLineF(8.6, 12 + sign * 3.6, 19.5, 12 - sign * 5.5))
            p.restore()
    elif name == 'pause':
        for i, x in enumerate((9, 15)):
            u = t - i * .14
            p.drawLine(QLineF(x, 6.5 + 7 * _wave(u, 0, .58) - 1.7 * _wave(u, .45, .86), x, 17.5))
    elif name == 'clock':
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawLine(QLineF(12, 12, 15, 14))
        _turn(p, 180 * (1 - math.cos(math.pi * t)) + 18 * _wave(t, .5, 1))
        p.drawLine(QLineF(12, 7.5, 12, 12))
    elif name == 'copy':
        offset = 2.5 * _wave(t)
        p.save()
        # 后一张纸被前景遮挡，随前景移开才逐渐露出。
        visible = QPainterPath()
        visible.addRect(QRectF(0, 0, 24, 24))
        visible.addRoundedRect(QRectF(8.5 + offset, 8.5 + offset, 11, 11), 2, 2)
        p.setClipPath(visible, Qt.IntersectClip)
        p.drawRoundedRect(QRectF(4.5, 4.5, 11, 11), 2, 2)
        p.restore()
        p.drawRoundedRect(QRectF(8.5 + offset, 8.5 + offset, 11, 11), 2, 2)
    elif name == 'arrow_up':
        p.setClipRect(QRectF(0, 0, 24, 24), Qt.IntersectClip)
        if t < .5:
            dy = 2.2 * _wave(t, 0, .32) - 20 * max(0, (t - .22) / .28) ** 2
        else:
            dy = 20 * max(0, (.82 - t) / .32) ** 2 - 1.6 * _wave(t, .72, 1)
        p.translate(0, dy)
        _original(p, name, color, width)
    elif name == 'check':
        p.setClipRect(QRectF(0, 0, 24 * min(1., t * 1.5), 24), Qt.IntersectClip)
        _original(p, name, color, width)
    elif name in ('danmaku', 'subtitles'):
        if name == 'subtitles':
            p.drawRoundedRect(QRectF(3, 5, 18, 14), 2.5, 2.5)
            rows = ((11.5, 7, 13.5, 16, 17), (15, 7, 10.5, 13, 17))
        else:
            rows = ((6.5, 4, 12.5, 15.5, 20), (12, 7.5, 20), (17.5, 4, 10, 13, 17))
        for i, (y, *xs) in enumerate(rows):
            dx = _wave(t, .1 * i, .8 + .1 * i) * (-2.5 if i % 2 else 2)
            for x1, x2 in zip(xs[::2], xs[1::2]):
                p.drawLine(QLineF(x1 + dx, y, x2 + dx, y))
    else:
        _move(p, name, t)
        _original(p, name, color, width)


def _move(p, name, t):
    if name == 'refresh':
        _turn(p, 180 * (1 - math.cos(math.pi * t)) + 18 * _wave(t, .6, 1))
    elif name in ('sun', 'star', 'sparkle'):
        _turn(p, 15 * _wave(t, 0, .7) - 6 * _wave(t, .6, 1))
        k = 1 + .12 * _wave(t)
        _scale(p, k, k)
    elif name == 'bell':
        _turn(p, 18 * math.sin(t * 5 * math.pi) * min(t * 10, 1 - t), y=5)
    elif name == 'search':
        a = _wave(t, 0, .75) - .28 * _wave(t, .62, 1)
        p.translate(-1.1 * a, -.9 * a)
        _scale(p, 1 + .14 * a, 1 + .14 * a)
    elif name in ('external', 'edit'):
        a = 2 * _wave(t)
        p.translate(a, -a)
    elif name in ('play', 'folder_move'):
        p.translate(2.5 * _wave(t, .12, .85) - _wave(t, 0, .3), 0)
    elif name in ('record', 'play_circle', 'grid'):
        k = 1 + .12 * _wave(t, 0, .72) - .04 * _wave(t, .62, 1)
        _scale(p, k, k)
    elif name in ('image', 'list', 'chat', 'cloud_up'):
        p.translate(0, -2.4 * _wave(t, .06, .8) + .6 * _wave(t, .67, 1))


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
            k = 1 - .85 * _wave(t, 0, .84) + .12 * _wave(t, .68, 1)
            _scale(painter, k, k)
            _original(painter, anim.previous if t < .42 else name, color, width)
        else:
            _draw(painter, name, t, color, width, name == 'sidebar' and widget.property('sidebarCollapsed'))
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
