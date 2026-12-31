"""选集窗口：从合集 / 分P / 播放列表里勾选要下载的作品。

B站 UP 主主页、「我的收藏夹」这类有好几个列表的（col['sources']），顶部多一个下拉框切换列表：
切换时在后台读取（loader(col, key) → entries），在不同列表里勾选的作品会累积起来一起加入解析。
B站 合集里有分P的那几集（entries 带 'group'）：先放一行组名（第几集 + 标题），下面是这一集的各个分P；点组名整集勾选 / 取消。
"""
import re
import threading
from collections import Counter
from time import monotonic

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from .collection import PROFILES, merge_sources, paid_part
from .explain import VERIFY_TIP
from .pixiv import PixivLoginRequired
from .task_files import episode_heading
from .ui import Chip, Combo, Modal, plain_tip
from .widgets import CoverView


def _dur(sec):
    if not sec:
        return ''
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


NEED_PAY = '是付费内容，软件下不了，付费、看广告解锁以后也只能在抖音里看'
_QUICK_PAUSE = '快速查找已暂停，可继续查找或读取剩余全部'
GROUP = Qt.UserRole + 1         # 分P属于第几集（组名那一行也有）；组名那一行的 Qt.UserRole 是 None


class EpisodeDialog(Modal):
    _loaded = Signal(object, object, str, bool)
    _page = Signal(object, object, str, bool)
    _verified = Signal(object, str, str)

    def __init__(self, col, existing_urls=(), parent=None, loader=None, post_loader=None, pixiv_settings=None, verify=None):
        super().__init__(parent)
        self.col = col
        self._pixiv = col.get('platform') == 'Pixiv'
        self._profile = col['kind'] in PROFILES
        self._ks_series = bool(col.get('ks_series'))
        self._mine = col.get('platform') == '抖音' and bool(col.get('private'))
        self._settings = getattr(parent, 'settings', None)
        self._paid_tip = '是付费内容，无法下载' if col.get('platform') == '快手' or col.get('ks_series') else NEED_PAY
        self._pixiv_settings = pixiv_settings
        self._last_public = col.get('source') if self._pixiv and not col.get('private') else None
        self._verified.connect(self._on_verified)
        self._public_auto = True
        self.loader = loader
        self._post_loader = post_loader
        self._ask_verify = verify
        self._reading = None
        self._quick_until = None
        self._page.connect(self._on_page)
        self.finished.connect(self._dismiss)
        self.auto_download = False
        self.selected = []
        self.picked = {}                # url → (第几个列表, 在列表里第几个, entry)：勾选过的（跨列表累积）
        self.existing = set(existing_urls)
        self.entries = col['entries']
        self._loading = None
        self._loaded.connect(self._on_loaded)
        cur = col.get('current', -1)
        self.setWindowTitle('选择作品' if self._pixiv or self._profile or self._mine else '选集')
        self.resize(680, 640)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 12)
        self.head = QLabel()
        self.head.setObjectName('sectionTitle')
        self.head.setWordWrap(True)
        self.head.setTextFormat(Qt.PlainText)
        self._avatar = None
        if self._profile:
            title = QHBoxLayout()
            self._avatar = CoverView(42, 42, radius=21)
            self._avatar.set_placeholder((col.get('title') or '作品')[:1])
            title.addWidget(self._avatar)
            title.addWidget(self.head, 1)
            v.addLayout(title)
        else:
            v.addWidget(self.head)
        self.sources = None
        self.other_posts = None
        self.categories = {}
        self._last_folder = ''
        if self._mine and len(col.get('sources', ())) > 1:
            tabs = QHBoxLayout()
            for category in dict.fromkeys(src.get('kind') or '收藏夹' for src in col['sources']):
                button = Chip(category, checkable=True)
                button.clicked.connect(lambda _, name=category: self._category(name))
                tabs.addWidget(button)
                self.categories[category] = button
            tabs.addStretch(1)
            v.addLayout(tabs)
        if len(col.get('sources') or []) > 1 or self._profile and col.get('sources'):
            self.sources = Combo()
            self._refresh_sources()
            self.sources.setToolTip('公开列表可一起勾选。切入或离开私密收藏时会清空勾选，以免混在一起下载'
                                    if self._pixiv else '换一个列表：在不同列表里勾选的作品会一起加入解析')
            self.sources.currentIndexChanged.connect(self._switch)
            bar = QHBoxLayout()
            bar.addWidget(self.sources, 1)
            if any(s['key'].startswith('opus:') for s in col['sources']):
                self.other_posts = QPushButton()
                self.other_posts.setObjectName('small')
                self.other_posts.clicked.connect(self._switch_posts)
                bar.addWidget(self.other_posts)
            v.addLayout(bar)
        self.posts = None
        if col.get('posts') or self.other_posts or self._profile or self._mine:
            bar = QHBoxLayout()
            self.posts = QLabel()
            self.posts.setWordWrap(True)
            self.posts.setTextFormat(Qt.PlainText)
            bar.addWidget(self.posts, 1)
            self.more = QPushButton('继续读')
            self.all_posts = QPushButton('读取剩余全部')
            self.stop = QPushButton('停止读取')
            self.verify = QPushButton('去验证')
            self.verify.setToolTip(VERIFY_TIP)
            self.verify.clicked.connect(self._verify)
            self.more.clicked.connect(lambda: self._read_posts(False))
            self.all_posts.clicked.connect(lambda: self._read_posts(True))
            self.stop.clicked.connect(self._stop)
            for b in (self.more, self.all_posts, self.stop, self.verify):
                b.setObjectName('small')
                bar.addWidget(b)
            v.addLayout(bar)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索标题…')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        v.addWidget(self.search)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.after_btn = None
        self.bulk_buttons = []
        for text, slot in (('全选', lambda: self._set_all(True)), ('全不选', lambda: self._set_all(False)),
                           ('反选', self._invert), ('当前之后全部', self._after_current)):
            b = QPushButton(text)
            b.setObjectName('small')
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(slot)
            self.bulk_buttons.append(b)
            if text == '当前之后全部':
                self.after_btn = b
                b.setEnabled(cur >= 0)
            bar.addWidget(b)
        bar.addStretch(1)
        self.count = QLabel()
        self.count.setObjectName('meta')
        bar.addWidget(self.count)
        v.addLayout(bar)

        self.list = QListWidget()
        self._thumbs = getattr(parent, 'thumbs', None) if self._pixiv or self._profile or self._ks_series or self.other_posts else None
        if self._thumbs:
            self.list.setIconSize(QSize(42, 46))
            self.list.verticalScrollBar().valueChanged.connect(self._covers)
            self._thumbs.loaded.connect(self._covers)
            if self._avatar and (avatar := col.get('avatar')):
                self._thumbs.loaded.connect(self._on_avatar)
                self._on_avatar(avatar)
                site = 'www.kuaishou.com' if col.get('platform') == '快手' else 'www.douyin.com'
                self._thumbs.request(avatar, f'https://{site}/')
        self.list.setUniformItemSizes(True)
        self.list.itemChanged.connect(self._item_changed)
        self.list.itemDoubleClicked.connect(self._toggle)
        self.list.itemClicked.connect(self._group_clicked)
        v.addWidget(self.list, 1)

        foot = QHBoxLayout()
        self.auto = QCheckBox('解析完自动下载（按输入框下方「清晰度」的设置）')
        if self.posts is not None:
            self.auto.setToolTip('勾选后自动下载整部作品。想单独选图时，请先取消勾选' if self._pixiv else self.auto.text())
            self.auto.setText('解析完自动下载')
            if cur < 0 or self._ks_series:
                self.after_btn.hide()
        self.auto.setChecked(not col.get('private') and not col.get('local_catalog'))
        foot.addWidget(self.auto)
        foot.addStretch(1)
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton('加入解析')
        self.auto.toggled.connect(self._update_count)
        self.ok.setObjectName('primary')
        self.ok.clicked.connect(self._accept)
        for b in (cancel, self.ok):
            b.setCursor(Qt.PointingHandCursor)
            foot.addWidget(b)
        v.addLayout(foot)
        self._fill(self.entries, cur)

    # ------------------------------------------------------------ 列表
    def _on_avatar(self, url):
        if url == self.col.get('avatar'):
            self._avatar.set_avatar(self._thumbs.get(url))
            self._avatar.setCursor(Qt.ArrowCursor)

    def _refresh_sources(self):
        self.sources.blockSignals(True)
        self.sources.clear()
        selected = (self._source() or {}).get('kind')
        for name, button in self.categories.items():
            button.setChecked(name == selected)
        if selected == '收藏夹':
            self._last_folder = self.col.get('source')
        for src in self.col['sources']:
            if self.categories and src.get('kind') != selected:
                continue
            n = src.get('count')
            self.sources.addItem(src['label'] + (f'（{n}）' if n else ''), src['key'])
        self.sources.setCurrentIndex(max(0, self.sources.findData(self.col.get('source'))))
        self.sources.setVisible(self.sources.count() > 1)
        self.sources.blockSignals(False)

    def _category(self, name):
        for label, button in self.categories.items():
            button.setChecked(label == name)
        target = self._last_folder if name == '收藏夹' else ''
        key = target or next(s['key'] for s in self.col['sources'] if s.get('kind') == name)
        self._switch_key(key)

    def _source(self):
        key = self.col.get('source')
        return next((s for s in self.col.get('sources') or [] if s['key'] == key), None)

    def _is_opus(self):
        return self.col.get('source', '').startswith('opus:')

    def _switch_posts(self):
        target = 'up:' if self._is_opus() else 'opus:'
        idx = next((i for i, s in enumerate(self.col['sources']) if s['key'].startswith(target)), None)
        if idx is not None:
            self.sources.setCurrentIndex(idx)

    def _set_head(self, loading=False):
        col = self.col
        src = self._source()
        if self.other_posts:
            self.other_posts.setEnabled(not loading)
            self.other_posts.setText('投稿视频' if self._is_opus() else '图文投稿')
            self.search.setPlaceholderText('搜索图文标题或摘要…' if self._is_opus() else '搜索标题…')
        if self._mine:
            text = '我的抖音收藏夹'
            if src and (not self.categories or src.get('kind') == '收藏夹' and self.sources.count() == 1):
                text += '　·　' + src['label']
            music = src and src.get('kind') == '音乐'
            self.search.setPlaceholderText('搜索曲名或作者…' if music else '搜索标题…')
            for button in self.bulk_buttons:
                button.setVisible(not music and button is not self.after_btn)
            self.auto.setVisible(not music or bool(self.picked))
            self.ok.setVisible(not music or bool(self.picked))
        elif self._profile:
            parts = [col.get('title') or col['kind']]
            for kind in ('合集', '短剧', '收藏夹'):
                if n := sum(s.get('kind') == kind for s in col.get('sources', ())):
                    parts.append(f'{kind} {n}')
            text = '　·　'.join(parts)
        elif src is not None and self.sources is not None:
            text = f'{col["kind"]}：{col.get("title") or "未命名"}　·　{src["label"]}'
        elif col.get('title') and col['kind'] in ('合集', '短剧'):
            text = f'{col["title"]}　·　{col["kind"]}'
        else:
            text = f'{col["kind"]}：{col.get("title") or "未命名"}'
        if self._is_posts():
            self._post_status()
            self.head.setText(text[:100])
            return
        if self.posts is not None:
            self._post_status()
        if loading:
            text += '　（正在读取…）'
        else:
            bad = sum(1 for e in self.entries if e.get('invalid'))
            eps = col.get('episodes')
            if eps and any(e.get('group') for e in self.entries):
                text += f'　（{eps} 集，展开分P后共 {len(self.entries)} 个视频' + (f'，{bad} 个已失效' if bad else '') + '）'
            else:
                text += f'　（共 {len(self.entries)} 个视频' + (f'，{bad} 个已失效' if bad else '') + '）'
            if part := paid_part(self.entries):
                text += '\n' + part + self._paid_tip
            if col.get('note'):
                text += '\n' + col['note']
        self.head.setText(text)

    def _fill(self, entries, cur=-1, start=0):
        self.entries = entries
        self.list.blockSignals(True)
        if not start:
            self.list.clear()
        width = len(str(max([len(entries)] + [e.get('no') or 0 for e in entries])))
        kind = (self._source() or {}).get('kind') or self.col['kind']
        rows = {}
        parts = Counter(e.get('no') for e in entries if e.get('group'))        # 第几集 → 几个分P
        bold = QFont(self.list.font())
        bold.setBold(True)
        for i, e in enumerate(entries[start:], start):
            group = e.get('group')
            if group and (i == 0 or entries[i - 1].get('group') != group or entries[i - 1].get('no') != e.get('no')):
                head = QListWidgetItem(f'{e.get("no") or 0:0{width}d}　{group}　（{parts[e.get("no")]} 个分P，点这里整集勾选）')
                head.setFont(bold)
                head.setFlags(Qt.ItemIsEnabled)
                head.setData(Qt.UserRole, None)
                head.setData(GROUP, e.get('no'))
                self.list.addItem(head)
            mark = '　·　当前' if i == cur else ''
            bad = e.get('invalid')
            num = '　　' if group else f'{e.get("no") or i + 1:0{width}d}　'
            title = e['title']
            if (kind == '短剧' and not e.get('episode')
                    or kind == '分P' and re.match(r'^P[0-9]+(?=\s|$)', title)):
                num = ''  # 缺集号时不能拿列表位置代替
            elif not group and e.get('episode'):
                # 列表可能已去掉失效项或单独出卡的作品，当前行号不是原集号。
                title = episode_heading(title, e['episode'])
                num = ''
            if e.get('paid'):
                num += '付费　'      # 写在标题前面：标题长的，后面的看不见
            text = f'{num}{title}' + (f'　·　{_dur(e.get("duration"))}' if e.get('duration') else '') \
                + ('　·　已失效' if bad else '') + mark
            if self._pixiv or self._profile or self._ks_series or self._mine or e.get('image'):
                meta = [e.get('date')] if self._pixiv else ['图文' if e.get('image') else '视频', e.get('date'), _dur(e.get('duration'))]
                if self._mine and kind in ('音乐', '合集', '短剧'):
                    meta = [kind, e.get('subtitle')]
                text = f'{num}{title}{mark}\n' + '  ·  '.join(s for s in meta if s)
            item = QListWidgetItem(text)
            if self._thumbs and (self._pixiv or self._profile or self._ks_series or e.get('image')):
                item.setSizeHint(QSize(0, 56))
                item.setToolTip(plain_tip(e['title']))
            item.setData(GROUP, e.get('no') if group else None)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if e['url'] in self.picked else Qt.Unchecked)
            item.setData(Qt.UserRole, i)
            if e.get('metadata_only'):
                item.setFlags(Qt.ItemIsEnabled)
                item.setData(Qt.CheckStateRole, None)
                item.setToolTip('仅展示曲目信息')
            elif e['url'] in self.existing or i == cur:
                # 已在解析列表里（包括当前这个）：不重复添加
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip('已经在解析结果里了')
            elif bad:
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip('这个视频已经失效（被删除或下架），没法下载')
            elif e.get('paid'):
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip('这' + self._paid_tip)
            self.list.addItem(item)
            rows[i] = self.list.count() - 1
        self.list.blockSignals(False)
        if cur in rows:
            self.list.scrollToItem(self.list.item(rows[cur]), QListWidget.PositionAtCenter)
        if self.after_btn is not None:
            self.after_btn.setEnabled(cur >= 0)
        self._filter(self.search.text(), start)
        self._set_head()
        self._update_count()

    def _covers(self, *_):
        if not self._thumbs or self._loading or self.list.signalsBlocked() or not self.isVisible():
            return
        if self._pixiv and self.col.get('private'):
            return
        if not (self._pixiv or self._is_opus() or self._profile or self._ks_series):
            return
        site = 'kuaishou.com' if self._ks_series else {'快手主页': 'kuaishou.com', '抖音主页': 'douyin.com'}.get(self.col['kind'])
        referer = f'https://www.{site}/' if site else 'https://www.pixiv.net/' if self._pixiv else 'https://www.bilibili.com/'
        first = self.list.indexAt(self.list.viewport().rect().topLeft()).row()
        for i in range(max(0, first), self.list.count()):
            item = self.list.item(i)
            if item.isHidden():
                continue
            if self.list.visualItemRect(item).top() > self.list.viewport().height():
                break
            index = item.data(Qt.UserRole)
            if index is None:
                continue
            url = self.entries[index].get('thumbnail')
            if url and item.icon().isNull():
                pixmap = self._thumbs.get(url)
                if pixmap:
                    item.setIcon(QIcon(pixmap))
                else:
                    self._thumbs.request(url, referer)

    def _is_posts(self):
        return self.posts is not None and not self._loading and bool(self.col.get('posts'))

    def _can_quick_find(self):
        return self.col.get('source', '').startswith('ksseries:') and self.col['posts']['next'] > 1

    def _post_status(self, message=''):
        cursor = self.col.get('posts') or {}
        on = self._is_posts()
        self.posts.setVisible(on)
        busy = self._reading is not None
        more = on and not busy and bool(cursor.get('next'))
        self.more.setVisible(more)
        self.all_posts.setVisible(more and cursor['next'] > 1)
        self.stop.setVisible(on and busy)
        self.verify.setVisible(on and not busy and bool(cursor.get('verify') and self._ask_verify))
        if not on:
            return
        self.more.setText('快速查找' if self._can_quick_find() else '重试' if cursor['next'] == 1 else '继续读')
        total = cursor['total']
        note = message or ('正在读取…' if busy else cursor.get('note') or self.col.get('note'))
        if 'numbered' in cursor and cursor.get('note'):
            prefix = message or ('正在查找…' if busy else '')
            note = (prefix + ' · ' if prefix else '') + cursor['note']
            total = 0
        if not note and self._pixiv and self.col.get('private'):
            note = '私密收藏单独勾选，离开时清空选择'
        if self._mine and (self._source() or {}).get('kind') == '音乐' and not note:
            note = '仅展示曲目信息'
        part = paid_part(self.entries)
        self.posts.setText(f'已读 {len(self.entries)}' + (f' / {total}' if total else '') + (f' · {note}' if note else '') + (f' · {part}{self._paid_tip}' if part else ''))

    def _stop(self):
        self._reading = None
        self._post_status('已停止')

    def _verify(self):
        """主页读到一半要人机验证：那个网页已经停了，做完也接不上，得重新读"""
        page = self.col['posts']['verify']

        def done():
            self.col['posts'].update(verify='', note='验证做好了。前面读到的可以先勾选下载；要接着往下读，点卡片上的「重新解析」')
            self._post_status()
        self._ask_verify(page, page, done, host=self)

    def _clear_private_items(self):
        # 对话框要到下轮事件循环才销毁。先清空控件和旧请求可能引用的私密条目。
        self.list.clear()
        self.search.setText('')  # clear() 允许 Ctrl+Z 恢复私密收藏中的搜索词
        self.picked.clear()
        self._update_count()
        self.head.clear()
        if self.posts is not None:
            self.posts.clear()
        if self.col.get('private'):
            self.entries.clear()
            self.col.update(entries=[], posts=None)
            self.auto.setChecked(False)
        self.entries = []

    def _dismiss(self, _result):
        self._reading = self._loading = None
        if self._mine:
            self._clear_private_items()
            if self.sources is not None:
                self.sources.clear()
            self.col.update(sources=[], source='')
            return
        if not self._pixiv:
            return
        self._clear_private_items()
        self.existing.clear()
        if not (self.col.get('private') or self.col.get('reload')):
            return
        # 仅在账号仍有效时恢复刚才浏览的公开页。由私密直链进入时没有公开页，须重读主页。
        sources = self.col['sources']
        public = None
        if not self.col.get('reload'):
            public = next((s for s in sources if s['key'] == self._last_public and not s.get('private')
                           and s.get('posts')), None)
        if public:
            self.col.update(source=public['key'], entries=public['post_entries'], posts=public['posts'], private=False)
        else:
            key = next((s['key'] for s in sources if s.get('tab') == 'works'), '')
            self.col.update(source=key, sources=[], entries=[], posts=None, private=False, reload=True)

    def _close_unavailable(self, error, *, login_changed=True):
        # 登录可能在选集打开期间变化。不能让旧账号的列表继续可选。
        if login_changed:
            self.col['reload'] = True
        self.reject()
        notify = getattr(self.parent(), 'notify', None)
        if notify:
            notify(error, 'error')

    def _login_changed(self, exc):
        if self._mine:
            from .douyin_lists import LoginRequired
            return isinstance(exc, LoginRequired)
        return isinstance(exc, PixivLoginRequired)

    def _read_posts(self, read_all):
        if not self._is_posts() or self._reading or not self.col['posts']['next']:
            return
        self._reading = object()
        self._quick_until = monotonic() + 180 if not read_all and self._can_quick_find() else None
        self._post_status()
        self._next_page(self._reading, read_all)

    def _next_page(self, token, read_all):
        if token is not self._reading:
            return
        # 在两批之间看时间，保留刚完成的整批结果和下一批的位置。
        if self._quick_until is not None and monotonic() >= self._quick_until:
            self._reading = None
            self._post_status(_QUICK_PAUSE)
            return
        source, state = self._source(), self.col['posts']
        seen = {e['url'] or e['id'] for e in self.entries}
        load = self._post_loader

        def work():
            login_changed = False
            try:
                rows, cursor = load(source, state, seen)
                result, error = (rows, cursor, read_all), ''
            except Exception as e:  # noqa: BLE001
                result, error = None, str(e) or '读取失败，请重试'
                login_changed = self._login_changed(e)
            try:
                self._page.emit(token, result, error, login_changed)
            except RuntimeError:
                pass   # 已关闭
        threading.Thread(target=work, daemon=True).start()

    def _on_page(self, token, result, error, login_changed=False):
        if token is not self._reading:
            return
        if login_changed:
            self._close_unavailable(error)
            return
        if error:
            self._reading = None
            self._post_status(error)
            return
        rows, cursor, read_all = result
        start = len(self.entries)
        self.entries.extend(rows)
        previous = self.col['posts']['next']
        self.col['posts'] = cursor
        src = self._source()
        if not (self._pixiv and src.get('private')):
            src.update(loaded=len(self.entries), count=cursor['total'])
            if self.other_posts or self._pixiv or self._profile or self._mine:
                src.update(posts=cursor, post_entries=self.entries)
        if self._profile and src.get('kind') == '作者作品' and (items := cursor.pop('sources', None)):
            merge_sources(self.col, items)
            self._refresh_sources()
        if self.col.get('platform') == '快手':
            self.col['note'] = cursor.get('note', '')
            if self._ks_series:
                self.col['episodes'] = cursor['total']
        stalled = (self._profile or self._mine or self.col.get('ks_series')) and cursor['next'] <= previous
        quick = self._quick_until is not None
        again = (read_all or quick) and cursor['next'] and not stalled and not (self._is_opus() and not rows)
        pause = again and quick and cursor.get('quick_pause')
        if again and not pause:
            delay = 50 if self._can_quick_find() else 4000 if self.col.get('platform') == '抖音' else 500
            QTimer.singleShot(delay, self, lambda: self._next_page(token, read_all))
        else:
            self._reading = None
        self._fill(self.entries, self.col.get('current', -1), start=start)
        if pause:
            self._post_status(_QUICK_PAUSE)

    def _switch(self, idx):
        self._switch_key(self.sources.itemData(idx))

    def _switch_key(self, key):
        if key is None or self.loader is None or key == self.col.get('source') and self._loading is None:
            return
        self._reading = None
        token = self._loading = object()
        self.list.setEnabled(False)
        self.ok.setEnabled(False)
        if self._pixiv and self.col.get('private'):
            # 公开来源可能要等很久，不能在它的标签下继续展示私密收藏。
            self._clear_private_items()
        self._set_head(loading=True)
        # switch 会修改字典。旧请求只能写入自己的副本，快速切换 A → B → A 也不会串页。
        snapshot = dict(self.col, sources=[dict(s) for s in self.col['sources']])
        loader = self.loader

        def work():
            login_changed = False
            try:
                entries, error = loader(snapshot, key), ''
            except Exception as e:  # noqa: BLE001
                entries, error = None, str(e) or e.__class__.__name__
                login_changed = self._login_changed(e)
            try:
                self._loaded.emit(token, (key, entries, snapshot), error, login_changed)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_loaded(self, token, result, error, login_changed=False):
        if token is not self._loading:
            return
        if login_changed or (error and self._pixiv and self.col.get('private')):
            self._close_unavailable(error, login_changed=login_changed)
            return
        key, entries, snapshot = result
        self._loading = None
        self.list.setEnabled(True)
        if error:
            self.sources.blockSignals(True)
            self.sources.setCurrentIndex(self.sources.findData(self.col.get('source')))
            self.sources.blockSignals(False)
            if self.categories:
                self._refresh_sources()
            self._set_head()
            self._update_count()
            self.head.setText(f'读取失败：{error}')
            return
        if key != self.col.get('source'):
            if self._pixiv or self._mine or self._profile:
                self.search.setText('')
            elif self.other_posts:
                self.search.clear()
        if self._pixiv and self.col.get('private') != snapshot['private']:
            # 跨过公开 / 私密边界时既不沿用勾选，也不把公开列表的自动下载带到私密收藏。
            self.picked.clear()
            if snapshot['private']:
                self._public_auto = self.auto.isChecked()
                self._last_public = self.col['source']
            self.auto.setChecked(False if snapshot['private'] else self._public_auto)
        self.col.update(source=key, entries=entries, sources=snapshot['sources'], posts=snapshot.get('posts'))
        if self.categories:
            self._refresh_sources()
        if self._profile:
            self.col['note'] = snapshot.get('note', '')
        if self._pixiv:
            self.col['private'] = snapshot['private']
        src = self._source()
        if src is not None and self.sources is not None and not (self._pixiv and src.get('private')):
            src['loaded'] = len(entries)
            i = self.sources.findData(key)
            if i >= 0:
                n = src.get('count') or (0 if src.get('posts') else len(entries))
                self.sources.setItemText(i, src['label'] + (f'（{n}）' if n else ''))
        self._fill(entries)

    def _items(self):
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole) is None or not (it.flags() & Qt.ItemIsEnabled and it.flags() & Qt.ItemIsUserCheckable):
                continue
            if it.isHidden():
                continue
            yield it

    def _sync(self, it):
        i = it.data(Qt.UserRole)
        e = self.entries[i]
        if e.get('metadata_only'):
            return
        if it.checkState() == Qt.Checked:
            index = next((j for j, s in enumerate(self.col.get('sources') or ()) if s['key'] == self.col.get('source')), 0)
            self.picked[e['url']] = (index, i, e)
        else:
            self.picked.pop(e['url'], None)

    def _item_changed(self, it):
        self._sync(it)
        self._update_count()

    def _bulk(self, fn):
        if self._loading:
            return
        self.list.blockSignals(True)
        for it in self._items():
            it.setCheckState(fn(it))
            self._sync(it)
        self.list.blockSignals(False)
        self._update_count()

    def _set_all(self, on):
        self._bulk(lambda it: Qt.Checked if on else Qt.Unchecked)

    def _invert(self):
        self._bulk(lambda it: Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)

    def _after_current(self):
        cur = self.col.get('current', -1)
        self._bulk(lambda it: Qt.Checked if it.data(Qt.UserRole) > cur else Qt.Unchecked)

    def _toggle(self, it):
        if it.data(Qt.UserRole) is not None and it.flags() & Qt.ItemIsEnabled and it.flags() & Qt.ItemIsUserCheckable:
            it.setCheckState(Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)

    def _group_clicked(self, it):
        """点组名：这一集（看得见的）分P全勾上；已经全勾了就全取消"""
        if it.data(Qt.UserRole) is not None:
            return
        key = it.data(GROUP)
        kids = [x for x in self._items() if x.data(GROUP) == key]
        on = any(x.checkState() != Qt.Checked for x in kids)
        self.list.blockSignals(True)
        for x in kids:
            x.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self._sync(x)
        self.list.blockSignals(False)
        self._update_count()

    def _filter(self, text, start=0):
        """按标题搜。组名对上时整集都显示；组里有对上的分P时也显示组名"""
        if self._thumbs:
            QTimer.singleShot(0, self, self._covers)
        text = text.strip().lower()
        self.after_btn.setText('当前之后' if text else '当前之后全部')
        items = [self.list.item(i) for i in range(start, self.list.count())]
        i = 0
        while i < len(items):
            it = items[i]
            if it.data(Qt.UserRole) is None:            # 组名
                j = i + 1
                while j < len(items) and items[j].data(Qt.UserRole) is not None and items[j].data(GROUP) == it.data(GROUP):
                    j += 1
                head_hit = not text or text in it.text().lower()
                shown = False
                for k in range(i + 1, j):
                    show = head_hit or text in items[k].text().lower()
                    items[k].setHidden(not show)
                    shown = shown or show
                it.setHidden(not shown)
                i = j
            else:
                # 例如标题的「第5集」显示成「第05集」后，两种写法都能搜到。
                it.setHidden(bool(text) and text not in it.text().lower()
                             and text not in self.entries[it.data(Qt.UserRole)]['title'].lower())
                i += 1

    def _checked(self):
        # 按列表里的顺序，不管勾的先后（解析、下载都照这个顺序来）
        return [e for _, _, e in sorted(self.picked.values(), key=lambda p: p[:2])]

    def _update_count(self):
        sel = self._checked()
        total = sum(e.get('duration') or 0 for e in sel)
        self.count.setText(f'已选 {len(sel)} 个' + (f'，共 {_dur(total)}' if total else ''))
        action = '解析并下载' if self.auto.isChecked() else '加入解析'
        self.ok.setText(f'{action}（{len(sel)}）' if sel else action)
        self.ok.setEnabled(bool(sel) and not self._loading)

    def _accept(self):
        if self._loading:
            return
        if self._mine or self._pixiv and self.col.get('private'):
            if self.picked:
                self._verify_private()
            return
        self.selected = self._checked()
        self.auto_download = self.auto.isChecked()
        self.accept()

    def _verify_private(self):
        from .pixiv_lists import verify_private
        self._reading = None
        token = self._loading = object()
        if self.posts is not None:
            self._post_status()
        self.head.setText('正在确认抖音登录账号…' if self._mine else '正在确认 Pixiv 登录账号…')
        for control in (self.sources, self.list, self.search, self.auto, self.ok, *self.categories.values(), *self.bulk_buttons):
            if control is not None:
                control.setEnabled(False)
        source, settings = self._source(), self._pixiv_settings

        def work():
            try:
                if self._mine:
                    from . import douyin_lists
                    douyin_lists.verify_mine(self.col, self._settings)
                    uid, error = '', ''
                else:
                    uid, error = verify_private(source, settings), ''
            except Exception as e:  # noqa: BLE001
                if self._mine:
                    uid, error = '', '抖音登录已变化，请重新打开收藏夹'
                else:
                    uid, error = '', str(e) if isinstance(e, PixivLoginRequired) else '未能确认 Pixiv 登录账号，请重新解析主页'
            try:
                self._verified.emit(token, uid, error)
            except RuntimeError:
                pass   # 已关闭
        threading.Thread(target=work, daemon=True).start()

    def _on_verified(self, token, uid, error):
        if token is not self._loading:
            return
        rows = self._checked()
        if self._mine:
            if error:
                self._close_unavailable(error)
                return
            self.selected = rows
            self.auto_download = self.auto.isChecked()
            self.accept()
            return
        if not uid or not self.col.get('private') or not all(e.get('private') for e in rows):
            self._close_unavailable(error or 'Pixiv 账号或列表已变化，请重新解析主页')
            return
        self.selected = [dict(id=e['id'], url=e['url'], private=True, private_account=uid) for e in rows]
        self.auto_download = self.auto.isChecked()
        self.accept()
