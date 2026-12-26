"""验证设置顶栏拖动、边界、主窗口缩放和关闭。"""
import unittest

import guikit as kit
from testkit import needs

if kit.HAVE_QT:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLabel
    from app import ui


@needs('PySide6')
class SettingsDragTest(unittest.TestCase):
    def setUp(self):
        self.win = kit.start()
        kit.reset()
        kit.blank()
        self.win.resize(1280, 860)
        self.win._open_settings('general')
        kit.settle()
        self.overlay = self.win.settings_panel
        self.head = self.overlay._header
        self.panel = self.overlay.panel
        self.title = self.head.findChild(QLabel, 'panelTitle')
        self.close = self.head.findChild(ui.IconButton)

    def tearDown(self):
        self.overlay.close_panel()
        kit.settle()
        kit.clean('设置拖动')

    def move(self, start, delta):
        # 窗口外的坐标也能用，移动后按新位置换算松手点。
        target = self.head.mapToGlobal(start) + delta
        QTest.mousePress(self.head, Qt.LeftButton, pos=start)
        self.assertEqual(self.head.cursor().shape(), Qt.ClosedHandCursor)
        kit.APP.sendEvent(self.head, QMouseEvent(QEvent.MouseMove, QPointF(start + delta), QPointF(target),
                                                 Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        QTest.mouseRelease(self.head, Qt.LeftButton, pos=self.head.mapFromGlobal(target))
        kit.spin()
        self.assertEqual(self.head.cursor().shape(), Qt.OpenHandCursor)

    def check_header(self):
        for w in (self.title, self.close):
            r = w.rect().translated(w.mapTo(self.overlay, QPoint()))
            self.assertTrue(self.overlay.rect().contains(r), (self.overlay.rect(), r))
            self.assertGreater(r.top(), ui.TITLE_H)
        self.assertIs(self.overlay.childAt(self.close.mapTo(self.overlay, self.close.rect().center())), self.close)

    def test_title_background_and_reopen(self):
        self.assertTrue(self.overlay.property('staticIcons'))
        center = self.panel.pos()
        start = self.title.geometry().center()
        # 通过真实窗口分发事件，确保标题文字不截走按下，拖出原来的顶栏仍能松手。
        window, at = self.win.windowHandle(), self.head.mapTo(self.win, start)
        target = at + QPoint(110, 50)
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, at)
        QTest.mouseMove(window, target)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, target)
        kit.spin()
        self.assertEqual(self.panel.pos(), center + QPoint(110, 50))
        self.assertEqual(self.head.cursor().shape(), Qt.OpenHandCursor)
        self.move(QPoint(200, 20), QPoint(-85, -20))
        self.assertEqual(self.panel.pos(), center + QPoint(25, 30))
        kit.hover(self.head)
        self.assertEqual(self.panel.pos(), center + QPoint(25, 30))
        QTest.keyClick(self.overlay, Qt.Key_Escape)
        self.assertFalse(self.overlay.isVisible())
        self.win._open_settings()
        kit.spin()
        self.assertEqual(self.panel.pos(), center)
        QTest.mouseClick(self.overlay, Qt.LeftButton, pos=QPoint(2, 2))
        self.assertFalse(self.overlay.isVisible())

    def test_edges_and_resize(self):
        self.move(self.head.rect().center(), QPoint(-1600, -900))
        self.assertLess(self.panel.geometry().right(), self.overlay.width() // 2)
        self.check_header()
        self.move(self.title.geometry().center(), QPoint(2400, 1600))
        self.assertGreater(self.panel.x(), self.overlay.width() // 2)
        self.check_header()
        for w, h in ((980, 640), (1550, 990), (990, 670)):
            self.win.resize(w, h)
            kit.spin()
            self.check_header()
        self.move(self.title.geometry().center(), QPoint(-430, -200))
        self.check_header()
        QTest.mouseClick(self.close, Qt.LeftButton)
        self.assertFalse(self.overlay.isVisible())


if __name__ == '__main__':
    kit.main()
