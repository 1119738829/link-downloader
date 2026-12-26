"""菜单图标的单次悬停动效，使用 icons.py 的 24×24 坐标和原始线宽。"""
import math

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QPainterPath, QPolygonF

from . import icons


SUPPORTED = frozenset({
    'clipboard', 'file_text', 'magnet', 'qr', 'globe', 'brand_telegram',
    'settings', 'user', 'tv', 'cube', 'help', 'info', 'log_out',
})


def _pulse(t, start=0., end=1.):
    """在指定时间内从 0 升至 1 再回到 0，两端速度为零。"""
    if start < t < end:
        return math.sin(math.pi * (t - start) / (end - start)) ** 2
    return 0.


def _rotate(p, angle):
    p.translate(12, 12)
    p.rotate(angle)
    p.translate(-12, -12)


def _original(p, name, color, width):
    # 使用同一份矢量图，旋转和缩放时避免多次位图采样。
    p.setOpacity(p.opacity() * color.alphaF())
    icons._renderer(name, color.name(), width).render(p, QRectF(0, 0, 24, 24))


def _paper(p, t, clipboard):
    if clipboard:
        # 夹子抬起，纸上的两行字依次落下。
        rise = 1.75 * _pulse(t, 0, .72)
        p.drawRoundedRect(QRectF(5.5, 5, 13, 15.5), 2, 2)
        tab = QPainterPath(QPointF(9, 5))
        tab.lineTo(9, 4.3 - rise)
        tab.arcTo(9, 3.5 - rise, 1.6, 1.6, 180, -90)
        tab.lineTo(14.2, 3.5 - rise)
        tab.arcTo(13.4, 3.5 - rise, 1.6, 1.6, 90, -90)
        tab.lineTo(15, 5)
        p.drawPath(tab)
        for y, x, delay in ((11, 15, .22), (14.5, 13, .08)):
            y += 2.8 * _pulse(t, delay, delay + .78)
            p.drawLine(QLineF(9, y, x, y))
    else:
        page = QPainterPath(QPointF(13.5, 3.5))
        page.lineTo(7.5, 3.5)
        page.arcTo(5.5, 3.5, 4, 4, 90, 90)
        page.lineTo(5.5, 18.5)
        page.arcTo(5.5, 16.5, 4, 4, 180, 90)
        page.lineTo(16.5, 20.5)
        page.arcTo(14.5, 16.5, 4, 4, 270, 90)
        page.lineTo(18.5, 8.5)
        page.closeSubpath()
        page.lineTo(13.5, 8.5)
        page.lineTo(18.5, 8.5)
        p.drawPath(page)
        # 先收短再依次写回，始终留住左侧的起笔位置。
        p.drawLine(QLineF(9, 13, 15 - 5.7 * _pulse(t, 0, .78), 13))
        p.drawLine(QLineF(9, 16.5, 13 - 3.7 * _pulse(t, .18, 1), 16.5))


def _cube(p, t):
    # 绕竖轴转 90°。投影到正面时前棱换边，遮住的后棱不画。
    phase = (1 - math.cos(math.pi * t)) * math.pi / 4
    top = []
    for i in range(4):
        a = phase + i * math.pi / 2
        top.append(QPointF(12 + 7.5 * math.cos(a), 7.5 + 4 * math.sin(a)))
    p.drawPolygon(QPolygonF(top))
    front = int(t < .5)
    right, middle, left = top[front - 1], top[front], top[front + 1]
    down = QPointF(0, 9)
    p.drawPolyline(QPolygonF([right, right + down, middle + down, left + down, left]))
    p.drawLine(middle, middle + down)


def paint(p, name, t, color, width):
    """调用方负责保存和恢复画笔，传入圆头圆角的笔、空画刷与 0～1 进度。"""
    if t <= 0 or t >= 1:
        _original(p, name, color, width)
    elif name in ('clipboard', 'file_text'):
        _paper(p, t, name == 'clipboard')
    elif name == 'magnet':
        # 磁铁先蓄力、再向上吸，轻摆回正。
        p.translate(0, 1.6 * _pulse(t, 0, .4) - 1.35 * _pulse(t, .28, .84))
        _rotate(p, 11 * _pulse(t, 0, .44) - 7 * _pulse(t, .33, .88))
        _original(p, name, color, width)
    elif name == 'qr':
        intensity = min(1., 6 * min(t, 1 - t))
        p.save()
        p.setOpacity(p.opacity() * (1 - .55 * intensity))
        _original(p, name, color, width)
        p.restore()
        p.setOpacity(p.opacity() * intensity)
        y = 3 + 18 * t
        p.drawLine(QLineF(2, y, 22, y))
    elif name == 'globe':
        # 赤道、两极固定，经线绕球面移动。
        shift = 4.5 * _pulse(t, 0, .78) - 1.3 * _pulse(t, .68, 1)
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawLine(QLineF(3.5, 12, 20.5, 12))
        arc = QPainterPath(QPointF(12, 3.5))
        a = .7 * shift
        arc.cubicTo(14.4 + a, 6, 15.4 + shift, 8.8, 15.4 + shift, 12)
        arc.cubicTo(15.4 + shift, 15.2, 14.4 + a, 18, 12, 20.5)
        arc.cubicTo(9.6 + a, 18, 8.6 + shift, 15.2, 8.6 + shift, 12)
        arc.cubicTo(8.6 + shift, 8.8, 9.6 + a, 6, 12, 3.5)
        arc.closeSubpath()
        p.drawPath(arc)
    elif name == 'brand_telegram':
        # 保持圆形外沿不动，在裁剪区内起飞。1.06 与 icons._brand_svg 的留白相同。
        flight = 1.42 * _pulse(t, .2, .93) - .85 * _pulse(t, 0, .38)
        disc = QPainterPath()
        disc.addEllipse(QPointF(12, 12), 12 / 1.06, 12 / 1.06)
        p.setClipPath(disc, Qt.IntersectClip)
        scale = 1.05 + .14 * abs(flight)
        p.translate(12 + flight, 12 - .8 * flight)
        p.rotate(-6 * flight)
        p.scale(scale, scale)
        p.translate(-12, -12)
        _original(p, name, color, width)
    elif name == 'settings':
        _rotate(p, 63 * _pulse(t, 0, .8) - 8 * _pulse(t, .73, 1))
        _original(p, name, color, width)
    elif name == 'user':
        # 头像稍稍探出，肩部滞后跟随。
        tilt = _pulse(t, 0, .84) - .2 * _pulse(t, .74, 1)
        p.drawEllipse(QPointF(12 + 2 * tilt, 8.5 - 1.8 * tilt), 3.5, 3.5)
        p.drawArc(QRectF(5.5, 13 - _pulse(t, .2, 1), 13, 13), 0, 180 * 16)
    elif name == 'tv':
        blink = _pulse(t, .21, .76)
        flick = 1.9 * _pulse(t, 0, .58) - .8 * _pulse(t, .48, 1)
        p.drawRoundedRect(QRectF(3.5, 7, 17, 12.5), 3, 3)
        for side in (-1, 1):
            p.drawLine(QLineF(12 + side, 7, 12 + side * (3.5 + flick), 3.5 + .6 * flick))
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        w, h = width + 2.6 * blink, width + 2 * (1 - blink)
        for x in (9, 15):
            p.drawRoundedRect(QRectF(x - w / 2, 13 - h / 2, w, h), width / 2, width / 2)
    elif name == 'cube':
        _cube(p, t)
    elif name == 'help':
        _rotate(p, -27 * _pulse(t, 0, .7) + 12 * _pulse(t, .55, 1))
        _original(p, name, color, width)
    elif name == 'info':
        press = _pulse(t, 0, .38) + .5 * _pulse(t, .67, 1)
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawLine(QLineF(12, 11 + 2 * press, 12, 16.5))
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(12, 7.8 + 2.6 * press - 1.9 * _pulse(t, .24, .79)), .9, .9)
    elif name == 'log_out':
        door = QPainterPath(QPointF(9.5, 20))
        door.lineTo(6, 20)
        door.arcTo(4, 16, 4, 4, 270, -90)
        door.lineTo(4, 6)
        door.arcTo(4, 4, 4, 4, 180, -90)
        door.lineTo(9.5, 4)
        p.drawPath(door)
        p.translate(2.8 * _pulse(t, .24, .91) - 1.9 * _pulse(t, 0, .4), 0)
        p.drawPolyline(QPolygonF([QPointF(15.5, 16.5), QPointF(20, 12), QPointF(15.5, 7.5)]))
        p.drawLine(QLineF(20, 12, 9.5, 12))
