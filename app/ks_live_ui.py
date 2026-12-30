"""首页快手实况自动补全，手动补全，以及本机接口设置。"""
from dataclasses import replace
import threading

from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QHBoxLayout, QLineEdit, QPlainTextEdit

from . import core, ks_live, ks_request, ks_service, ui
from .ui_kit import button, label


_CONSENT = ('在首页主动解析快手作品时，若图片缺少实况视频，会向第三方接口发送作品链接，包括普通静态图集和单张照片。'
            '接口能看到你的 IP 地址，不会收到登录信息。临时故障最多重试一次。')
_BUILTIN = '内置 BugPk 地址会随项目配置更新，重启后生效。自选地址不会自动更改。'


def permission(win, text):
    if not ks_service.may_contain_share(text):
        return None
    endpoint, auto = ks_service.load()
    return (win._ks_epoch, endpoint) if auto and endpoint else None


def schedule(win, row, video, batch, wanted, ready):
    """仅用于首页主动提交的结果。先查实况再展示下载选项，避免期间误下静图。"""
    info = video.info
    if info.get('vd_ks_supplemented') or not any(not (i.get('live') or {}).get('url') for i in info.get('vd_gallery') or []):
        return False
    epoch, endpoint = batch.ks_approval
    key = str(info.get('vd_ks_photo_id') or info.get('id') or row.url)
    if epoch != win._ks_epoch or key in batch.ks_seen:
        return False
    batch.ks_seen.add(key)
    row.ks_progress = '第三方服务 · BugPk' if endpoint == ks_service.default_endpoint() else '第三方服务 · 自选接口'
    row.status_text = '正在补全快手实况…'
    win._render_result(row)
    win._update_res_label()

    def stopped():
        return not wanted() or epoch != win._ks_epoch or getattr(win, '_shutting_down', False)

    def work():
        try:
            return ks_service.automatic(info, row.url, endpoint, stopped=stopped)
        except Exception:  # noqa: BLE001 - 原解析结果始终可用，避免把接口或响应写入日志
            return info, 0, '自动补全未成功，可点「补全实况」重试。'

    def done(result):
        updated, added, note = result
        if stopped():
            ready(video)
        elif added:
            fresh = replace(video, info=updated)
            core.relist(fresh, win.settings)
            ready(fresh)
        else:
            ready(video, note)

    win._bg(work, done, pool=win._ks_pool)
    return True


def _store(win, endpoint, auto):
    if (endpoint, auto) != ks_service.load():
        ks_service.save(endpoint, auto)
        win._ks_epoch += 1


def _confirm(win, endpoint, share='', *, action, automatic=False, change=''):
    title = '开启自动补全实况？' if automatic else '发送这条作品链接？'
    text = _CONSENT if automatic else '第三方接口会看到下方作品链接和你的 IP 地址，不会收到登录信息。请只使用你信任的接口。'
    if automatic and endpoint == ks_service.default_endpoint():
        text += _BUILTIN
    dialog = ui.Dialog(win.central, title, text + change, width=530)
    dialog.body.addSpacing(6)
    # QLabel 会裁掉连续的长域名，确认时要能查看、选取完整的实际地址。
    for caption, value in (('接口地址', endpoint), ('发送的作品链接', share)):
        if not value:
            continue
        field = QPlainTextEdit(value)
        field.setObjectName('field')
        field.document().setDocumentMargin(1)
        field.setWordWrapMode(QTextOption.WrapAnywhere)
        field.setReadOnly(True)
        field.setAccessibleName(caption)
        metrics = field.fontMetrics()
        lines = min(4, 1 + metrics.horizontalAdvance(value) // 420)
        field.setFixedHeight(metrics.lineSpacing() * lines + 20)
        dialog.body.addWidget(label(caption, 'meta'))
        dialog.body.addWidget(field)
    dialog.add_button('取消')
    # 需要明确点击，不能由输入框上的回车键顺带确认发送。
    dialog.bar.addWidget(button(action, lambda: dialog.finish(True), 'primary'))
    return dialog.exec()


def manage(win):
    """管理已记住的接口，保存本身不联网。"""
    saved, enabled = ks_service.load()
    dialog = ui.Dialog(win.central, '快手实况补全', '关闭自动补全后，仍可从卡片手动使用。清除接口会同时关闭自动补全。', width=530)
    endpoint = QLineEdit(saved)
    endpoint.setPlaceholderText('填写免登录的 HTTPS 接口地址')
    endpoint.setCursorPosition(0)
    auto = QCheckBox('自动补全实况')
    auto.setChecked(enabled)
    warning = label(_CONSENT, 'meta', wrap=True)
    error = label('', 'st_warn', wrap=True)
    error.hide()
    for widget in (endpoint, auto, warning, label(_BUILTIN, 'meta', wrap=True), error):
        dialog.body.addWidget(widget)
    dialog.add_button('取消')

    def save(clear=False):
        try:
            address = '' if clear else ks_request.normalize_endpoint(endpoint.text())
            active = not clear and auto.isChecked()
            if active and (address, active) != (saved, enabled):
                if not _confirm(win, address, action='保存并开启', automatic=True):
                    return
            _store(win, address, active)
        except ValueError as exc:
            error.setText(str(exc))
            error.show()
            dialog._layout()
            return
        dialog.finish(True)

    apply = button('保存', lambda: save(), 'primary')
    dialog.bar.addWidget(apply)

    def restore():
        endpoint.setText(ks_service.default_endpoint())
        endpoint.setCursorPosition(0)
        auto.setChecked(True)

    dialog.left.addWidget(button('恢复默认', restore, 'link'))
    if saved:
        dialog.left.addWidget(button('清除接口', lambda: save(True), 'danger'))

    def changed():
        if enabled:    # 已保存的自动授权不能跟着地址变更。首次填写可先勾选再输入。
            auto.setChecked(False)
        error.hide()
        apply.setEnabled(bool(endpoint.text().strip()))
        dialog._layout()

    endpoint.textChanged.connect(changed)
    auto.toggled.connect(lambda _: error.hide())
    apply.setEnabled(bool(saved))
    dialog.setFocusProxy(endpoint)
    return dialog.exec()


def show(win, row):
    video, run = row.video, row.run
    if row.state != 'ok' or not video:
        return
    info = video.info

    def current():
        return (win.rows.get(row.token) is row and row.state == 'ok' and row.run == run
                and row.video is video and video.info is info)

    if not current():
        return
    dialog = ui.Dialog(win.central, '补全实况', '只为当前作品补上缺少的实况视频。已选图片和已有视频会保留。', width=530)
    tabs = QHBoxLayout()
    group = QButtonGroup(dialog)
    local, remote = ui.Chip('粘贴 JSON', checkable=True), ui.Chip('自选接口', checkable=True)
    for tab in (local, remote):
        group.addButton(tab)
        tabs.addWidget(tab)
    local.setChecked(True)
    tabs.addStretch()
    dialog.body.addSpacing(6)
    dialog.body.addLayout(tabs)
    description = label('', 'meta', wrap=True)
    editor = QPlainTextEdit()
    editor.setObjectName('field')
    editor.setLineWrapMode(QPlainTextEdit.NoWrap)
    editor.setTabChangesFocus(True)
    editor.setFixedHeight(130)
    editor.setPlaceholderText('粘贴该作品的完整 JSON 解析结果')
    endpoint = QLineEdit()
    endpoint.setPlaceholderText('填写免登录的 HTTPS 接口地址')
    saved, enabled = ks_service.load()
    endpoint.setText(saved)
    endpoint.setCursorPosition(0)
    remember = QCheckBox('记住接口')
    remember.setChecked(bool(saved))
    auto = QCheckBox('自动补全实况')
    auto.setChecked(enabled)
    switches = QHBoxLayout()
    switches.addWidget(remember)
    switches.addWidget(auto)
    switches.addStretch()
    message = label('', 'st_warn', wrap=True)
    progress = label('正在补全快手实况…', 'sectionTitle')
    progress.hide()
    for widget in (description, editor, endpoint):
        dialog.body.addWidget(widget)
    dialog.body.addLayout(switches)
    dialog.body.addWidget(progress)
    dialog.body.addWidget(message)
    dialog.add_button('取消')
    start = button('补全实况', name='primary')
    dialog.bar.addWidget(start)
    closed = threading.Event()
    dialog.closed.connect(closed.set)

    def edited():
        start.setEnabled(bool(endpoint.text().strip()) if remote.isChecked() else not editor.document().isEmpty())
        if message.isVisible():
            message.hide()
            dialog._layout()

    def display(error=''):
        online = remote.isChecked()
        description.setText('使用免登录的第三方接口，可在「设置 → 网络与登录」中关闭。' + _BUILTIN if online else
                            '在本机读取，最多 2 MB。请勿粘贴登录信息。')
        progress.hide()
        editor.setVisible(not online)
        for widget in (endpoint, remember, auto):
            widget.setVisible(online)
        for widget in (editor, endpoint, local, remote, remember, auto):
            widget.setEnabled(True)
        edited()
        message.setText(error)
        message.setVisible(bool(error))
        start.setText('下一步' if online else '补全实况')
        dialog.setFocusProxy(endpoint if online else editor)
        if dialog.isVisible():
            dialog._layout()
            dialog.setFocus()

    def done(result, error):
        if closed.is_set():
            return
        if not current():
            dialog.finish()
            win.notify('卡片已更新或移除，未应用本次结果')
            return
        if error:
            display(error)
            return
        updated, added = result
        # 下载中的任务仍使用旧对象。_on_parsed 会追加新卡片并写解析历史，这里只重画原卡。
        fresh = replace(video, info=updated)
        core.relist(fresh, win.settings)
        row.video = fresh
        row.ks_note = ''
        row.hist = []  # 原来只查了静图，重画时重新核对实况文件。
        win._render_result(row)
        win._keep_again(row)
        dialog.finish()
        win.notify(f'已补全 {added} 段实况视频')

    def submit():
        nonlocal saved, enabled
        share = ''
        if remote.isChecked():
            try:
                text, share = ks_request.validate(endpoint.text(), ks_live.source_url(info, row.url))
            except ValueError as e:
                display(str(e))
                return
            active = auto.isChecked()
            change = ''
            if not remember.isChecked():
                action = '仅发送这一次'
                if saved:
                    change = ' 已保存的接口和自动补全设置不会改变。'
            else:
                action = '发送并开启自动补全' if active else '发送并关闭自动补全' if enabled else '发送并记住'
                if saved and text != saved:
                    change = ' 此地址将替换原来记住的接口。'
            if not _confirm(win, text, share, action=action, automatic=active, change=change):
                return
        else:
            text = editor.toPlainText()
            if not text.lstrip('\ufeff \r\t\n').startswith('{'):
                display('请粘贴完整的 JSON 解析结果。要填写地址，请切换到「自选接口」。')
                return
        if closed.is_set() or not current():
            done(None, '')
            return
        if share and remember.isChecked():
            try:
                _store(win, text, auto.isChecked())
                saved, enabled = ks_service.load()
            except ValueError as exc:
                display(str(exc))
                return
        for widget in (editor, endpoint, local, remote, remember, auto, start):
            widget.setEnabled(False)
        message.hide()
        start.setText('正在补全…')
        progress.show()
        dialog._layout()

        def work():
            result, error = None, ''
            try:
                result = ks_live.supplement(info, text, share)
            except ValueError as e:
                error = str(e)
            except Exception:  # noqa: BLE001 - 不把接口地址、作品链接或原文写入日志
                error = '无法读取实况视频，原解析结果已保留'
            if not closed.is_set() and not getattr(win, '_shutting_down', False):
                win.bridge.ui_call.emit(lambda: done(result, error))

        threading.Thread(target=work, name='ks-live', daemon=True).start()

    def remember_changed(on):
        if not on:
            auto.setChecked(False)

    def automatic_changed(on):
        if on:
            remember.setChecked(True)

    def address_changed():
        # 临时改用另一家接口时，授权不能跟过去。也不要清掉原来的偏好。
        if saved:
            remember.setChecked(endpoint.text() == saved)
            auto.setChecked(remember.isChecked() and enabled)
        edited()

    remember.toggled.connect(remember_changed)
    auto.toggled.connect(automatic_changed)
    local.clicked.connect(lambda: display())
    remote.clicked.connect(lambda: display())
    editor.textChanged.connect(edited)
    endpoint.textChanged.connect(address_changed)
    start.clicked.connect(submit)
    display()
    dialog.exec()
