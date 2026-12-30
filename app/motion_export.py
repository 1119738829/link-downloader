"""从本机实况照片提取视频。只在选好的目录新建文件，不改原件。"""
import contextlib
import logging
import os
import tempfile

from PySide6.QtWidgets import QFileDialog, QPlainTextEdit

from . import motion_video, task_files, ui


def _save(source, folder):
    # 写完才知道实际扩展名。同目录临时写入，用系统的不覆盖移动处理同名和并发。
    name = os.path.basename(source)
    stem = name[:-7] if name.lower().endswith('.mp.jpg') else os.path.splitext(name)[0]
    stem = task_files._component(stem, 180) or '实况视频'
    tmp = None
    try:
        with tempfile.NamedTemporaryFile('wb', dir=folder, prefix='.vd-motion-', suffix='.part', delete=False) as out:
            stat = os.fstat(out.fileno())
            tmp, identity = out.name, [stat.st_dev, stat.st_ino]
            ext = motion_video.extract(source, out)
        stamp = task_files.signature(tmp)
        if not stamp or stamp[:2] != identity or not stamp[2] or ext not in ('mp4', 'mov'):
            raise ValueError('没有生成有效的实况视频')
        for n in range(1, 10001):
            target = f'{stem}.{ext}' if n == 1 else f'{stem} ({n}).{ext}'
            try:
                task_files._move_new(tmp, os.path.join(folder, target))
                return target
            except FileExistsError:
                continue
        raise OSError('同名文件过多，请更换保存目录')
    finally:
        if tmp and (task_files.signature(tmp) or [])[:2] == identity:
            with contextlib.suppress(OSError):
                os.remove(tmp)


def _report(win, folder, saved, failed):
    title = f'已提取 {len(saved)} 个实况视频' if saved else '未提取到实况视频'
    if failed and saved:
        title += f'，{len(failed)} 个未提取'
    dlg = ui.Dialog(win.central, title, '原照片未改动。重名视频已自动编号。' if saved else '原照片未改动。', width=550)
    text = QPlainTextEdit()
    text.setReadOnly(True)
    text.setAccessibleName('提取结果')
    text.setPlainText('\n'.join([f'保存目录：{folder}', '', *failed, *saved]))
    text.setFixedHeight(min(250, 94 + 26 * (len(saved) + len(failed))))
    dlg.body.addWidget(text)
    dlg.add_button('关闭')
    if saved:
        dlg.add_button('打开保存目录', 'open', 'primary')
    if dlg.exec() == 'open':
        win.open_dir(folder)


def pick(win):
    paths, _ = QFileDialog.getOpenFileNames(win, '选择实况照片（可多选）', '',
                                            '实况照片 (*.jpg *.jpeg *.heic *.heif *.avif *.livp);;所有文件 (*)')
    if not paths:
        return
    folder = QFileDialog.getExistingDirectory(win, '选择实况视频保存目录', win.settings.download_dir)
    if not folder:
        return
    win.notify(f'正在提取 {len(paths)} 张照片里的实况视频…')
    saved, failed = [], []
    pending = iter(paths)

    def one(source):
        try:
            return True, _save(source, folder)
        except (OSError, ValueError) as e:
            return False, getattr(e, 'strerror', None) or str(e)
        except Exception as e:  # noqa: BLE001 - 单张照片损坏，继续处理其余文件
            logging.getLogger(__name__).warning('无法提取实况视频：%s', type(e).__name__)
            return False, '无法读取动态内容，请重新选择原始照片'

    def next_file():
        # 每次只占用后台队列一个文件的时间，期间还能查询下载历史。
        source = next(pending, None)
        if source is None:
            _report(win, folder, saved, failed)
            return

        def done(result):
            ok, detail = result
            name = os.path.basename(source)
            if ok:
                saved.append(f'{name}  →  {detail}')
            else:
                failed.append(f'未提取 {name}：{detail}')
            next_file()

        win._bg(lambda: one(source), done, '提取实况视频')
    next_file()
