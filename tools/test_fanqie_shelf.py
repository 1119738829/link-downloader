"""离线验证桌面书架。使用伪造书目和本地图片，不加载账号。"""
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from testkit import sandbox

sandbox()
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app import fanqie, theme
from app.fanqie_shelf_ui import BookshelfDialog
from app.results_page import ResultsPage


def wait_for(predicate):
    until = time.monotonic() + 3
    while not predicate():
        if time.monotonic() > until:
            raise AssertionError('等待书架更新超时')
        QTest.qWait(10)


class ShelfTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        theme.apply(cls.app, 'light')
        data = QByteArray()
        output = QBuffer(data)
        output.open(QIODevice.WriteOnly)
        cover = QImage(225, 300, QImage.Format_RGB32)
        cover.fill(Qt.red)
        assert cover.save(output, 'PNG')
        cls.image = bytes(data), 'png'

    def setUp(self):
        self.win = QWidget()
        self.win.settings = SimpleNamespace(proxy='', novel_epub=True)
        self.books = [dict(title=f'小说第{i}册', group='科幻' if i % 2 else '', cover=f'img{i}',
                           url=f'https://fanqienovel.com/page/{i + 1}') for i in range(52)]
        self.load = self.enterContext(patch.object(fanqie, 'bookshelf', create=True, return_value=dict(
            books=self.books, account='dummy', skipped=1)))
        self.current = self.enterContext(patch.object(fanqie, 'shelf_current', create=True, return_value=True))
        self.cover = self.enterContext(patch.object(fanqie, '_image', return_value=self.image))
        self.dialog = BookshelfDialog(self.win)
        self.dialog.show()
        self.addCleanup(self.dialog.close)

    def pick(self, i):
        w = self.dialog.list
        QTest.mouseClick(w.viewport(), Qt.LeftButton, pos=w.visualItemRect(w.item(i)).center())
        self.assertEqual(w.item(i).checkState(), Qt.Checked)

    def test_visible_covers_search_selection_and_download(self):
        d = self.dialog
        wait_for(lambda: d.list.count() == 52 and d.list.item(0).icon().pixmap(54, 72)
                 .toImage().pixelColor(20, 20).red() == 255)
        self.assertLess(self.cover.call_count, 12)
        self.pick(0)
        d.search.setText('科幻')
        self.assertTrue(d.list.item(0).isHidden())
        self.pick(1)
        d.search.setText('第51册')
        self.assertIn('隐藏的 2 本', d.count.text())
        wait_for(lambda: any(args[0][0][0] == 'img51' for args in self.cover.call_args_list))
        self.assertIn('EPUB', d.download.text())
        d.download.click()
        self.assertEqual(d.selected, [book['url'] for book in self.books[:2]])
        self.assertTrue(d.auto_download)

    def test_refresh_and_account_change(self):
        d = self.dialog
        wait_for(lambda: d.list.count() == 52)
        self.pick(1)
        self.load.side_effect = fanqie.LoginRequired('请重新登录')
        d.refresh.click()
        wait_for(lambda: d.refresh.isEnabled())
        self.load.assert_called_with(self.win.settings, refresh=True)
        self.assertFalse(d.download.isEnabled())
        self.assertEqual(d.list.count(), 0)
        self.load.side_effect = None
        d.refresh.click()
        wait_for(lambda: d.list.count() == 52)
        self.pick(1)
        self.current.return_value = False
        d.parse.click()
        self.assertFalse(d.selected)
        self.assertEqual(d.list.count(), 0)

    def test_empty_retry_and_logout(self):
        d = self.dialog
        wait_for(lambda: d.list.count() == 52)
        self.load.return_value = dict(account='dummy', books=[], skipped=1)
        d.refresh.click()
        wait_for(lambda: d.refresh.isEnabled())
        self.assertIn('暂无', d.message.text())
        self.assertFalse(d.download.isEnabled())
        self.load.return_value = dict(account='dummy', books=self.books, skipped=1)
        d.refresh.click()
        wait_for(lambda: d.list.count() == 52)
        ResultsPage._close_fanqie_shelf(self.win)
        self.assertFalse(d.isVisible())

    def test_menu_passes_only_checked_links(self):
        win = self.win
        win._submit_urls = Mock(return_value=2)
        win.notify = Mock()

        def select(dialog):
            dialog.show()
            wait_for(lambda: dialog.list.count() == 52)
            dialog._toggle(dialog.list.item(1))
            dialog._toggle(dialog.list.item(42))
            dialog.download.click()
            return dialog.result()

        with patch.object(BookshelfDialog, 'exec', select):
            ResultsPage._fanqie_shelf(win)
        win._submit_urls.assert_called_once_with([self.books[1]['url'], self.books[42]['url']],
                                                auto_download=True, from_collection=True)

    def test_txt_parse_and_missing_cover(self):
        d = self.dialog
        wait_for(lambda: d.list.count() == 52)
        d.hide()
        self.win.settings.novel_epub = False
        self.cover.return_value = None
        self.dialog = d = BookshelfDialog(self.win)
        d.show()
        self.addCleanup(d.close)
        wait_for(lambda: d.list.count() == 52)
        self.assertIn('TXT', d.download.text())
        self.pick(0)
        d.parse.click()
        self.assertFalse(d.auto_download)
        self.assertEqual(d.selected, [self.books[0]['url']])


if __name__ == '__main__':
    unittest.main()
