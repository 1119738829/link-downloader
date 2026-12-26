"""最近下载的离屏交互。测试数据和保存的图片都在 guikit 临时目录里。"""
from pathlib import Path
import unittest
from unittest import mock

import guikit as kit
from testkit import needs

if kit.HAVE_QT:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton
    from app import recent_ui, ui


@needs('PySide6')
class RecentTest(unittest.TestCase):
    def setUp(self):
        self.win = kit.start()
        kit.reset()
        kit.blank()
        self.win.set_side_width(260)
        self.old = kit.seed()

    def tearDown(self):
        kit.settle()
        kit.clean('最近下载')

    def item(self, title):
        return next(w for w in self.win.sidebar.findChildren(recent_ui.RecentItem) if w.text() == title and w.isVisible())

    @staticmethod
    def action(dlg, caption):
        return next(b for b in dlg.findChildren(QPushButton) if b.text() == caption)

    def test_width_and_context_menu(self):
        row = self.item('旧视频')
        self.win.side_scroll.ensureWidgetVisible(row)
        kit.settle()
        for width in (260, 239, 240, 200, 360):
            self.win.set_side_width(width)
            kit.spin()
            self.assertEqual(row.thumb.isVisible(), width >= 240)
            self.assertEqual(bool(row.leading_offset), width >= 240)
        self.win._set_collapsed(True)
        self.assertTrue(self.win.collapse_btn.property('sidebarCollapsed'))
        self.win._set_collapsed(False)
        kit.spin()
        self.assertTrue(row.thumb.isVisible())
        with mock.patch.object(self.win, '_item_menu') as menu:
            row.customContextMenuRequested.emit(row.rect().center())
            self.assertEqual(menu.call_args.args[0]['id'], self.old.here['id'])

    def test_drag_and_reset(self):
        row = self.item('旧视频')
        grip = self.win.side_grip
        at = grip.rect().center()
        to = grip.mapToGlobal(at) - QPoint(50, 0)
        QTest.mousePress(grip, Qt.LeftButton, pos=at)
        # 只画拖动区本身，按下时也应完全透明，不能盖住原有分隔线。
        layer = QImage(grip.size(), QImage.Format_ARGB32_Premultiplied)
        layer.fill(Qt.transparent)
        grip.render(layer, renderFlags=grip.RenderFlag.DrawChildren)
        self.assertFalse(any(layer.constBits()))
        QTest.mouseMove(grip, grip.mapFromGlobal(to))
        QTest.mouseRelease(grip, Qt.LeftButton, pos=grip.mapFromGlobal(to))
        kit.spin()
        self.assertEqual(self.win.sidebar.width(), 210)
        self.assertTrue(row.thumb.isHidden())
        QTest.mouseDClick(grip, Qt.LeftButton, pos=at)
        kit.spin()
        self.assertEqual(self.win.sidebar.width(), 260)
        self.assertFalse(row.thumb.isHidden())

    def test_missing_and_open(self):
        def check_missing(dlg):
            self.assertFalse(self.action(dlg, '打开').isEnabled())
            self.assertFalse(self.action(dlg, '保存封面').isVisible())
            self.action(dlg, '重新解析').click()

        with mock.patch.object(self.win, '_reparse_url') as retry, mock.patch.object(self.win.thumbs, '_download') as download:
            kit.step(self.item('文件不在了').click, (ui.Dialog, check_missing))
            retry.assert_called_once_with(self.old.gone['url'])
            download.assert_not_called()
        with mock.patch.object(self.win, '_open_recent') as launch:
            kit.step(self.item('旧视频').click, (ui.Dialog, lambda d: self.action(d, '打开').click()))
            self.assertEqual(launch.call_args.args[0]['id'], self.old.here['id'])

    def test_original_cover(self):
        url = 'https://example.com/cover.jpg'
        self.win.thumbs._store_raw(url, kit.png(720, 960))
        self.win.set_side_width(220)
        self.win.history.add_record('video:cached', '有封面', 'B站', '作者', 'https://example.com/test', '1080p',
                                    kit.saved_file(), 1000, meta={'thumb': url, 'dur': 230, 'vc': 'avc1'})
        self.win._refresh_sidebar()
        kit.settle()
        with mock.patch.object(self.win.thumbs, '_download') as download:
            kit.step(self.item('有封面').click, (ui.Dialog, lambda d: self.action(d, '保存封面').click()))
            kit.settle()
            download.assert_not_called()
        saved = QImage(str(Path(kit.SAVE) / '有封面 [封面].jpg'))
        self.assertEqual((saved.width(), saved.height()), (720, 960))

    def test_local_image_cache(self):
        path = kit.picture()
        self.win.history.add_record('video:picture', '本地图片', 'B站', '', 'https://example.com/image', '',
                                    path, Path(path).stat().st_size)
        self.win._refresh_sidebar()
        kit.settle()
        row = self.item('本地图片')
        row.art.load()
        kit.settle()
        self.assertIsNotNone(row.art.pm)
        covers = self.win.library_covers
        with mock.patch.object(covers, '_find') as extract:
            cached = covers.read_image(covers.key(row.art.rec), row.art.rec, {})
            self.assertFalse(cached.isNull())
            extract.assert_not_called()

    def test_uncached_offline(self):
        self.win.set_side_width(239)
        self.win.history.add_record('video:offline', '离线记录', 'B站', '作者', 'https://example.com/test', '720p',
                                    self.old.gone['filepath'], 1000, meta={'thumb': 'https://example.com/missing.jpg'})
        self.win._refresh_sidebar()
        kit.settle()
        row = self.item('离线记录')
        self.assertFalse(row.art.started)
        with mock.patch.object(self.win.thumbs, '_download') as download:
            kit.step(row.click, ui.Dialog)
            kit.settle()
            self.assertTrue(row.art.finished)
            self.assertIsNone(row.art.pm)
            download.assert_not_called()


if __name__ == '__main__':
    kit.main()
