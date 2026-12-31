"""按钮、侧栏和菜单里常用图标的悬停动效。每个都照图标自己的意思来动，画法说明见 glyph_kit.py。"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainterPath

from .glyph_kit import back, bump, ease, glyph, parts, ring


@glyph('download', 640)
def download(g):
    # 箭头先提起、落下。接触时托盘弯曲，随后比箭头晚一点回弹。
    t = g.t
    dy = -2.7 * bump(t, 0, .4) + 4.2 * bump(t, .23, .8) - 1.1 * bump(t, .66, 1)
    g.line(12, 4.5 + dy, 12, 15 + dy)
    for x in (7.2, 16.8):
        g.line(x, 10.5 + dy, 12, 15.3 + dy)
    bend = bump(t, .32, .83) - .18 * bump(t, .72, 1)
    y = 19.5 - 5.5 * bend
    tray = QPainterPath(QPointF(5 - 2 * bend, y))
    tray.cubicTo(5.2 - 2 * bend, 19.5 + 5 * bend, 18.8 + 2 * bend, 19.5 + 5 * bend, 19 + 2 * bend, y)
    g.p.drawPath(tray)


@glyph('star', 860)
@glyph('star_filled', 860)
def star(g):
    # 蹲下、跳起来转过一个角（五角星转 72° 正好和原来重合），落地时溅出几点光。
    t = g.t
    with g.keep():
        g.hop(2.3, .15, 19.4, 0, .8)
        g.turn(72 * ease(t, .1, .56) if t < .56 else 9 * ring(t, .56, 1), 12, 12.2)       # 转完换回正的，免得收尾差一丝
        if g.name == 'star':
            g.tint(parts('star')[0], .3 * bump(t, .22, 1))
        g.part(0)
    for angle in (-126, -54, 18, 162):
        far = 8.2 + 2.6 * ease(t, .5, .92)
        g.spark(12, 12.2, angle, far, far + 1.6 * bump(t, .46, .98), bump(t, .46, .98))


@glyph('image', 980)
def image(g):
    # 封面里的小风景：太阳落到山后面，山头拱一下，太阳再蹦出来，亮一下。
    t = g.t
    g.part(0)
    peak = 10.7 - 1.6 * bump(t, .2, .52) + .6 * bump(t, .46, .78)
    ridge = [(20.5, 15.5), (15.7, peak), (5.5, 19.5)]
    sky = QPainterPath(QPointF(3.5, 4.5))
    for x, y in ((20.5, 4.5), *ridge, (3.5, 19.5)):
        sky.lineTo(x, y)
    set_ = ease(t, .02, .32) - back(t, .34, .7, 2.4)
    x, y = 9 + 2 * set_, 10 + 8.4 * set_
    with g.keep():
        g.p.setClipPath(sky, Qt.IntersectClip)
        k = bump(t, .48, 1)
        g.circle(x, y, 1.7 + .6 * k)
        g.dot(x, y, 1.7 + .6 * k, k=1.4 * k)          # 只亮不画光芒：按钮上才 16 像素，画了糊成一团
    g.poly(*ridge)


@glyph('search', 880)
def search(g):
    # 拿着放大镜绕一小圈找东西，找到时镜片上闪一道光。
    t = g.t
    a = 2 * math.pi * ease(t, .02, .74)
    g.move(1.5 * math.sin(a), -1.4 * (1 - math.cos(a)))
    g.turn(-11 * bump(t, .04, .6) + 5 * bump(t, .5, .86), 11, 11)
    g.original()
    with g.keep():
        g.fade(bump(t, .52, 1))
        g.p.drawArc(QRectF(7.6, 7.6, 6.8, 6.8), int((190 - 80 * ease(t, .52, .96)) * 16), -52 * 16)


@glyph('clock', 900)
def clock(g):
    # 历史记录：指针往回拨一整圈，停住时钟身跟着晃两下。
    t = g.t
    g.turn(7 * ring(t, .6, 1.5))
    g.part(0)
    with g.keep():
        g.turn(-75 * bump(t, .02, .84))
        g.line(12, 12, 15, 14)
    g.turn(-360 * back(t, .02, .72, .9))
    g.line(12, 7.5, 12, 12)


@glyph('folder', 860)
def folder(g):
    # 憋一口气，从里面弹出一张小纸片，再收回去。
    t = g.t
    low = bump(t, 0, .26) + .6 * bump(t, .82, 1)
    g.scale(1 + .05 * low, 1 - .11 * low + .05 * bump(t, .2, .5), 12, 19.5)
    h = 4.5 * (back(t, .16, .46, 2.2) - ease(t, .64, .92))
    if h > .3:
        with g.keep():
            g.clip(0, -2, 24, 9.7 - g.width / 2)
            g.p.drawRoundedRect(QRectF(12.4, 7.7 - h, 5.6, 9), 1.1, 1.1)
            with g.keep():
                g.fade((h - 2.6) / 1.4)
                g.line(14.5, 9.8 - h, 15.9, 9.8 - h)
    g.part(0)


@glyph('folder_move', 780)
def folder_move(g):
    # 箭头从右边钻出去、又从左边钻进来，文件夹被带得往前一倾。
    t = g.t
    g.move(-.7 * bump(t, 0, .3) + 1.1 * bump(t, .22, .8))
    g.part(0)
    g.clip(4.5, 8.6, 15, 10)
    off = 13 * back(t, .06, .84, .9)
    for dx in (off, off - 13):
        with g.keep():
            g.move(dx)
            g.part(1, 2)


@glyph('trash', 920)
def trash(g):
    # 盖子掀开，一个小纸团从旁边飞进来，盖子合上，桶满意地鼓一下。
    t = g.t
    u = min(1., max(0., (t - .12) / .42))
    g.dot(22.5 - 10 * u, 4.5 - 4 * u + 12.5 * u * u, 1.3, k=min(1, 7 * u, 4.5 * (1 - u)))
    gulp = bump(t, .5, .74)
    with g.keep():
        g.scale(1 + .08 * gulp, 1 - .09 * gulp + .05 * bump(t, .7, .92), 12, 20)
        g.part(1, 2, 3)
    g.move(0, .9 * gulp)
    g.turn(-20 * (back(t, 0, .24, 1.4) - ease(t, .48, .62)) - 7 * bump(t, .62, .84), 5, 7)
    g.part(0, 4)


@glyph('more', 720)
def more(g):
    # 第一个点从另外两个头上跳过去排到队尾，后面的往前挪一格。
    t = g.t
    e = ease(t, .06, .66)
    land = bump(t, .6, .92)
    for x, y, k in ((6 + 12 * e, 12 - 6 * math.sin(math.pi * e), land),
                    (12 - 6 * back(t, .16, .7), 12, 0), (18 - 6 * back(t, .26, .82), 12, 0)):
        g.dot(x, y + .6 * k, 1.4 + .4 * k, 1.4 - .45 * k)


@glyph('scissors', 800)
def scissors(g):
    # 往前剪两下，每合一次崩出两粒纸屑。
    t = g.t
    g.move(-1 * bump(t, 0, .3) + .9 * bump(t, .22, .96))
    angle = 30 * bump(t, .06, .5) + 27 * bump(t, .44, .9)
    for i, sign in enumerate((-1, 1)):
        with g.keep():
            g.turn(sign * angle)
            g.part(i)
            g.part(2 + i)
        for start in (.28, .67):
            u = (t - start) / .3
            if 0 < u < 1:
                g.dot(19.6 + 2.4 * u, 12 + sign * (.8 + 4.6 * u), .85, k=math.sin(math.pi * u))


@glyph('pause', 760)
def pause(g):
    # 两根竖条像音量条一样，你高我低跳两下。
    s = math.sin(4 * math.pi * g.t) * math.sin(math.pi * g.t)
    for x, k in ((9, s), (15, -s)):
        half = 5.5 - (3.1 if k > 0 else 1.4) * k
        g.line(x, 12 - half, x, 12 + half)


@glyph('play', 700)
def play(g):
    # 往后一缩，嗖地冲出去，身后带两道风。
    t = g.t
    rush = bump(t, .22, .84)
    for y, k in ((9.4, 1.), (14.6, .7)):
        with g.keep():
            g.fade(rush)
            g.line(6.4 - 3.6 * k * rush, y, 6.4, y)
    g.move(-1.7 * bump(t, 0, .34) + 2.6 * rush)
    g.scale(1 - .1 * bump(t, 0, .32) + .1 * rush, 1 + .06 * bump(t, 0, .32) - .06 * rush)
    g.original()


@glyph('play_circle', 780)
def play_circle(g):
    # 三角从右边滚出圆圈，又从左边滚回来。
    t = g.t
    g.scale(1 - .06 * bump(t, 0, .3) + .07 * bump(t, .5, .95))
    g.part(0)
    hole = QPainterPath()
    hole.addEllipse(QPointF(12, 12), 7.7, 7.7)
    g.p.setClipPath(hole, Qt.IntersectClip)
    off = 14 * back(t, .06, .86, 1.2)
    for dx in (off, off - 14):
        with g.keep():
            g.move(dx)
            g.part(1)


@glyph('record', 840)
def record(g):
    # 红点怦怦两下心跳，荡出一圈波纹。
    t = g.t
    g.part(0)
    u = (t - .22) / .6
    if 0 < u < 1:
        with g.keep():
            g.fade(.8 * math.sin(math.pi * u))
            g.circle(12, 12, 3.6 + 4.9 * u)
    g.dot(12, 12, 3.6 * (1 - .3 * bump(t, 0, .26) + .24 * bump(t, .2, .46) - .16 * bump(t, .42, .62) + .14 * bump(t, .58, .92)))


@glyph('refresh', 820)
def refresh(g):
    # 先往回拧一点上弦，松手转一整圈，冲过头再回正。
    t = g.t
    g.turn(-26 * bump(t, 0, .36) + 360 * back(t, .14, .9, 1.1))
    g.original()


@glyph('sun', 900)
def sun(g):
    # 光芒收一下，转过一格，再一根接一根亮出去。
    t = g.t
    g.circle(12, 12, 3.8 * (1 - .26 * bump(t, 0, .4) + .12 * bump(t, .34, .8)))
    g.turn(45 * back(t, .04, .8, 1.5))
    for i in range(8):
        a = math.pi / 4 * i
        far = 9.03 - 1.5 * bump(t, 0, .34) + 1.9 * bump(t, .24 + .045 * i, .6 + .055 * i)
        g.line(12 + 7.2 * math.cos(a), 12 + 7.2 * math.sin(a), 12 + far * math.cos(a), 12 + far * math.sin(a))


@glyph('check', 480)
def check(g):
    t = g.t
    k = 1 + .14 * bump(t, .4, 1)
    g.scale(k)
    g.clip(0, 0, 24 * min(1., t * 1.5), 24)
    g.original()


@glyph('copy', 760)
def copy(g):
    # 前一张先叠回去对齐，再「啪」地印出一张新的。
    t = g.t
    d = 8.5 - 4 * (ease(t, 0, .32) - back(t, .38, .84, 2.4))
    front = QRectF(d, d, 11, 11)
    with g.keep():
        seen = QPainterPath()
        seen.addRect(QRectF(-2, -2, 28, 28))
        seen.addRoundedRect(front, 2, 2)
        g.p.setClipPath(seen, Qt.IntersectClip)
        g.p.drawRoundedRect(QRectF(4.5, 4.5, 11, 11), 2, 2)
    g.p.drawRoundedRect(front, 2, 2)


@glyph('danmaku', 1000)
def danmaku(g):
    # 三行弹幕快慢不一地飘过去，再从右边飘进来。
    g.clip(2.4, 0, 19.2, 24)
    for i, (y, *xs) in enumerate(((6.5, 4, 12.5, 15.5, 20), (12, 7.5, 20), (17.5, 4, 10, 13, 17))):
        off = 21 * ease(g.t, (.02, .16, .08)[i], (.8, 1., .9)[i])
        for x1, x2 in zip(xs[::2], xs[1::2]):
            for x in (-off, 21 - off):
                g.line(x1 + x, y, x2 + x, y)


@glyph('subtitles', 940)
def subtitles(g):
    # 上一句擦掉，新的一句像有人在说话那样逐字打出来。
    t = g.t
    g.part(0)
    for i, (y, *xs) in enumerate(((11.5, 7, 13.5, 16, 17), (15, 7, 10.5, 13, 17))):
        lo, hi = 7 + 10.2 * ease(t, .03 * i, .2 + .03 * i), 17
        if t > .24:
            lo, hi = 7, 7 + 10 * ease(t, .28 + .3 * i, .6 + .34 * i)
        for x1, x2 in zip(xs[::2], xs[1::2]):
            if min(x2, hi) > max(x1, lo):
                g.line(max(x1, lo), y, min(x2, hi), y)


@glyph('bell', 700)
def bell(g):
    # 铃身先晃，铃舌慢半拍跟上。
    t = g.t
    with g.keep():
        g.turn(17 * ring(t, 0, 2.5), 12, 4)
        g.part(0)
    g.turn(24 * ring(t, .1, 2), 12, 4)
    g.part(1)


@glyph('external', 780)
def external(g):
    # 箭头蓄力后从角上射出去，方框被蹬得一退，新的箭头再长出来。
    t = g.t
    kick = bump(t, .2, .56)
    with g.keep():
        g.move(-.8 * kick, .8 * kick)
        g.part(2)
    if t < .5:
        d = 6 * ease(t, .2, .5) - 1.6 * bump(t, 0, .34)
        g.move(d, -d)
        g.fade(1 - ease(t, .34, .48))
    else:
        g.scale(max(.01, back(t, .5, .92, 2)), None, 11, 13)
    g.part(0, 1)


@glyph('cloud_up', 860)
def cloud_up(g):
    # 云被顶得一鼓，箭头钻进云里，下面又补上来一个。
    t = g.t
    g.move(0, -1.1 * bump(t, .22, .84))
    g.scale(1 + .06 * bump(t, 0, .3) - .03 * bump(t, .3, .7), 1 - .1 * bump(t, 0, .3) + .06 * bump(t, .28, .72), 12, 18.5)
    g.part(0)
    g.clip(5, 7.6, 14, 10)
    off = 9 * back(t, .1, .84, 1.1)
    for dy in (-off, 9 - off):
        with g.keep():
            g.move(0, dy)
            g.part(1, 2)


@glyph('edit', 940)
def edit(g):
    # 笔尖落下，一边扭一边写出一道，再抬笔回来。
    t = g.t
    x = -1.6 * bump(t, 0, .24) + 5 * ease(t, .16, .56) * (1 - ease(t, .64, .98))
    end = 3.2 + 6.4 * ease(t, .16, .56)
    if t > .16:
        with g.keep():
            g.fade(1 - ease(t, .66, .96))
            g.line(3.2, 21.6, end, 21.6)
    away = bump(t, .02, .98)
    g.move(x, .4 * away - 2 * bump(t, .56, .98))
    g.scale(1 - .16 * away, None, 4.5, 19.6)
    if .14 < t < .6:
        g.turn(8 * math.sin(6 * math.pi * (t - .14) / .46) * bump(t, .14, .6) ** .5, 4.5, 19.6)
    g.original()


@glyph('list', 800)
def list_(g):
    # 一行一行点名：圆点蹦一下，后面的横线收短再伸直。
    for i, y in enumerate((6.5, 12, 17.5)):
        k = bump(g.t, .15 * i, .56 + .15 * i)
        g.dot(4.8 + .9 * k, y, 1.1 + .75 * k)
        g.line(9 + 1.6 * k, y, 20 - 5.4 * bump(g.t, .06 + .15 * i, .64 + .15 * i), y)


@glyph('grid', 820)
def grid(g):
    # 四块像滑块拼图一样，顺时针各走一格。
    t = g.t
    e, small = back(t, .06, .9, .9), 1 - .42 * bump(t, .02, .84)
    spots = ((7.5, 8), (16.5, 8), (16.5, 16.5), (7.5, 16.5))
    for (x1, y1), (x2, y2) in zip(spots, spots[1:] + spots[:1]):
        w, h = 7 * small, 6 * small
        g.p.drawRoundedRect(QRectF(x1 + (x2 - x1) * e - w / 2, y1 + (y2 - y1) * e - h / 2, w, h), 1.5, 1.5)


@glyph('chat', 1000)
def chat(g):
    # 气泡从尾巴那头鼓起来，里面三个点轮流跳：对方正在输入。
    t = g.t
    g.scale(1 - .1 * bump(t, 0, .24) + .06 * bump(t, .16, .5), None, 7.5, 20)
    g.part(0)
    for i, x in enumerate((8.3, 12, 15.7)):
        k = back(t, .14 + .07 * i, .34 + .07 * i) * (1 - ease(t, .82 + .03 * i, .92 + .03 * i))
        up = bump(t, .3 + .1 * i, .56 + .1 * i) + .6 * bump(t, .56 + .08 * i, .78 + .07 * i)
        g.dot(x, 12.2 - 2.1 * up, 1.15 * k)


@glyph('sidebar', 680)
def sidebar(g):
    # 隔板推过去再弹回来，旁边冒一个小箭头，指着点下去会往哪边走。
    t = g.t
    shift = bump(t, .06, .84) - .17 * bump(t, .66, 1)
    way = 1 if g.collapsed else -1
    x = 9.5 + (4.4 if g.collapsed else -3.8) * shift
    g.part(0)
    g.line(x, 4.5, x, 19.5)
    k = bump(t, .08, .94)
    with g.keep():
        g.fade(1.3 * k)
        mid = (x + 20.5) / 2 + way * (1.2 * k - .5)
        g.poly((mid - way * 1.1, 9.8), (mid + way * 1.1, 12), (mid - way * 1.1, 14.2))


@glyph('sliders', 800)
def sliders(g):
    # 两个旋钮对着滑过去再滑回来，滑得快时被拉成椭圆。
    for i, (x, y, dx) in enumerate(((9, 7, 6), (15, 17, -6))):
        u = g.t - .1 * i
        x += dx * (bump(u, .04, .82) - .13 * bump(u, .68, .9))
        fast = bump(u, .06, .42) + bump(u, .44, .8)
        r, ry = 2.5 + .8 * fast, 2.5 - .5 * fast
        g.line(3, y, x - r, y)
        g.line(x + r, y, 21, y)
        g.circle(x, y, r, ry)


@glyph('arrow_up', 660)
@glyph('arrow_down', 660)
def arrow(g):
    # 蹲一下发射出去，从另一头补上来，刹车时弹一下。
    t = g.t
    if g.name == 'arrow_down':
        g.scale(1, -1)
    g.p.setClipRect(QRectF(0, 0, 24, 24), Qt.IntersectClip)
    if t < .5:
        dy = 2.4 * bump(t, 0, .34) - 21 * max(0, (t - .2) / .3) ** 2
        k = 1 - .14 * bump(t, 0, .3) + .2 * ease(t, .2, .4)
    else:
        dy = 21 * (1 - back(t, .5, .94, 1.3))
        k = 1 + .2 * (1 - ease(t, .5, .74)) - .08 * bump(t, .72, 1)
    g.move(0, dy)
    g.scale(1 / max(k, .9), k)
    g.svg(parts('arrow_up')[0])
    g.svg(parts('arrow_up')[1])


@glyph('chevron_down', 560)
@glyph('chevron_up', 560)
def chevron(g):
    way = 1 if g.name == 'chevron_down' else -1
    g.move(0, way * (2.3 * bump(g.t, 0, .5) + 1.2 * bump(g.t, .46, .94)))
    g.original()


@glyph('x', 640)
def cross(g):
    # 缩成一小团拧过去，再「叉」开。
    t = g.t
    g.turn(90 * back(t, .06, .84, 1.6))
    g.scale(1 - .42 * bump(t, 0, .56) + .08 * bump(t, .52, .96))
    g.original()


@glyph('film', 960)
def film(g):
    # 两边的齿孔往下走两格，中间闪出播放的三角。
    t = g.t
    g.part(0, 1, 2)
    off = 10 * back(t, .04, .88, .8)
    with g.keep():
        g.clip(3.5, 4.5, 17, 15)
        for i in range(-2, 4):
            y = 4.5 + 5 * i + off
            g.line(3.5, y, 7.5, y)
            g.line(16.5, y, 20.5, y)
    k = bump(t, .22, .96)
    if k > .02:
        with g.keep():
            g.fade(1.4 * k)
            g.scale(.5 + .5 * k)
            g.poly((10.6, 9.7), (10.6, 14.3), (14.2, 12), (10.6, 9.7))


@glyph('eye_off', 860)
def eye_off(g):
    # 斜线抽走，眼睛偷偷眨一下，斜线再划回来。
    t = g.t
    with g.keep():
        g.scale(1, 1 - .8 * bump(t, .22, .6))
        g.part(1, 2, 3)
    far = 17 * (1 - ease(t, 0, .24) + back(t, .52, .9, 1.2))
    if far > .2:
        g.line(3.5, 3.5, 3.5 + far, 3.5 + far)


@glyph('rotate', 820)
def rotate(g):
    # 箭头先示意一下，方框照着翻过 90°。
    t = g.t
    with g.keep():
        g.turn(90 * back(t, .2, .9, 1.6), 8.75, 15.25)
        g.scale(1 - .16 * bump(t, .14, .7), None, 8.75, 15.25)
        g.part(0)
    g.turn(13 * bump(t, 0, .5) - 5 * bump(t, .44, .84), 8.75, 15.25)
    g.part(1, 2)


@glyph('cloud', 900)
def cloud(g):
    t = g.t
    g.move(1.7 * ring(t, 0, 1.5), -.9 * bump(t))
    g.scale(1 + .05 * ring(t, .1, 2), 1 - .06 * ring(t, .1, 2), 12, 18.5)
    g.original()
