"""「星芒落点」图标：向 Claude 致敬的原创图标（不是 Anthropic 官方标志）。

十道长短不一的陶土橙星芒，正下方那一道长成下载箭头，落到一条「落点」横线上。
两端都用暖白 A「轻调」，星芒宽约占底板的 64%。

运行（项目根目录）：.venv\\Scripts\\python.exe 图标设计\\星芒落点\\draw_icon.py
输出：app/icon.ico、安卓自适应图标（5 档密度 × 背景/前景/单色）、通知栏小图标、预览图。
--windows-only 只导出 Windows 图标和预览图，--preview 只更新预览图。
"""
import math
import os
import struct
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QGuiApplication, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient, QTransform)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
RES = os.path.join(ROOT, 'android', 'app', 'src', 'main', 'res')

ORANGE = QColor('#d97757')
ORANGE_HI = QColor('#e3906f')      # 左上受光
ORANGE_LO = QColor('#c25f3e')      # 右下背光
IVORY = QColor('#faf9f5')
LIGHT_GRAY = QColor('#e8e6dc')
DARK = QColor('#141413')
TRAY = QColor('#5b5955')           # 落点：深灰，和星芒区分开

TILE = QRectF(0, 0, 1000, 1000)

app = QGuiApplication([])


# ---------------------------------------------------------------- 几何

def squircle(rect, n=5.2, steps=900):
    cx, cy, a, b = rect.center().x(), rect.center().y(), rect.width() / 2, rect.height() / 2
    p = QPainterPath()
    for i in range(steps):
        t = 2 * math.pi * i / steps
        c, s = math.cos(t), math.sin(t)
        pt = QPointF(cx + a * math.copysign(abs(c) ** (2 / n), c), cy + b * math.copysign(abs(s) ** (2 / n), s))
        p.moveTo(pt) if i == 0 else p.lineTo(pt)
    p.closeSubpath()
    return p


def rounded_poly(pts, radii):
    """圆角多边形（圆角用三次贝塞尔逼近圆弧）"""
    p = QPainterPath()
    n = len(pts)
    for i in range(n):
        prev, cur, nxt, r = pts[i - 1], pts[i], pts[(i + 1) % n], radii[i]
        v1 = (prev[0] - cur[0], prev[1] - cur[1]); l1 = math.hypot(*v1); v1 = (v1[0] / l1, v1[1] / l1)
        v2 = (nxt[0] - cur[0], nxt[1] - cur[1]); l2 = math.hypot(*v2); v2 = (v2[0] / l2, v2[1] / l2)
        ang = math.acos(max(-1.0, min(1.0, v1[0] * v2[0] + v1[1] * v2[1])))
        d = r / math.tan(ang / 2)
        a = (cur[0] + v1[0] * d, cur[1] + v1[1] * d)
        b = (cur[0] + v2[0] * d, cur[1] + v2[1] * d)
        k = 4 / 3 * math.tan((math.pi - ang) / 4) * r
        p.moveTo(*a) if i == 0 else p.lineTo(*a)
        p.cubicTo(a[0] - v1[0] * k, a[1] - v1[1] * k, b[0] - v2[0] * k, b[1] - v2[1] * k, *b)
    p.closeSubpath()
    return p


def tapered_ray(length, w_base, w_tip):
    """沿 +x 方向的一道星芒：根部粗、尖端细，尖端是圆头。"""
    r = w_tip / 2
    tip_x = length - r
    p = QPainterPath()
    p.moveTo(0, -w_base / 2)
    p.lineTo(tip_x, -r)
    p.arcTo(QRectF(tip_x - r, -r, 2 * r, 2 * r), 90, -180)
    p.lineTo(0, w_base / 2)
    p.closeSubpath()
    return p


def shapes(px):
    """星芒（连着下载箭头）和落点横线，以 1000 为底板边长。大图和矢量原稿一样，小图收短箭头、加粗线条，避免和底线连在一起。"""
    if px <= 20:
        base, tip, stem = 102, 92, 105
        top, point, half, corner, end = 652, 794, 143, 20, 13
        tray_w, tray_h = 315, 65
    elif px <= 32:
        base, tip, stem = 97, 82, 94
        top, point, half, corner, end = 662, 803, 138, 25, 21
        tray_w, tray_h = 303, 55
    else:
        base, tip, stem = 90, 71, 82
        top, point, half, corner, end = 672, 810, 129, 30, 26
        tray_w, tray_h = 303, 43
    spark, tray = QPainterPath(), QPainterPath()
    spark.setFillRule(Qt.WindingFill)
    # 十道星芒从正上方开始顺时针，每 36°，长短交错、略有出入，像手绘；第 6 道（正下方）是箭头
    for i, length in enumerate((337, 255, 334, 251, 212, None, 208, 340, 247, 327)):
        if length:
            spark.addPath(QTransform().translate(500, 427).rotate(i * 36 - 90).map(tapered_ray(length, base, tip)))
    spark.addRect(QRectF(500 - stem / 2, 427, stem, top + 9 - 427))
    spark.addPath(rounded_poly([(500 - half, top), (500 + half, top), (500, point)], [corner, corner, end]))
    tray.addRoundedRect(QRectF(500 - tray_w / 2, 856, tray_w, tray_h), tray_h / 2, tray_h / 2)
    return spark, tray


# ---------------------------------------------------------------- 绘制

def new_image(w, h=None):
    img = QImage(w, h or w, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    return img


def painter(img):
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    return p


def warm_white():
    g = QRadialGradient(TILE.center(), 690)
    g.setColorAt(0, QColor('#fefcfb'))
    g.setColorAt(0.55, QColor('#fdf9f7'))
    g.setColorAt(1, QColor('#fcf5f3'))
    return g


def terracotta():
    g = QLinearGradient(QPointF(250, 120), QPointF(780, 860))
    g.setColorAt(0, ORANGE_HI)
    g.setColorAt(0.45, ORANGE)
    g.setColorAt(1, ORANGE_LO)
    return g


def paint_shadow(p, paths):
    """往下落一点的柔和投影，浓淡和矢量原稿的 feDropShadow 一样。画到小图再放大，等于模糊。"""
    S, k = p.device().width(), max(1, round(p.transform().m11() * 10))
    small = new_image(S // k)
    with painter(small) as q:
        q.scale(1 / k, 1 / k)
        q.setTransform(p.transform(), True)
        q.translate(0, 11)
        for path in paths:
            q.fillPath(path, QColor(120, 60, 30, 41))
    p.save()
    p.resetTransform()
    p.drawImage(QRectF(0, 0, S, S), small)
    p.restore()


def render_desktop(size):
    """带圆角底板的整张图标：Windows 用，也给旧的安卓桌面用。大图沿用已确认的原稿，小图按预览的三档参数直接绘制。"""
    if size > 48:
        source = QImage(os.path.join(HERE, '图标_1024.png'))
        if source.isNull():
            raise ValueError('无法读取桌面图标原稿')
        return source.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    img = new_image(size * 4)
    margin = 0 if size <= 24 else 37.8
    with painter(img) as p:
        factor = img.width() / (1000 + 2 * margin)
        p.scale(factor, factor)
        p.translate(margin, margin)
        p.setPen(Qt.NoPen if size <= 32 else QPen(QColor('#e6deda'), 6))
        p.setBrush(warm_white())
        p.drawPath(squircle(TILE, steps=256))
        spark, tray = shapes(size)
        p.fillPath(spark, terracotta())
        p.fillPath(tray, TRAY)
    return img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


ADAPT_VISIBLE = 72 / 108          # 安卓自适应图标：108dp 画布，遮罩后可见约中间 72dp


def render_adaptive(size, layer):
    """安卓自适应图标的一层。看得见的中间那 72dp 就是电脑图标的底板：各家桌面不管裁成圆的还是方的，星芒的大小、位置都和电脑上一样。"""
    img = new_image(size * 4)
    with painter(img) as p:
        factor = img.width() * ADAPT_VISIBLE / 1000
        p.scale(factor, factor)
        p.translate(500 / ADAPT_VISIBLE - 500, 500 / ADAPT_VISIBLE - 500)
        spark, tray = shapes(size)
        if layer == 'background':
            p.fillRect(QRectF(-500, -500, 2000, 2000), warm_white())
        elif layer == 'foreground':
            paint_shadow(p, [spark, tray])
            p.fillPath(spark, terracotta())
            p.fillPath(tray, TRAY)
        else:   # monochrome：系统按主题色着色，只看透明度
            p.fillPath(spark, QColor('white'))
            p.fillPath(tray, QColor('white'))
    return img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


# ---------------------------------------------------------------- 输出

def png_bytes(img):
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, 'PNG')
    return bytes(ba)


def write_ico(path, sizes):
    blobs = [(s, png_bytes(render_desktop(s))) for s in sizes]
    head = struct.pack('<HHH', 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries, data = b'', b''
    for s, b in blobs:
        entries += struct.pack('<BBBBHHII', s % 256, s % 256, 0, 0, 1, 32, len(b), offset + len(data))
        data += b
    with open(path, 'wb') as f:
        f.write(head + entries + data)


def vector_drawable(path):
    """通知栏小图标：24dp 白色剪影（星芒 + 箭头 + 落点），用小尺寸版本的粗线条。"""
    spark, tray = shapes(20)
    shape = QTransform.fromScale(.096, .096).map(spark).united(QTransform.fromScale(.096, .096).map(tray)).simplified()    # 按四倍大小拆成折线：再细也看不出来，文件白白变大

    def d(poly):
        pts = [poly.at(i) for i in range(poly.size())]
        return 'M' + 'L'.join(f'{q.x() / 4:.2f},{q.y() / 4:.2f}' for q in pts) + 'Z'
    data = ''.join(d(poly) for poly in shape.toSubpathPolygons())
    xml = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<!-- 由 图标设计/星芒落点/draw_icon.py 生成：和 App 图标同一个「星芒落点」剪影 -->\n'
           '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
           '    android:width="24dp" android:height="24dp"\n'
           '    android:viewportWidth="24" android:viewportHeight="24">\n'
           f'    <path android:fillColor="#FFFFFFFF" android:pathData="{data}" />\n'
           '</vector>\n')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(xml)


_fonts = {}


def font(px, cjk=False):
    if 'cjk' not in _fonts:
        ids = QFontDatabase.addApplicationFont(r'C:\Windows\Fonts\msyh.ttc')
        _fonts['cjk'] = (QFontDatabase.applicationFontFamilies(ids) or ['Microsoft YaHei'])[0]
    f = QFont()
    f.setFamilies(['Segoe UI', _fonts['cjk']] if not cjk else [_fonts['cjk']])
    f.setPixelSize(px)
    return f


def preview(path):
    W, H = 1800, 1100
    img = new_image(W, H)
    p = painter(img)
    p.fillRect(0, 0, W, H, IVORY)
    p.fillRect(0, 760, W, 340, DARK)
    ink, soft = DARK, QColor('#87857d')
    p.drawImage(110, 120, render_desktop(512))
    p.setFont(font(30)); p.setPen(ink)
    p.drawText(QPointF(110, 82), 'SPARK DROP')
    p.setFont(font(15, True)); p.setPen(soft)
    p.drawText(QPointF(330, 82), '星芒落点 · 链接解析下载器 · 暖白 A「轻调」')
    x = 760
    for s in (256, 128, 64, 48, 32, 24, 16):
        p.drawImage(x, 120 + (256 - s), render_desktop(s))
        p.setFont(font(14)); p.setPen(soft)
        p.drawText(QRectF(x - 20, 392, s + 40, 24), Qt.AlignHCenter, f'{s}')
        x += s + (44 if s > 32 else 30)
    p.setPen(QPen(LIGHT_GRAY, 1))
    p.drawLine(760, 430, 1700, 430)
    p.setFont(font(13, True)); p.setPen(soft)
    p.drawText(QPointF(760, 462), 'WINDOWS · ICO 16–256 PX · 图形宽度 64% · 32 PX 及以下加粗')
    # 安卓：不同桌面的遮罩
    x = 110
    bg, fg = render_adaptive(432, 'background'), render_adaptive(432, 'foreground')
    vis = QRectF(432 * (1 - ADAPT_VISIBLE) / 2, 432 * (1 - ADAPT_VISIBLE) / 2, 432 * ADAPT_VISIBLE, 432 * ADAPT_VISIBLE)
    for name, mask in (('圆形', 'circle'), ('圆角方', 'squircle'), ('水滴', 'tear'), ('方形', 'square')):
        layer = new_image(432)
        q = painter(layer)
        clip = QPainterPath()
        if mask == 'circle':
            clip.addEllipse(vis)
        elif mask == 'squircle':
            clip = squircle(vis)
        elif mask == 'tear':
            r = vis.width() / 2
            clip.addRoundedRect(vis, r, r)
            corner = QPainterPath(); corner.addRect(QRectF(vis.center().x(), vis.center().y(), r, r))
            clip = clip.united(corner)
        else:
            clip.addRoundedRect(vis, vis.width() * 0.12, vis.width() * 0.12)
        q.setClipPath(clip)
        q.drawImage(0, 0, bg); q.drawImage(0, 0, fg)
        q.end()
        p.drawImage(x, 820, layer.copy(vis.toRect()).scaled(192, 192, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        p.setFont(font(13, True)); p.setPen(QColor('#b0aea5'))
        p.drawText(QRectF(x, 1030, 192, 24), Qt.AlignHCenter, name)
        x += 250
    mono = render_adaptive(432, 'monochrome')
    tint = new_image(432)
    q = painter(tint)
    q.setBrush(QColor('#e8e6dc')); q.setPen(Qt.NoPen); q.drawEllipse(vis)
    colored = new_image(432); cq = painter(colored)
    cq.drawImage(0, 0, mono); cq.setCompositionMode(QPainter.CompositionMode_SourceIn)
    cq.fillRect(0, 0, 432, 432, QColor('#5b4a3f')); cq.end()
    q.drawImage(0, 0, colored); q.end()
    p.drawImage(x, 820, tint.copy(vis.toRect()).scaled(192, 192, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    p.drawText(QRectF(x, 1030, 192, 24), Qt.AlignHCenter, '主题色')
    # 通知栏小图标（白色剪影，按实际 24dp × 3 倍显示）
    note = new_image(72)
    nq = painter(note)
    sp, tr = shapes(20)
    nq.scale(.072, .072); nq.fillPath(sp.united(tr), QColor('white'))
    nq.end()
    p.drawImage(x + 260, 880, note)
    p.drawText(QRectF(x + 230, 1030, 132, 24), Qt.AlignHCenter, '通知栏')
    p.end()
    img.save(path)


def main():
    preview(os.path.join(HERE, '图标预览.png'))
    if '--preview' in sys.argv:
        print('preview only')
        return
    write_ico(os.path.join(ROOT, 'app', 'icon.ico'), [16, 20, 24, 32, 40, 48, 64, 96, 128, 256])
    if '--windows-only' in sys.argv:
        return
    for d, k in {'mdpi': 1, 'hdpi': 1.5, 'xhdpi': 2, 'xxhdpi': 3, 'xxxhdpi': 4}.items():
        folder = os.path.join(RES, f'mipmap-{d}')
        os.makedirs(folder, exist_ok=True)
        render_desktop(round(48 * k)).save(os.path.join(folder, 'ic_launcher.png'))
        for layer in ('background', 'foreground', 'monochrome'):
            render_adaptive(round(108 * k), layer).save(os.path.join(folder, f'ic_launcher_{layer}.png'))
    vector_drawable(os.path.join(RES, 'drawable', 'ic_stat_download.xml'))
    print('ok')


if __name__ == '__main__':
    main()
