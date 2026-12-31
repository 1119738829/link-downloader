"""抖音主页的合集、短剧，以及登录账号自己的收藏夹。"""
import hashlib
import json
import re
import time
import uuid
from urllib.parse import urlsplit

from . import collection, douyin_posts, login_check


def playlet_heading(info):
    """playlet 分享页也承载普通合集。优先使用官方给的分类前缀，只去掉这一个前缀。"""
    name = ' '.join(str(info.get('playlet_name') or '').split())
    prefix = re.match(r'^(合集|短剧)\s*[·•]\s*', name)
    if prefix:
        return prefix[1], name[prefix.end():]
    return ('合集' if str(info.get('type')) == '10' else '短剧'), name


def avatar(value):
    """头像由另一个进程加载，只交给它抖音图片域名下的 HTTPS 地址。"""
    if not isinstance(value, str) or len(value) > 4096:
        return ''
    try:
        url = urlsplit(value)
        if (url.scheme == 'https' and url.username is None and url.port in (None, 443)
                and re.fullmatch(r'(?:[a-z0-9-]+\.)*(?:douyinpic|douyinstatic|douyincdn|byteimg|pstatp|douyin)\.com', url.hostname or '')):
            return value
    except ValueError:
        pass
    return ''


def profile_sources(data):
    sources = {}
    for row in data['collections'] if isinstance(data.get('collections'), list) else ():
        if not isinstance(row, dict):
            continue
        route, ident = row.get('route'), str(row.get('id') or '')
        if route not in ('mix', 'playlet') or not re.fullmatch('[1-9][0-9]{0,23}', ident):
            continue
        key = f'dy{route}:{ident}'
        kind, title = playlet_heading(dict(playlet_name=row.get('title'), type=row.get('type')))
        if route == 'mix':
            kind = '合集'
        # 同一目录常同时出现在 mix 和 series 下，两者编号相同。后者还标明了是普通合集还是真短剧。
        old = sources.get(ident) or {}
        if old and (old['key'] == key or route == 'mix'):
            continue
        title = title[:120] or old.get('title') or f'抖音{kind}_{ident}'
        count = collection._number(row.get('count')) or old.get('count', 0)
        sources[ident] = dict(key=key, kind=kind, title=title, label=f'{kind} · {title}', count=count)
    return list(sources.values())


def switch(col, key, settings):
    """只在用户选中时读取整份合集，切回作品时沿用主页已读页。"""
    src = next((s for s in col.get('sources', ()) if s['key'] == key), None)
    if src is None:
        raise RuntimeError('没有这个抖音列表')
    if col.get('private'):
        if src.get('session') != col.get('session'):
            raise LoginRequired(_EXPIRED)
        if src.get('posts') and 'post_entries' in src:
            verify_mine(col, settings)
            rows, state = src['post_entries'], src['posts']
        else:
            first = _session(col['session']).get(key, 1, settings)
            rows, state = _favorite_rows(src, first, 1, set())
        col.update(source=key, entries=rows, posts=state)
        return rows
    if key.startswith('douyin:') and 'post_entries' in src:
        col.update(source=key, entries=src['post_entries'], posts=src['posts'])
        return col['entries']
    match = re.fullmatch(r'dy(mix|playlet):([1-9][0-9]{0,23})', key)
    if not match:
        raise RuntimeError('抖音列表已过期，请重新解析主页')
    from . import core
    route, ident = match.groups()
    if src.get('playlet'):
        route = 'playlet'
    flat = core.Parser._flat(f'https://www.iesdouyin.com/share/{route}/detail/{ident}/', settings)
    if str(flat.get('id')) != ident or flat.get('vd_kind') not in ('合集', '短剧'):
        raise RuntimeError('抖音返回的列表与选中的合集不符，请重新解析主页')
    full = collection.from_playlist(flat)
    if not full:
        raise RuntimeError('这个抖音合集没有可查看的作品')
    rows = full['entries']
    title = full.get('title') or src.get('title') or full['kind']
    src.update(kind=full['kind'], title=title, label=f"{full['kind']} · {title}", resolved=True,
               count=collection._number(flat.get('playlist_count')) or src.get('count') or len(rows))
    col.update(source=key, entries=rows, posts=None)
    return rows


_MINE = douyin_posts.HOME + 'self?showTab=favorite_collection'
_EXPIRED = '抖音收藏夹已关闭，请重新打开我的收藏'
_CATEGORIES = {'music': '音乐', 'mix': '合集', 'series': '短剧'}


class LoginRequired(RuntimeError):
    """收藏夹不能继续展示，调用方也要清除已勾选的内容。"""


def _login(settings):
    from . import core, secure_store
    from .config import Settings
    core.yt()  # 在线更新过的内核要先由项目入口核对，再导入它的 CookieJar
    from yt_dlp.cookies import YoutubeDLCookieJar
    try:
        # 同 core.new_ydl 的登录优先级。只读本地登录，不启动下载会话，也不回写 cookies.txt。
        settings = settings or Settings()
        external = ()
        if settings.cookie_mode == 'browser' and settings.cookie_browser:
            external = core.browser_mode_cookies(settings.cookie_browser)
        elif settings.cookie_mode == 'file' and settings.cookie_file:
            try:
                with open(settings.cookie_file, encoding='utf-8-sig', errors='replace') as f:
                    external = secure_store.parse_cookies(f.read())
            except OSError:
                pass
        jar = YoutubeDLCookieJar()
        for cookie in (*external, *core.folder_cookies()):
            if cookie.domain.lstrip('.') in ('douyin.com', 'www.douyin.com'):
                jar.set_cookie(cookie)
        rows = jar.get_cookies_for_url(_MINE)
    except Exception:  # noqa: BLE001 - 不能把文件路径、浏览器底层报错当成登录提示
        raise LoginRequired('抖音登录暂时不可用，请检查「网站登录」') from None
    active = {c.value for c in login_check.login_cookies('douyin.com', rows) if c.value.strip()}
    if not active:
        raise LoginRequired('请先在「网站登录」里登录抖音，再打开我的收藏')
    if len(active) != 1:
        raise LoginRequired('抖音登录信息不一致，请在「网站登录」里重新登录')
    # 标记只在当前网页对象内比较。选集列表和两端传递的翻页状态都不带登录标记。
    mark = hashlib.sha256(active.pop().encode()).digest()
    return rows, mark


def _session(key):
    with douyin_posts._lock:
        page = douyin_posts._pages.get(key)
    if not isinstance(page, _Favorites) or not page.tab:
        raise LoginRequired(_EXPIRED)
    return page


def verify_mine(col, settings=None):
    if not col.get('private') or col.get('platform') != '抖音':
        raise LoginRequired(_EXPIRED)
    _session(col.get('session')).check(settings)
    return True


def close(col):
    if col and col.get('private') and col.get('platform') == '抖音':
        douyin_posts._close(col.get('session'))


class _Favorites(douyin_posts._Page):
    def __init__(self, settings, cookies, mark):
        self.settings, self.mark = settings, mark
        self.pages, self.sources = {}, {}
        try:
            super().__init__(uuid.uuid4().hex, None, cookies, url=_MINE, observer=FAVORITES)
        except Exception:  # noqa: BLE001
            raise RuntimeError('无法打开抖音收藏页，请检查浏览器或系统 WebView') from None

    def close(self):
        self.mark = self.settings = None
        self.pages.clear()
        self.sources.clear()
        try:
            super().close()
        except Exception:  # noqa: BLE001 - 网页可能已销毁，底层报错不能带出私人内容
            pass

    def check(self, settings=None):
        if not self.tab or not self.mark:
            raise LoginRequired(_EXPIRED)
        try:
            _, mark = _login(settings or self.settings)
            if self.mark != mark or (self.tab is douyin_posts.phone and not self.tab.verifyFavoriteLogin(self.key)):
                raise LoginRequired('抖音登录已更换，请重新打开我的收藏')
            if not self.tab:
                raise LoginRequired(_EXPIRED)
        except Exception:
            douyin_posts._close(self.key)
            raise

    def get(self, key, number, settings=None):
        from .extractors import _douyin_pace
        with self.lock:
            self.check(settings)
            if settings is not None:
                self.settings = settings
            pages = self.pages.get(key, ())
            if 1 <= number <= len(pages):
                return pages[number - 1]
            if number != len(pages) + 1 or (self.sources and key not in self.sources):
                raise RuntimeError('收藏夹的翻页位置已变化，请重新打开')
            if self.timer:
                self.timer.cancel()
            try:
                if self.pages:
                    _douyin_pace.wait(page=True)
                self.asked = time.monotonic()
                js = FAVORITE_PAGE.replace('__KEY__', json.dumps(key)).replace('__PAGE__', str(number))
                try:
                    data = self.poll(js)
                except Exception:  # noqa: BLE001 - 网页组件的报错可能带私人内容
                    douyin_posts._close(self.key)
                    raise LoginRequired('无法继续读取抖音收藏，请重新打开') from None
                self.check()
                block = data.get('block')
                if block in ('login', 'verify', 'limit'):
                    douyin_posts._close(self.key)
                    if block == 'verify':
                        from . import human_check
                        if human_check.refused(_MINE, self.asked, self.opened):
                            _douyin_pace.blocked = time.monotonic() + _douyin_pace.REST
                        raise LoginRequired('抖音收藏夹要求人机验证，请在「网站登录」里完成验证后再打开')
                    raise LoginRequired(douyin_posts._MESSAGES[block].replace('抖音主页', '抖音收藏夹'))
                if block or data.get('key') != key:
                    raise RuntimeError('抖音没有返回当前收藏夹，请稍后再试')
                self.pages.setdefault(key, []).append(data)
                return data
            finally:
                if self.tab:
                    self.expire_later()


def _folders(data, session):
    def source(key, title, count=0, kind='收藏夹'):
        label = f'收藏夹 · {title}' if kind == '收藏夹' else title
        return dict(key=key, label=label, kind=kind, title=title, count=collection._number(count),
                    session=session, private=True)

    out = {'dyfav:all': source('dyfav:all', '视频', data.get('total'), '视频')}
    for folder in data['folders'] if isinstance(data.get('folders'), list) else ():
        if not isinstance(folder, dict):
            continue
        ident = str(folder.get('id') or '')
        if not re.fullmatch('[1-9][0-9]{0,23}', ident):
            continue
        key = 'dyfolder:' + ident
        title = ' '.join(str(folder.get('title') or '').split())[:120] or '未命名收藏夹'
        out.setdefault(key, source(key, title, folder.get('count')))
    for category, title in _CATEGORIES.items():
        if category in (data.get('categories') or ()):
            key = 'dyfav:' + category
            out[key] = source(key, title, kind=title)
    return out


def post_page(source, cursor, seen, proxy=None):
    page = _session(source.get('session'))
    key, number = source['key'], cursor.get('next', 1)
    if not number:
        return [], cursor
    if cursor.get('source', key) != key or key not in page.sources or type(number) is not int or number < 1:
        raise RuntimeError('没有这个抖音收藏夹')
    return _favorite_rows(source, page.get(key, number), number, seen, collection._number(cursor.get('empty')))


def _category_rows(category, data, seen):
    """收藏的合集、短剧由现有解析器按需打开，音乐分类只提供歌曲名和作者。"""
    rows, known = [], set(seen)
    for item in data.get('items') or ():
        if not isinstance(item, dict):
            continue
        ident = str(item.get('id') or '')
        if not re.fullmatch('[1-9][0-9]{0,23}', ident):
            continue
        title = ' '.join(str(item.get('title') or '').split())
        subtitle = ' '.join(str(item.get('subtitle') or '').split())[:120]
        if category == 'music':
            url = ''
        else:
            route = 'mix' if category == 'mix' else 'playlet'
            url = f'https://www.iesdouyin.com/share/{route}/detail/{ident}/'
            title = playlet_heading({'playlet_name': title})[1]
        if (url or ident) in known:
            continue
        known.add(url or ident)
        entry = dict(id=ident, title=title[:200] or _CATEGORIES[category], subtitle=subtitle, url=url)
        if category == 'music':
            entry['metadata_only'] = True
        rows.append(entry)
    return rows


def _favorite_rows(source, data, number, seen, empty=0):
    category = source['key'].removeprefix('dyfav:')
    if category in _CATEGORIES:
        rows = _category_rows(category, data, seen)
    else:
        rows = douyin_posts._rows(None, data, seen, remember=False)
    total = collection._number(data.get('total')) or source['count']
    state = dict(source=source['key'], next=number + 1 if data.get('more') else 0, total=total, note='')
    # 网页只接收新游标的页，失效、隐藏和跨页重复的作品可能占满一页。限制「读取剩余全部」空转。
    if not rows:
        if not state['next']:
            state['note'] = '已读完，没有更多可查看的收藏' if seen else '这个分类暂时没有可查看的收藏'
        elif empty + 1 >= 3:
            state.update(next=0, note='连续三页没有新内容，已停止读取')
        else:
            state.update(empty=empty + 1, note='这一页没有新内容，可以继续读')
    return rows, state


def mine(settings):
    cookies, mark = _login(settings)
    from .extractors import _douyin_pace, _look_around
    _look_around()
    _douyin_pace.wait(page=True)
    page = _Favorites(settings, cookies, mark)
    douyin_posts._register(page)
    try:
        key = 'dyfav:all'
        first = page.get(key, 1)
        page.sources = _folders(first, page.key)
        rows, state = _favorite_rows(page.sources[key], first, 1, set())
        return dict(kind='我的收藏', title='我的抖音收藏', platform='抖音', current=-1, source=key, private=True,
                    entries=rows, posts=state, sources=list(page.sources.values()), session=page.key)
    except Exception:
        douyin_posts._close(page.key)
        raise


# 只旁观「我」页自己加载的各类收藏。用请求中的夹编号、起始游标归类，避免迟到的另一夹串入。
FAVORITES = r"""
(() => {
  if (top !== self || location.hostname !== 'www.douyin.com' || !/^\/user\/self\/?$/.test(location.pathname)) return;
  const state = window.__ldFavorites = {folders:new Map(), pages:new Map(), categories:new Map(), offsets:new Map(), folder:''};
  const id = x => typeof x === 'string' && /^[1-9]\d{0,23}$/.test(x) || Number.isSafeInteger(x) && x > 0 ? String(x) : '';
  const endpoints = new Map([
    ['collects/list', 'folders'], ['collects/video/list', 'folder'], ['aweme/listcollection', 'all'],
    ['music/listcollection', 'music'], ['mix/listcollection', 'mix'], ['series/collections', 'series']
  ]);
  const label = {all:'视频', music:'音乐', mix:'合集', series:'短剧', folder:'收藏夹'};
  function summaries(kind, data) {
    if (kind === 'music') return (data.mc_list || []).map(row => {
      const m = row?.music || row?.music_info || row;
      return {id:id(m?.id_str || m?.mid || m?.music_id || m?.id), title:m?.title, subtitle:m?.author};
    });
    if (kind === 'mix') return (data.mix_infos || []).map(m => ({
      id:id(m?.mix_id), title:m?.mix_name, subtitle:m?.author?.nickname
    }));
    const series = Array.isArray(data.series_infos) ? data.series_infos : data.series_info;
    if (kind === 'series') return (Array.isArray(series) ? series : []).map(s => ({
      id:id(s?.series_id), title:s?.series_name, subtitle:s?.author?.nickname
    }));
    return (data.aweme_list || []).filter(a => id(a?.aweme_id) && !a.is_ads && !a.status?.is_delete &&
      !a.status?.is_prohibited && !a.status?.private_status && !a.status?.part_see).map(a => ({
        id:id(a.aweme_id), title:a.desc, time:a.create_time, image:!!a.images?.length, duration:a.video?.duration || a.duration,
        cover:a.video?.cover?.url_list?.[0] || a.images?.[0]?.url_list?.[0],
        fee:{is_charge_series:a.is_charge_series, series_paid_info:a.series_paid_info,
          charge_info:{is_charge_content:a.charge_info?.is_charge_content},
          entertainment_product_info:{is_charge_video_origin:a.entertainment_product_info?.is_charge_video_origin,
            market_info:{limit_free:{in_free:a.entertainment_product_info?.market_info?.limit_free?.in_free}}}}
      }));
  }
  function read(kind, url, status, data, bodyCursor) {
    if (status === 403 || data?.status_code === 2154) { state.block='verify'; return; }
    if (status === 401 || data?.status_code === 8) { state.block='login'; return; }
    if (status === 429) { state.block='limit'; return; }
    if (!data || status !== 200 || data.status_code) {
      const msg = data?.status_msg || '';
      state.block = /登录/.test(msg) ? 'login' : /频繁/.test(msg) ? 'limit' : /验证/.test(msg) ? 'verify' : 'failed';
      return;
    }
    if (kind === 'folders') {
      for (const f of data.collects_list || []) {
        // 网页的数值编号超过了 JS 安全整数范围，必须优先取字符串。
        const fid = id(f?.collects_id_str || f?.collects_id);
        if (fid) state.folders.set(fid, {id:fid, title:f.collects_name, count:f.total_number});
      }
      state.listed = true;
      state.folderMore = !!data.has_more;
      return;
    }
    const fid = id(url.searchParams.get('collects_id'));
    if (kind === 'folder' && !fid || kind !== 'folder' && fid) return;
    const key = fid ? 'dyfolder:' + fid : 'dyfav:' + kind;
    const pages = state.pages.get(key) || [];
    // 视频大类是表单 POST，其他类别用网址中的 cursor。网页首屏可能自动加载两页。
    const offset = url.searchParams.get('cursor') || bodyCursor || '0';
    state.offsets.set(key, offset);
    if (pages.some(page => page.offset === offset)) return;
    const items = summaries(kind, data).filter(item => item.id);
    pages.push({offset, items, more:!!data.has_more, total:data.total || data.total_count});
    state.pages.set(key, pages);
  }
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function(...args) {
    const bodyCursor = typeof args[0] === 'string' ? args[0].match(/(?:^|&)cursor=(\d+)(?:&|$)/)?.[1] : '';
    this.addEventListener('load', function() {
      try {
        if (!/^\/user\/self\/?$/.test(location.pathname)) return;
        const url = new URL(this.responseURL);
        if (url.protocol !== 'https:' || !/(^|\.)douyin\.com$/.test(url.hostname)) return;
        const kind = endpoints.get(url.pathname.match(/^\/aweme\/v1\/web\/([a-z/]+)\/$/)?.[1]);
        if (!kind) return;
        let data;
        try { data = this.responseType === 'json' ? this.response : JSON.parse(this.responseText); } catch (_) {}
        read(kind, url, this.status, data, bodyCursor);
      } catch (_) {}
    }, {once:true});
    return send.apply(this, args);
  };

  // 目录只能通过网页上可见的只读标签打开。不要点到作品的「收藏」按钮或夹的编辑菜单。
  const text = n => n.innerText?.trim() || '';
  const shown = n => n && n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden';
  const selected = n => n?.getAttribute('aria-selected') === 'true';
  function press(node) {
    if (!shown(node) || node.closest('a,button,[role=button],input') || node.isContentEditable) return;
    const r = node.getBoundingClientRect();
    if (!node.contains(document.elementFromPoint(r.left+r.width/2, r.top+r.height/2))) {
      if (r.top < 0 || r.bottom > innerHeight) node.scrollIntoView({block:'center', behavior:'instant'});
      return;
    }
    if (Date.now() - state.clickAt < 1200) return;
    state.clickAt = Date.now();
    state.moved = '';
    node.click();
    return true;
  }
  function move(node, target) {
    if (!node || state.moved === target || Date.now() - state.moveAt < 1500) return;
    state.moved = target;
    state.moveAt = Date.now();
    let area = node;
    while (area && !(area.scrollHeight > area.clientHeight+1 && /auto|scroll/.test(getComputedStyle(area).overflowY))) {
      area = area.parentElement;
    }
    area = area || document.scrollingElement;
    if (area) area.scrollTo({top:area.scrollHeight, behavior:'instant'});
  }
  state.select = (chosen, n) => {
    const tabs = Array.from(document.querySelectorAll('[data-tabkey][role=tab]'));
    const fav = tabs.find(t => /^收藏[\s\d.万+]*$/.test(text(t)) &&
      Array.from(t.parentElement.children).some(s => /^喜欢[\s\d.万+]*$/.test(text(s))));
    if (fav && !selected(fav)) { state.folder = ''; press(fav); return; }
    const video = tabs.find(t => text(t) === label.all &&
      Array.from(t.parentElement.children).some(s => [label.folder, label.music, label.mix, label.series].includes(text(s))));
    if (!video) return;
    const menu = Array.from(video.parentElement.children);
    for (const [kind, name] of Object.entries(label)) {
      const tab = menu.find(t => text(t) === name);
      if (tab) state.categories.set(kind, tab);
    }
    const [prefix, ident] = chosen.split(':');
    if (chosen === 'dyfolder:list' && state.listed && !state.folderMore) return;
    const kind = prefix === 'dyfolder' ? 'folder' : ident;
    const tab = state.categories.get(kind);
    if (!tab) return;
    if (!selected(tab)) { state.folder = ''; press(tab); return; }
    if (kind === 'folder') {
      if (!state.listed) return;
      const nodes = Array.from(document.querySelectorAll('ul > li > div > div > div > p[tabindex]')).filter(shown);
      if (chosen === 'dyfolder:list') {
        if (state.folderMore) move(nodes.at(-1), 'folders:' + state.folders.size);
        return;
      }
      const folder = state.folders.get(ident);
      if (!folder) return;
      if (state.folder !== chosen) {
        // 同名收藏夹要同时核对顺序，最后还要核对官方请求里的编号。
        const i = [...state.folders.keys()].indexOf(ident);
        const name = (folder.title || '').trim();
        if (name && nodes[i] && text(nodes[i]) === name && press(nodes[i])) state.folder = chosen;
        return;
      }
    }
    // 翻页依据选中标签与实际点击的夹。预加载和其他夹的迟到回包只能更新各自的游标。
    if (n > 1) move(tab, chosen + ':' + n + ':' + state.offsets.get(chosen));
  };
})();
"""

FAVORITE_PAGE = r"""
(() => {
  const chosen = __KEY__, n = __PAGE__, state = window.__ldFavorites;
  if (location.hostname !== 'www.douyin.com' || !/^\/user\/self\/?$/.test(location.pathname) || !state) return '';
  const t = document.body?.innerText || '';
  const visible = node => node && node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden';
  if (/安全验证|验证码中间页/.test(document.title) || /请完成下列验证|拖动滑块完成|请完成人机验证/.test(t) ||
      visible(document.querySelector('#captcha_container iframe,iframe[src*="captcha"]'))) state.block = 'verify';
  else if (/访问过于频繁|操作太频繁/.test(t)) state.block = 'limit';
  else if (/请先登录|登录后才可查看收藏|登录后查看收藏|扫码登录/.test(t)) state.block = 'login';
  if (state.block) return JSON.stringify({block:state.block});
  const first = chosen === 'dyfav:all' && n === 1;
  const pages = state.pages.get(chosen), page = pages?.[n - 1];
  if (!page) { state.select(chosen, n); return ''; }
  if (first) {
    state.select('dyfolder:list', 1);
    if ((!state.listed || state.folderMore) && (state.categories.has('folder') || performance.now() < 5500)) return '';
  }
  if (n > 1 && pages?.[n - 2]) delete pages[n - 2].items;
  return JSON.stringify({key:chosen, items:page.items, more:page.more, total:page.total,
    ...(first ? {folders:[...state.folders.values()], categories:[...state.categories.keys()]} : {})});
})()
"""
