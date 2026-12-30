"""批量画质只预览和返回选择，不写设置，也不开始下载。"""
from collections import Counter

from PySide6.QtWidgets import QHBoxLayout

from . import core, ui
from .config import QUALITY_PREFERENCES
from .ui_kit import label, scroll_area


def _summary(picked, cap, previous):
    groups = Counter((o.res, '原画' if o.original else '高码率' if o.premium else '普通') for o in picked)
    lines = []
    for res in sorted({o.res for o in picked}, reverse=True):
        name = f'{res}p' if res else '分辨率未知'
        counts = [f'{kind} {groups[res, kind]} 个' for kind in ('原画', '高码率', '普通') if groups[res, kind]]
        lines.append(name + '　' + ' · '.join(counts))
    unknown = sum(o.size <= 0 for o in picked)
    total = sum(o.size for o in picked if o.size > 0)
    changed = [(old.size, new.size) for old, new in zip(previous, picked) if old is not new]
    action = f'将调整 {len(changed)} 个' if changed else '与当前选择相同'
    title = f'{len(picked)} 个视频 · {action}'
    if total:
        title += ('\n已知约 ' if unknown else '\n共约 ') + core.fmt_size(total)
    if changed and all(old > 0 and new > 0 for old, new in changed):
        delta = sum(new - old for old, new in changed)
        if delta:
            title += (' · 预计少下 ' if delta < 0 else ' · 预计多下 ') + core.fmt_size(abs(delta))
    if unknown:
        title += f' · {unknown} 个大小未知'
    above = sum(o.res > cap for o in picked) if cap else 0
    if above:
        title += f'\n{above} 个超过上限，已选最低档'
    return title, '\n'.join(lines)


def choose_quality(host, options, caps, initial, save_data, previous):
    dlg = ui.Dialog(host, '批量画质', '只改这批视频，不改默认设置。之后仍可逐个调整。', width=470)
    dlg.body.addSpacing(10)
    row = QHBoxLayout()
    cap = ui.Combo()
    cap.addItem('不限', 0)
    for res in caps:
        cap.addItem(f'{res}p', res)
    cap.setCurrentIndex(1 + caps.index(initial) if initial in caps else 0)
    preference = ui.Combo()
    for save, name in QUALITY_PREFERENCES.items():
        preference.addItem(name, save)
    preference.setCurrentIndex(int(save_data))
    row.addWidget(label('分辨率上限'))
    row.addWidget(cap, 1)
    row.addSpacing(10)
    row.addWidget(preference, 1)
    dlg.body.addLayout(row)
    hint = label('', 'meta', wrap=True)
    dlg.body.addWidget(hint)
    dlg.body.addSpacing(6)
    title = label('', wrap=True)
    dlg.body.addWidget(title)
    details = label()
    area = scroll_area(details)
    dlg.body.addWidget(area)
    dlg.add_button('取消')
    dlg.add_button('应用', 'apply', 'primary')
    choices = []

    def preview():
        limit, save = cap.currentData(), preference.currentData()
        hint.setText('上限内选最高档。同档优先普通版，只有原画也不降档。' if save else
                     '上限内选最高档。同档优先原画或高码率版。')
        choices[:] = [core.pick_by_preference(opts, limit, save) for opts in options]
        heading, lines = _summary([opts[i] for opts, i in zip(options, choices)], limit, previous)
        title.setText(heading)
        details.setText(lines)
        height = details.sizeHint().height()
        details.setMinimumHeight(height)
        area.setFixedHeight(min(130, height + 6))
        if dlg.isVisible():
            dlg.panel.layout().activate()  # 说明或超限提示换行后，先让内层布局重新量高度。
            dlg._layout()

    cap.currentIndexChanged.connect(preview)
    preference.currentIndexChanged.connect(preview)
    preview()
    return choices if dlg.exec() == 'apply' else None
