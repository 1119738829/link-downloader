"""图标动效的画法工具：节奏曲线，加一支在 24×24 坐标里画图标零件的笔。

每个动效是一个函数 fn(g)，用 @glyph('名字', 毫秒) 登记。g.t 从 0 走到 1，两头都必须正好是静止的样子，
否则开始和结束会跳一下（tools/test_icon_motion.py 逐个核对）。
零件直接取自 icons.py 里的原图，改了原图动效跟着变，不用两边各画一遍。
"""
import contextlib
import math
import re

from PySide6.QtCore import QByteArray, QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtSvg import QSvgRenderer

from . import icons

GLYPHS = {}         # 名字 -> (函数, 毫秒)
BOX = QRectF(0, 0, 24, 24)
_parts, _renderers = {}, {}


def glyph(name, ms):
    def add(fn):
        GLYPHS[name] = fn, ms
        return fn
    return add


# ---------------------------------------------------------------- 节奏
def _u(t, a, b):
    return min(1., max(0., (t - a) / (b - a)))


def bump(t, a=0., b=1.):
    """从 0 升到 1 再回到 0，两端速度为零。"""
    return math.sin(math.pi * _u(t, a, b)) ** 2


def ease(t, a=0., b=1.):
    """0 → 1，慢进慢出。"""
    return .5 - .5 * math.cos(math.pi * _u(t, a, b))


def back(t, a=0., b=1., s=1.7):
    """0 → 1，冲过头一点再回来。s 越大冲得越多。"""
    u = _u(t, a, b) - 1
    return 1 + (s + 1) * u ** 3 + s * u ** 2


def ring(t, a=0., n=2, b=1.):
    """晃 n 个来回，越晃越小，最后停在 0。"""
    u = _u(t, a, b)
    return math.sin(2 * math.pi * n * u) * (1 - u) ** 2


# ---------------------------------------------------------------- 零件
def parts(name):
    """把 icons.BODIES 里的一个图标拆成零件：每个圆、方框算一个，路径按大写 M 再拆成一笔一笔。"""
    if name not in _parts:
        out = []
        for el in re.findall(r'<[^>]+/>', icons.BODIES[name]):
            d = re.search(r' d="([^"]+)"', el)
            pieces = re.findall(r'(?:^m|M)[^M]+', d[1]) if d else []
            out += [el.replace(d[1], piece) for piece in pieces] if len(pieces) > 1 else [el]
        _parts[name] = out
    return _parts[name]


class Pen:
    """画图标的一帧。直接画的线用 p，原图零件用 part()。"""

    def __init__(self, p, name, t, color, width, collapsed=False):
        self.p, self.name, self.t, self.color, self.width, self.collapsed = p, name, t, QColor(color), width, collapsed

    @contextlib.contextmanager
    def keep(self):
        self.p.save()
        try:
            yield self
        finally:
            self.p.restore()

    def turn(self, angle, x=12., y=12.):
        self.p.translate(x, y)
        self.p.rotate(angle)
        self.p.translate(-x, -y)

    def scale(self, sx, sy=None, x=12., y=12.):
        self.p.translate(x, y)
        self.p.scale(sx, sx if sy is None else sy)
        self.p.translate(-x, -y)

    def move(self, dx, dy=0.):
        self.p.translate(dx, dy)

    def fade(self, k):
        self.p.setOpacity(self.p.opacity() * min(1., max(0., k)))

    def clip(self, x, y, w, h):
        self.p.setClipRect(QRectF(x, y, w, h), Qt.IntersectClip)

    def original(self):
        """整个原图。平台标志也走这里。"""
        with self.keep():
            self.fade(self.color.alphaF())
            icons._renderer(self.name, self.color.name(), self.width).render(self.p, BOX)

    def part(self, *index, name=None):
        """原图里的第几个零件，可以一次画几个。"""
        every = parts(name or self.name)
        self.svg(''.join(every[i] for i in index))

    def svg(self, body):
        key = body, self.color.name(), self.width
        r = _renderers.get(key)
        if r is None:
            if len(_renderers) > 800:           # 换了很多次主题：清掉重来
                _renderers.clear()
            text = icons._SVG.format(c=key[1], w=self.width, body=body.replace('{c}', key[1]))
            r = _renderers[key] = QSvgRenderer(QByteArray(text.encode()))
        with self.keep():
            self.fade(self.color.alphaF())
            r.render(self.p, BOX)

    def tint(self, body, k):
        """给一条路径里面淡淡填上颜色，k 是深浅。"""
        if k > .01:
            with self.keep():
                self.fade(k)
                self.svg(body.replace('<path ', '<path fill="{c}" stroke="none" ', 1))

    def line(self, x1, y1, x2, y2):
        self.p.drawLine(QLineF(x1, y1, x2, y2))

    def poly(self, *xy):
        self.p.drawPolyline([QPointF(x, y) for x, y in xy])

    def circle(self, x, y, r, ry=None):
        self.p.drawEllipse(QPointF(x, y), r, r if ry is None else ry)

    def dot(self, x, y, r, ry=None, k=1.):
        """实心圆点"""
        if k <= 0 or r <= 0:
            return
        with self.keep():
            self.fade(k)
            self.p.setPen(Qt.NoPen)
            self.p.setBrush(self.color)
            self.circle(x, y, r, ry)

    def spark(self, x, y, angle, r1, r2, k=1.):
        """从 (x, y) 往 angle 方向，离中心 r1 到 r2 的一小道光"""
        if k <= .02 or r2 <= r1:
            return
        a = math.radians(angle)
        with self.keep():
            self.fade(k)
            pen = self.p.pen()
            pen.setWidthF(self.width * .8)
            self.p.setPen(pen)
            self.line(x + r1 * math.cos(a), y + r1 * math.sin(a), x + r2 * math.cos(a), y + r2 * math.sin(a))

    def hop(self, height, squash, foot, t0=0., t1=1.):
        """蹲一下、跳起来、落地压扁再弹回来。整个图标跟着走，foot 是脚底的 y。"""
        t = _u(self.t, t0, t1)
        low = bump(t, 0, .3) + bump(t, .62, .94)
        up = bump(t, .16, .74)
        self.move(0, -height * up)
        self.scale(1 + squash * .6 * low - squash * .3 * up, 1 - squash * low + squash * .4 * up, 12, foot)
