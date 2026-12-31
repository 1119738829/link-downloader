"""桌面图标和输入框：用实际控件检查缩放、鼠标命中和静止帧。"""
import unittest
from unittest import mock

import guikit as kit
from testkit import needs

if kit.HAVE_QT:
    from PySide6.QtCore import QAbstractAnimation, QPoint, QRectF, QSize, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QScrollArea, QStyle, QStyleOptionMenuItem, QVBoxLayout, QWidget
    from app import icon_motion, icons, search_panel, theme, titlebar, ui


@needs('PySide6')
class MotionTest(unittest.TestCase):
    def setUp(self):
        self.win = kit.start()
        kit.reset()
        kit.blank()
        self.enterContext(mock.patch.object(icon_motion, 'enabled', return_value=True))

    def tearDown(self):
        kit.settle()
        kit.clean('图标动效')

    def test_pixel_grid(self):
        for dpr, side in ((1., 18), (1.25, 23), (1.5, 27), (1.75, 32), (2., 36)):
            pm = icons.pixmap('settings', theme.c('text'), 18, dpr)
            self.assertEqual(pm.size(), QSize(side, side))
            self.assertEqual(pm.devicePixelRatioF(), dpr)
            rect = icons.aligned(QRectF(3.5, 5.5, 18, 18), dpr)
            for v in rect.getRect():
                self.assertAlmostEqual(v * dpr, round(v * dpr))
            self.assertAlmostEqual(rect.width() * dpr, side)

    def test_one_menu_row_at_a_time(self):
        m = ui.popup_menu(self.win)
        self.addCleanup(m.deleteLater)
        self.addCleanup(m.hide)
        first, second, sliders = [m.addAction(icons.icon(name, theme.c('text2')), title)
                                  for name, title in [('tv', '电视端登录'), ('tv', '网页登录'), ('sliders', '下载选项')]]
        key = first.icon().cacheKey()
        m.popup(QPoint(40, 40))
        kit.spin()
        geom = m.actionGeometry(first)
        self.assertEqual(m.style().pixelMetric(QStyle.PM_SmallIconSize, None, m), 18)

        def frame(action):
            opt = QStyleOptionMenuItem()
            m.initStyleOption(opt, action)
            return opt.icon.pixmap(QSize(18, 18), m.devicePixelRatioF()).toImage()

        still = frame(second)
        QTest.mouseMove(m, geom.center())
        kit.spin()
        self.assertIs(m.activeAction(), first)
        anim = m._glyph_motion
        anim.setCurrentTime(200)
        self.assertNotEqual(frame(first), still)
        self.assertEqual(frame(second), still)
        QTest.mouseMove(m, m.actionGeometry(sliders).center())
        kit.spin()
        self.assertEqual(anim.name, 'sliders')
        self.assertEqual(frame(first), still)
        self.assertEqual(first.icon().cacheKey(), key)
        self.assertEqual(m.actionGeometry(first), geom)
        m.hide()
        self.assertEqual(anim.state(), QAbstractAnimation.Stopped)

    def test_exclusions(self):
        w = self.win
        for item in (w.nav_new, w.composer.plus, w.sec_headers['video'].plus):
            kit.hover(item)
            self.assertIsNone(getattr(item, '_glyph_motion', None))
        self.assertFalse({'plus', 'folder_plus', 'zoom_in'} & icon_motion.SUPPORTED)
        w._open_settings('general')
        kit.spin()
        for item in w.settings_panel.navs.values():
            kit.hover(item)
            self.assertIsNone(getattr(item, '_glyph_motion', None))
        w.settings_panel.close_panel()
        with mock.patch.object(icon_motion, 'enabled', return_value=False):
            icon_motion.start(w.nav_search, 'search')
            self.assertFalse(icon_motion._playing(w.nav_search, 'search'))

    def test_section_tint(self):
        for platform in ('B站', '百度网盘'):
            row = next(n for n in self.win.sidebar.findChildren(ui.NavItem) if n.platform == platform)
            self.win.side_scroll.ensureWidgetVisible(row)
            kit.spin()
            kit.hover(row)
            row._fade.setCurrentTime(row._fade.duration())
            self.assertEqual(row._glyph_motion.name, row._icon)
            row._glyph_motion.stop()
            shot = row.grab().toImage()
            colors = {shot.pixelColor(x, y).name() for x in range(int(34 * shot.devicePixelRatioF()))
                      for y in range(shot.height())}
            self.assertIn(theme.PLATFORM_COLORS[platform], colors)

    def test_single_pulse(self):
        for item in (self.win.collapse_btn, self.win.folder_btn, self.win.nav_tasks, self.win.chip_sub):
            kit.hover(item)
            pulse = item._glyph_motion
            pulse.setCurrentTime(220)
            changing = item.grab().toImage()
            pulse.setCurrentTime(pulse.duration())
            self.assertEqual(pulse.state(), QAbstractAnimation.Stopped)
            self.assertNotEqual(changing, item.grab().toImage())

    def test_every_section_icon_moves(self):
        """自建分区能选的、内置分区的，移上去都有自己的动效"""
        from app.history import BUILTIN_SECTIONS
        names = set(icons.SECTION_ICONS) | {icon for _, _, icon, _ in BUILTIN_SECTIONS}
        self.assertEqual(names - icon_motion.SUPPORTED, set())

    def test_no_jump(self):
        """每个动效开头、结尾都要和静止的图标对得上，中间要真的在动"""
        def frame(name, t=None):
            im = QImage(48, 48, QImage.Format_Grayscale8)
            im.fill(Qt.white)
            p = QPainter(im)
            p.setRenderHint(QPainter.Antialiasing)
            p.scale(2, 2)
            black = QColor('#000000')
            if t is None:
                icons._renderer(name, black.name(), 1.75).render(p, QRectF(0, 0, 24, 24))
            else:
                p.setPen(QPen(black, 1.75, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                icon_motion.draw(p, name, t, black, 1.75)
            p.end()
            return bytes(im.constBits())

        def apart(a, b):
            return sum(abs(x - y) for x, y in zip(a, b)) / 255

        for name in sorted(icon_motion.SUPPORTED - {'check'}):          # 对勾是从无到有画出来的
            with self.subTest(name):
                still = frame(name)
                near = 26 if name == 'brand_telegram' else 15       # 圆边在动的时候是裁出来的，没有抗锯齿
                self.assertLess(apart(still, frame(name, .001)), near)
                self.assertLess(apart(still, frame(name, .999)), near)
                self.assertGreater(max(apart(still, frame(name, t / 10)) for t in range(1, 10)), 15)

    def test_spark(self):
        """星芒：侧边栏和首页的移上去动一次；解析时转着的、别处的不接鼠标"""
        w = self.win
        for spark in (w.side_spark, w.hero_spark):
            still = spark.grab().toImage()
            kit.hover(spark)
            anim = spark._glyph_motion
            self.assertEqual(anim.name, icon_motion.SPARK)
            for ms in (150, 900):
                anim.setCurrentTime(ms)
                self.assertNotEqual(still, spark.grab().toImage())
            kit.hover(spark)
            self.assertGreaterEqual(anim.currentTime(), 900)            # 指针来回蹭，不从头再来
            anim.setCurrentTime(anim.duration())
            self.assertEqual(still, spark.grab().toImage())
        self.assertIs(w.childAt(w.side_spark.mapTo(w, QPoint(12, 12))), w.side_spark)
        self.assertTrue(titlebar._interactive(w.side_spark, w))         # 不然系统当成标题栏，收不到鼠标
        self.assertFalse(titlebar._interactive(w.brand, w))
        self.assertTrue(ui.Spark(22).testAttribute(Qt.WA_TransparentForMouseEvents))
        for t in (0, icon_motion.SPARK_MS / 1000):
            rays, dip = ui.spark_hover(t)
            self.assertAlmostEqual(dip, 0, 4)
            self.assertEqual({round(k, 4) for k in rays}, {1})

    def test_submenu(self):
        """「移至分区」自己这一行、里面的每一个分区都会动"""
        m = ui.popup_menu(self.win)
        self.addCleanup(m.deleteLater)
        sub = m.addMenu(icons.icon('folder_move', theme.c('text2')), '移至分区')
        self.assertEqual((sub.title(), sub.icon().isNull()), ('移至分区', False))
        item = sub.addAction(icons.icon('heart', theme.c('text2')), '喜欢的')
        for menu, action, name, x in ((m, sub.menuAction(), 'folder_move', 40), (sub, item, 'heart', 400)):
            menu.popup(QPoint(x, x))
            kit.spin()
            QTest.mouseMove(menu, menu.actionGeometry(action).center())
            kit.spin()
            self.assertEqual(menu._glyph_motion.name, name)
            menu.hide()

    def test_search_row(self):
        row = search_panel._Row('film', '灯塔亮起以前', '')
        self.addCleanup(row.deleteLater)
        row.setParent(self.win)
        row.show()
        kit.spin()
        kit.hover(row)
        self.assertEqual(row.icon._glyph_motion.name, 'film')

    def test_only_what_you_see(self):
        """「全部暂停」上千个任务时，滚动区域外面看不见的不放动画，直接是最后的样子"""
        area, box = QScrollArea(self.win), QWidget()
        self.addCleanup(area.deleteLater)
        rows = QVBoxLayout(box)
        items = [ui.IconButton('pause') for _ in range(80)]
        for item in items:
            rows.addWidget(item)
        area.setWidget(box)
        area.resize(120, 200)
        area.show()
        kit.spin()
        for item in items:
            item.set_icon('play')
        moving = [i for i, item in enumerate(items) if icon_motion._playing(item, 'play')]
        self.assertEqual(moving, list(range(len(moving))))
        self.assertTrue(2 < len(moving) < 10, moving)
        self.assertEqual({item._icon for item in items}, {'play'})
        area.hide()

    def test_composer_clear_margin(self):
        box = self.win.composer
        for focus in (False, True):
            if focus:
                box.edit.setFocus()
            else:
                box.edit.clearFocus()
            kit.spin()
            image = box.grab().toImage()
            x = image.width() // 2
            for y in range(1, int((box.INSET - 1) * image.devicePixelRatioF())):
                self.assertEqual(image.pixelColor(x, y), image.pixelColor(x, image.height() - 1 - y))


if __name__ == '__main__':
    kit.main()
