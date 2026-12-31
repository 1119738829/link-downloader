"""分区图标的悬停动效：内置平台的标志，和自建分区能选的那一套（icons.SECTION_ICONS）。画法说明见 glyph_kit.py。

平台标志是别人的商标，只轻轻动一下位置和角度，不拆开、不改形状。
"""
import math

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainterPath

from .glyph_kit import back, bump, ease, glyph, parts, ring


# ---------------------------------------------------------------- 平台标志
@glyph('brand_bilibili', 780)
def bilibili(g):
    # 小电视蹦一下，左右摇头
    g.hop(1.8, .1, 21, 0, .72)
    g.turn(9 * ring(g.t, .1, 2), 12, 20)
    g.original()


@glyph('brand_x', 640)
def x_logo(g):
    g.scale(1 - .16 * bump(g.t, 0, .42) + .06 * bump(g.t, .4, .86))
    g.turn(-12 * bump(g.t, .04, .56) + 5 * bump(g.t, .5, .92))
    g.original()


@glyph('brand_youtube', 660)
def youtube(g):
    # 像被手指按下去又弹起来
    press = bump(g.t, 0, .44)
    g.scale(1 - .1 * press + .07 * bump(g.t, .38, .8), 1 - .2 * press + .08 * bump(g.t, .38, .8) - .04 * bump(g.t, .74, 1))
    g.original()


@glyph('brand_douyin', 860)
def douyin(g):
    # 踩着拍子左右点
    s = math.sin(6 * math.pi * g.t) * math.sin(math.pi * g.t)
    g.turn(9 * s, 9, 20)
    g.move(0, -1.3 * abs(s))
    g.original()


@glyph('brand_kuaishou', 820)
def kuaishou(g):
    # 摄影机扛在肩上晃两下
    g.move(1.1 * ring(g.t, 0, 1.5), -.9 * abs(ring(g.t, 0, 2)))
    g.turn(-9 * ring(g.t, 0, 1.5), 12, 21)
    g.original()


@glyph('brand_channels', 820)
def channels(g):
    # 蝴蝶扇两下翅膀，往上飘一点
    flap = bump(g.t, 0, .46) + .8 * bump(g.t, .4, .84)
    g.move(0, -1.4 * bump(g.t, .08, .96))
    g.scale(1 - .3 * flap, 1 + .04 * flap)
    g.original()


@glyph('brand_baidupan', 900)
def baidupan(g):
    g.turn(11 * ring(g.t, 0, 1.5))
    g.scale(1 + .05 * bump(g.t, .1, .7))
    g.original()


@glyph('brand_quark', 860)
def quark(g):
    # 跟着里面那道旋涡拧一下，再松开
    g.turn(-22 * bump(g.t, 0, .56) + 8 * bump(g.t, .5, .92))
    g.scale(1 - .07 * bump(g.t, 0, .5) + .06 * bump(g.t, .44, .9))
    g.original()


@glyph('brand_123pan', 860)
def pan123(g):
    # 一、二、三，跳三下，一下比一下低
    up = bump(g.t, .02, .38) + .7 * bump(g.t, .36, .68) + .4 * bump(g.t, .66, .94)
    g.move(0, -2 * up)
    g.scale(1 - .03 * up, 1 + .05 * up, 12, 22)
    g.original()


@glyph('brand_mega', 720)
def mega(g):
    # 提起来盖一个章
    g.scale(1 + .09 * bump(g.t, 0, .46) - .13 * bump(g.t, .38, .66) + .04 * bump(g.t, .62, .96))
    g.turn(-8 * bump(g.t, 0, .5))
    g.original()


@glyph('brand_pikpak', 820)
def pikpak(g):
    # 盒子点点头
    nod = bump(g.t, .02, .42) + .7 * bump(g.t, .42, .82)
    g.move(0, .8 * nod)
    g.scale(1 + .05 * nod, 1 - .12 * nod, 12, 22)
    g.original()


@glyph('drive_uc', 820)
def uc(g):
    # U 和 C 往两边让开，再碰一下肩
    t = g.t
    d = -1.3 * bump(t, 0, .4) + .8 * bump(t, .34, .6) - .5 * bump(t, .56, .94)
    for i, way in ((0, 1), (1, -1)):
        with g.keep():
            g.move(way * d)
            g.turn(way * -3.5 * d, 12, 18)
            g.part(i)


@glyph('drive_xunlei', 860)
def xunlei(g):
    # 云先攒一攒，闪电劈下来闪两下
    t = g.t
    with g.keep():
        g.move(.8 * ring(t, .3, 3), -.8 * bump(t, 0, .4))
        g.part(0)
    g.fade(1 - ease(t, 0, .16) + ease(t, .3, .36) - .7 * bump(t, .42, .6))
    g.move(0, -3.2 * bump(t, .1, .5) if t < .3 else -3.2 * (1 - back(t, .3, .56, 2)))
    g.part(1)


# ---------------------------------------------------------------- 自建分区
@glyph('heart', 860)
def heart(g):
    t = g.t
    g.scale(1 + .1 * bump(t, .02, .32) - .05 * bump(t, .26, .46) + .17 * bump(t, .38, .84), None, 12, 13)
    g.tint(parts('heart')[0], .32 * bump(t, .3, 1))
    g.original()


@glyph('bookmark', 860)
def bookmark(g):
    # 丝带往下一抽，尾巴飘两下
    t = g.t
    s = 2 * ring(t, .12, 2)
    g.move(0, -1.6 * bump(t, 0, .4))
    p = QPainterPath(QPointF(6.5, 4.5))
    p.quadTo(6.5, 3, 8, 3)
    p.lineTo(16, 3)
    p.quadTo(17.5, 3, 17.5, 4.5)
    p.cubicTo(17.5, 10, 17.5 - .8 * s, 14, 17.5 + s, 21)
    p.lineTo(12 + .7 * s, 17 - .5 * abs(s))
    p.lineTo(6.5 + s, 21)
    p.cubicTo(6.5 - .8 * s, 14, 6.5, 10, 6.5, 4.5)
    g.p.drawPath(p)


@glyph('music', 900)
def music(g):
    # 两个音符一上一下地跳
    s = math.sin(4 * math.pi * g.t) * math.sin(math.pi * g.t)
    a, b = 2.2 * s, -2.2 * s
    g.poly((9, 17.5 + a), (9, 6.2 + a), (19, 4 + b), (19, 15.5 + b))
    g.circle(6.5, 17.5 + a, 2.5)
    g.circle(16.5, 15.5 + b, 2.5)


@glyph('game', 860)
def game(g):
    # 握着手柄左右打方向，两个键轮流按
    t = g.t
    g.turn(11 * math.sin(4 * math.pi * t) * math.sin(math.pi * t), 12, 13)
    g.part(0, 1, 2)
    g.dot(15.5, 11, 1.05 + .7 * bump(t, .1, .46))
    g.dot(17.5, 13.2, 1.05 + .7 * bump(t, .46, .84))


@glyph('camera', 820)
def camera(g):
    # 按下快门：机身一沉，光圈一收，闪光一亮
    t = g.t
    press = bump(t, .06, .42)
    g.move(0, .8 * press)
    g.scale(1, 1 - .06 * press, 12, 19)
    g.part(0)
    g.circle(12, 12.8, 3.3 - 2.3 * bump(t, .18, .6))
    k = bump(t, .36, .86)
    for angle in (-75, -40, -5):
        g.spark(19, 6, angle, 1.6, 1.6 + 2 * k, k)


@glyph('mic', 860)
def mic(g):
    t = g.t
    with g.keep():
        g.move(0, -1.2 * bump(t, .02, .4) - .8 * bump(t, .38, .74))
        g.scale(1 + .08 * bump(t, .02, .4), None, 12, 9)
        g.part(0)
    g.part(1, 2)
    for start, r in ((.1, 6.9), (.3, 9.6)):
        with g.keep():
            g.fade(bump(t, start, start + .6))
            box = QRectF(12 - r, 9 - r, 2 * r, 2 * r)
            for angle in (14, 138):
                g.p.drawArc(box, angle * 16, 28 * 16)


@glyph('book', 900)
def book(g):
    # 一页纸从右边翻到左边
    t = g.t
    g.part(0, 1)
    with g.keep():
        g.fade(1 - bump(t, .04, .96))
        g.part(2)
    e = ease(t, .06, .92)
    x, lift = 18.5 - 14 * e, 2.6 * math.sin(math.pi * e)
    with g.keep():
        g.fade(4 * min(e, 1 - e))
        page = QPainterPath(QPointF(11.5, 4))
        page.quadTo((11.5 + x) / 2, 4 - lift, x, 4 + lift * .4)
        page.lineTo(x, 18 + lift * .4)
        page.quadTo((11.5 + x) / 2, 18 - lift, 11.5, 18)
        g.p.drawPath(page)


@glyph('cap', 920)
def cap(g):
    # 毕业帽抛起来歪一歪，落回头上
    t = g.t
    g.move(0, -3.2 * bump(t, .1, .74) + .7 * bump(t, .68, .94))
    g.turn(-15 * bump(t, .1, .52) + 11 * bump(t, .4, .82))
    g.original()


@glyph('news', 880)
def news(g):
    t = g.t
    g.part(0, 1)
    for i, (y, x) in enumerate(((9, 13.5), (12.5, 13.5), (16, 11.5))):
        k = bump(t, .1 * i, .3 + .1 * i) if t < .15 + .1 * i else 1 - ease(t, .22 + .16 * i, .54 + .22 * i)
        g.line(8, y, x - (x - 8) * k, y)


@glyph('code', 780)
def code(g):
    # 两个尖括号往外撑开，中间的斜杠来回拨
    t = g.t
    d = 1.6 * bump(t, .04, .6) - .7 * bump(t, .54, .92)
    g.poly((8 - d, 7), (3 - d, 12), (8 - d, 17))
    g.poly((16 + d, 7), (21 + d, 12), (16 + d, 17))
    g.turn(20 * ring(t, 0, 1.5))
    g.line(13.5, 4.5, 10.5, 19.5)


@glyph('palette', 880)
def palette(g):
    # 调色盘一斜，三团颜料依次冒个泡
    t = g.t
    g.turn(-9 * ring(t, 0, 1.5))
    g.part(0)
    for i, (x, y) in enumerate(((7.6, 11.6), (9.4, 7.8), (14.2, 7.6))):
        g.dot(x, y, 1.15 + .85 * bump(t, .12 + .16 * i, .5 + .16 * i))


@glyph('sparkle', 900)
def sparkle(g):
    # 大的转过一格，小的跟它一明一暗
    t = g.t
    with g.keep():
        g.turn(90 * back(t, .02, .78, 1.2), 11, 10)
        g.scale(1 - .3 * bump(t, 0, .46) + .12 * bump(t, .42, .86), None, 11, 10)
        g.part(0)
    g.scale(1 + .3 * bump(t, .02, .4) - .75 * bump(t, .3, .7) + .3 * bump(t, .62, 1), None, 18.5, 18.2)
    g.part(1)


@glyph('trophy', 900)
def trophy(g):
    # 举起来晃一晃，杯口闪两点光
    t = g.t
    k = bump(t, .3, .94)
    for angle in (-125, -90, -55):
        g.spark(12, 7, angle, 4.6, 4.6 + 1.6 * k, k)
    g.move(0, 1.6 * k - .8 * bump(t, 0, .3))
    g.turn(9 * ring(t, .06, 2), 12, 20)
    g.scale(1 - .12 * k, None, 12, 20.5)
    g.original()


@glyph('gift', 940)
def gift(g):
    # 盒身憋一下，盖子连着蝴蝶结被顶起来
    t = g.t
    low = bump(t, 0, .3) + .7 * bump(t, .7, .94)
    with g.keep():
        g.scale(1 + .04 * low, 1 - .09 * low, 12, 20.5)
        g.svg('<path d="M5 12v7.5a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V12M12 12v8.5"/>')
    up = back(t, .18, .46, 2) - ease(t, .56, .78)
    g.move(0, -2.7 * up + .9 * low)
    g.turn(-9 * up, 4, 11)
    g.part(0)
    g.svg('<path d="M12 8v4M12 8C10.5 4.5 6.5 4 6.5 6.5S10 8 12 8zm0 0c1.5-3.5 5.5-4 5.5-1.5S14 8 12 8z"/>')


@glyph('smile', 860)
def smile(g):
    # 歪头眨眨眼
    t = g.t
    g.turn(12 * bump(t, .02, .62) - 6 * bump(t, .54, .96))
    g.part(0)
    blink = bump(t, .16, .4) + bump(t, .42, .66)
    for x in (9, 15):
        g.dot(x, 10, 1 + .35 * blink, 1 - .72 * blink)
    g.scale(1 + .2 * bump(t, .1, .9), 1 + .3 * bump(t, .1, .9), 12, 14.4)
    g.part(1)


@glyph('paw', 860)
def paw(g):
    # 脚趾挨个按一下，像猫踩奶
    t = g.t
    with g.keep():
        g.scale(1 + .08 * bump(t, .1, .7), 1 - .1 * bump(t, .1, .7), 12, 20)
        g.part(4)
    for i, n in enumerate((2, 0, 1, 3)):
        with g.keep():
            g.move(0, -1.9 * bump(t, .12 * i, .5 + .12 * i))
            g.part(n)


@glyph('leaf', 900)
def leaf(g):
    g.turn(13 * ring(g.t, 0, 2), 4.5, 20.5)
    g.original()


@glyph('flame', 860)
def flame(g):
    # 火苗贴着底往两边蹿
    t = g.t
    g.p.translate(12, 21)
    g.p.shear(.22 * ring(t, 0, 2.5), 0)
    g.p.scale(1 - .07 * bump(t, .1, .6), 1 + .1 * bump(t, .06, .5) - .08 * bump(t, .46, .84))
    g.p.translate(-12, -21)
    g.original()


@glyph('coffee', 960)
def coffee(g):
    # 热气往上飘走，下面又冒上来，杯子轻轻晃
    t = g.t
    for i, n in enumerate((2, 3)):
        e = ease(t, .04 + .12 * i, .82 + .16 * i)
        for dy, k in ((-2.8 * e, 1 - 1.6 * e), (2.4 * (1 - e), 1.6 * e - .6)):
            with g.keep():
                g.fade(k)
                g.move(.7 * math.sin(2 * math.pi * e), dy)
                g.part(n)
    g.turn(5 * ring(t, 0, 2), 11, 20)
    g.part(0, 1)


@glyph('food', 800)
def food(g):
    # 刀叉碰两下
    t = g.t
    k = 9 * bump(t, .08, .46) + 6 * bump(t, .46, .8) - 3 * bump(t, 0, .14)
    with g.keep():
        g.turn(k, 7, 21)
        g.part(0, 1, 2)
    g.turn(-k, 17, 21)
    g.part(3)


@glyph('dumbbell', 900)
def dumbbell(g):
    # 举两下，第二下有点吃力
    t = g.t
    g.move(0, 1.4 * bump(t, 0, .24) - 4 * bump(t, .1, .52) - 3 * bump(t, .5, .94))
    g.turn(5 * bump(t, .14, .5) + 9 * ring(t, .5, 3))
    g.original()


@glyph('plane', 920)
def plane(g):
    # 纸飞机冲出右上角，再从左下角飞回来
    t = g.t
    g.clip(0, 0, 24, 24)
    if t < .46:
        d = -1.6 * bump(t, 0, .3) + 24 * max(0, (t - .16) / .3) ** 2
    else:
        d = -24 * (1 - back(t, .46, .94, .8))
    g.move(d, -d)
    g.turn(9 * bump(t, .02, .4))
    g.original()


@glyph('car', 860)
def car(g):
    # 往后一顿，突突地往前蹿
    t = g.t
    go = bump(t, .2, .9)
    for y, k in ((10.4, 1.), (14.6, .6)):
        with g.keep():
            g.fade(go)
            g.line(3 - 2.4 * k * go, y, 3, y)
    g.move(-1.2 * bump(t, 0, .3) + 1.6 * go, -.9 * abs(math.sin(5 * math.pi * t)) * math.sin(math.pi * t))
    g.turn(-4 * go, 5, 19)
    g.original()


@glyph('home', 900)
def home(g):
    # 小房子蹦一下，屋顶上冒两团烟
    t = g.t
    for start, x in ((.3, 17.4), (.46, 18.8)):
        u = (t - start) / .52
        if 0 < u < 1:
            with g.keep():
                g.fade(math.sin(math.pi * u))
                g.circle(x + .8 * u, 5 - 3.4 * u, .5 + .9 * u)
    g.hop(1.2, .1, 20.5, 0, .8)
    g.original()


@glyph('moon_star', 900)
def moon_star(g):
    # 月亮打盹似的摇，旁边的星星一眨一眨
    t = g.t
    with g.keep():
        g.turn(-13 * ring(t, 0, 1.5))
        g.part(0)
    g.turn(90 * ease(t, .1, .8), 17, 5)
    g.scale(1 - .7 * bump(t, .02, .44) + .4 * bump(t, .4, .88), None, 17, 5)
    g.part(1, 2)


# ---------------------------------------------------------------- 菜单里剩下的几个
@glyph('magnet', 860)
def magnet(g):
    # 上面两粒铁屑先抖一抖，「嗒」地被吸到两极上，磁铁往上一顶
    t = g.t
    u = ease(t, .1, .46)
    for x in (7.25, 16.75):
        g.dot(x + .5 * ring(t, 0, 4, .3), .9 + 1.6 * u * u, 1, k=min(1, 9 * t) * (1 - ease(t, .5, .74)))
    snap = bump(t, .4, .66)
    g.move(0, 1.9 * bump(t, .02, .58) - 1.1 * snap)
    g.turn(5 * ring(t, .42, 2), 12, 18)
    g.scale(1, 1 - .06 * bump(t, .04, .6), 12, 18)
    g.original()


@glyph('globe', 980)
def globe(g):
    # 赤道、两极固定，经线绕着球面真的转过去：从右边转没了，左边再转出来。
    g.part(0, 1)
    step = 2 * math.degrees(math.asin(.4))            # 两条经线隔这么远，转过整数格就和静止时重合
    turned = 3 * step * back(g.t, .02, .96, .6)
    for i in range(-5, 3):
        a = step * (i + .5) + turned
        if abs(a) >= 86:
            continue
        s = 2.5 * math.sin(math.radians(a))
        arc = QPainterPath(QPointF(12, 3.5))
        arc.cubicTo(12 + 2.4 * s, 6, 12 + 3.4 * s, 8.8, 12 + 3.4 * s, 12)
        arc.cubicTo(12 + 3.4 * s, 15.2, 12 + 2.4 * s, 18, 12, 20.5)
        with g.keep():
            g.fade((70 - abs(a)) / 30)
            g.p.drawPath(arc)


@glyph('settings', 820)
def settings(g):
    # 齿轮咔哒咔哒走两格。八个齿，转 90° 和原来重合。
    t = g.t
    g.turn(45 * back(t, .02, .46, 2.4) + 45 * back(t, .46, .96, 2.4))
    g.original()


@glyph('user', 860)
def user(g):
    # 先缩下去躲一下，再探出头来左右看看
    t = g.t
    duck = bump(t, 0, .42)
    pop = bump(t, .32, .92)
    look = ring(t, .3, 1.5)
    g.circle(12 + 1.6 * look, 8.5 + 2.6 * duck - 1.5 * pop, 3.5)
    g.p.drawArc(QRectF(5.5, 13 + 1.1 * duck - .6 * pop, 13, 13 - 2.2 * duck + 1.2 * pop), 0, 180 * 16)


@glyph('help', 860)
def help_(g):
    # 圆圈不动，问号歪着头想一想，下面那一点跟着蹦
    t = g.t
    g.part(0)
    with g.keep():
        g.turn(-20 * bump(t, .02, .56) + 13 * bump(t, .46, .92), 12, 14)
        g.move(0, -.7 * bump(t, .1, .7))
        g.part(1)
    hop = bump(t, .2, .54) + .5 * bump(t, .54, .84)
    g.dot(12, 17.2 - 1.7 * hop, .9 + .2 * bump(t, .46, .66), .9)
