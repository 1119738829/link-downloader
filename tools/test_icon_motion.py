"""桌面图标和输入框：用实际控件检查缩放、鼠标命中和静止帧。"""
import unittest
from unittest import mock

import guikit as kit
from testkit import needs

if kit.HAVE_QT:
    from PySide6.QtCore import QAbstractAnimation, QPoint, QRectF, QSize
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QScrollArea, QStyle, QStyleOptionMenuItem, QVBoxLayout, QWidget
    from app import icon_motion, icons, theme, ui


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
        for item in (w.nav_new, w.composer.plus, w.side_spark):
            kit.hover(item)
            self.assertIsNone(getattr(item, '_glyph_motion', None))
        self.assertFalse(w.side_spark._busy)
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
            self.assertIsNone(getattr(row, '_glyph_motion', None))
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
