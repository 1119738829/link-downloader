"""最近下载的离屏交互。测试数据和保存的图片都在 guikit 临时目录里。"""
import gc
from pathlib import Path
import types
import unittest
import weakref
from unittest import mock

import guikit as kit
from testkit import needs

if kit.HAVE_QT:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton
    from app import gdrive, library_ui, recent_ui, ui
    from app.widgets import ElidedLabel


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
            retry.assert_called_once_with(self.old.gone['url'], renew=True)
            download.assert_not_called()
        with mock.patch.object(self.win, '_open_recent') as launch:
            kit.step(self.item('旧视频').click, (ui.Dialog, lambda d: self.action(d, '打开').click()))
            self.assertEqual(launch.call_args.args[0]['id'], self.old.here['id'])

    def test_clip_length(self):
        """只下了一段的：时长是这个文件自己的，不是整个视频的。和右键里的「详细信息」一样"""
        self.win.history.add_record('video:clip', '只下了一段', 'B站', '作者', 'https://example.com/test', '1080P] [片段 0m40s-1m10s',
                                    kit.saved_file('片段.mp4'), 1000, meta={'dur': 600, 'vc': 'avc1'})
        self.win._refresh_sidebar()
        kit.settle()

        def look(dlg):
            clip, = [w for w in dlg.findChildren(ElidedLabel) if '完整视频' in w.toolTip()]
            self.assertEqual((clip._full, clip._extra), ('0:30', '（完整视频 10:00）'))
        with mock.patch.object(library_ui, 'probe', lambda *_a, **_k: {**kit.MEDIA, 'dur': 30.0}):
            kit.step(self.item('只下了一段').click, (ui.Dialog, look))

    def test_covers_are_let_go(self):
        """连着谷歌云盘时，每一条都等着显示上传进度：从侧栏里换下去的，封面跟着放掉，不越积越多"""
        busy = {}
        cloud = types.SimpleNamespace(group_state=lambda key: busy.get(key))
        with mock.patch.object(self.win, 'cloud', cloud), mock.patch.dict(self.win._cloud_rec_views, clear=True):
            rows = []
            for i in range(3):
                self.win.history.clear()
                rec = self.win.history.add_record(f'video:{i}', f'第 {i} 批', 'B站', '', 'https://example.com/test', '', kit.saved_file(), 1000)
                self.win._refresh_sidebar()
                kit.settle()
                rows.append(weakref.ref(self.item(f'第 {i} 批').art))
            gc.collect()
            self.assertEqual([r() is not None for r in rows], [False, False, True])
            busy[f'rec:{rec}'] = gdrive.RUNNING, 5, 10, 0, 1, ''               # 还在的那一条照样显示进度
            self.win._cloud_refresh_rec(rec)
            self.assertEqual(self.item('第 2 批').badge, '50%')
            self.assertEqual(list(self.win._cloud_rec_views), [rec])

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
        with mock.patch.object(self.win.settings, 'subfolder', 'platform_uploader'):
            kit.step(self.item('有封面').click, (ui.Dialog, lambda d: self.action(d, '保存封面').click()))
            kit.settle()
        grouped = QImage(str(Path(kit.SAVE, 'B站', '作者', '有封面 [封面].jpg')))
        self.assertEqual((grouped.width(), grouped.height()), (720, 960))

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
