"""抖音作者主页。只读网页自己显示的作品，每次用户要下一页才滚动一次。
网页的列表里本来就有每个视频的全部信息和各档清晰度：顺手记下来，勾选以后一个一个解析时，不用再去问分享页、打开作品的网页（X-193）。"""
import datetime
import json
import logging
import re
import threading
import time
import uuid

from . import human_check

HOME = 'https://www.douyin.com/user/'
SELF_TIP = '个人页面不能当作公开作者主页解析。请从「我的抖音收藏夹」进入，或粘贴公开作者主页链接'
# 安卓启动时交给系统 WebView。电脑由独立的浏览器标签页读取。
phone = None
_lock = threading.RLock()
_pages = {}
_IDLE = 300
_MESSAGES = {
    'self': SELF_TIP,
    'login': '抖音主页需要登录才能查看更多，请在「网站登录」里登录抖音后重新解析',
    'verify': '抖音主页要求人机验证，已停止读取。点「去验证」，自己在网页里点一下再接着来',
    'limit': '抖音主页访问过于频繁，已停止读取，请稍后再试',
    'blank': '抖音主页返回空白或异常数据，可能触发了访问限制，已停止读取，请稍后再试',
    'private': '抖音主页是私密账号或作品不可见',
    'empty': '抖音主页没有公开作品',
    'timeout': '抖音主页没有返回更多作品，已停止读取，请稍后重新解析',
    'expired': '抖音主页的网页已经关了。前面读到的可以先勾选下载；要接着往下读，点卡片上的「重新解析」',
    'failed': '抖音主页暂时无法读取，请稍后重试',
}


def glide():
    """怎么往下滚：手机上没有显示出来的网页组件，慢慢滚（smooth）是不会动的，要直接跳过去"""
    return 'smooth' if phone is None else 'instant'


def _page_script(uid, number):
    return POLL.replace('__PAGE__', str(number)).replace('__GLIDE__', glide()).replace('__UID__', json.dumps(uid))


def login_lines(cookies):
    """软件里存的抖音登录 → 手机的网页组件认的写法（和网站发的 Set-Cookie 一样），一行一条，表示登录的那条排在最前。
    没登录的：刚在分享页做过人机验证，就给那时候领到的访客编号；别的是空的"""
    from .login_check import SITES
    names, now = SITES['douyin.com'][2], time.time()
    # __ac_…、msToken 网站随时换新的，存下来的早就过时了
    rows = sorted((c for c in cookies or () if c.domain.lstrip('.') in ('douyin.com', 'www.douyin.com') and c.name and c.value
                   and not c.name.startswith(('__ac_', 'msToken'))), key=lambda c: c.name not in names)
    if not rows or rows[0].name not in names:
        done = {(c.name, c.value) for c in human_check.cookies(human_check.DOUYIN) if c.name in human_check.VISITOR}
        rows = sorted((c for c in rows if (c.name, c.value) in done), key=lambda c: human_check.VISITOR.index(c.name))
    return '\n'.join(f'{c.name}={c.value}; Path={c.path or "/"}' + (f'; Domain={c.domain}' if c.domain_specified else '') +
                     (f'; Max-Age={int(c.expires - now)}' if c.expires else '') + ('; Secure' if c.secure else '') +
                     ('; HttpOnly' if c.has_nonstandard_attr('HttpOnly') else '') for c in rows)


def _close(key):
    with _lock:
        page = _pages.pop(key, None)
    if page:
        page.close()


def _register(page):
    with _lock:
        if len(_pages) >= 3:
            _close(next(iter(_pages)))
        _pages[page.key] = page


class _Page:
    """停止读取时界面丢弃迟到的结果。保留最近一页，再点继续不会跳页或重复滚动。"""
    def __init__(self, key, uid, cookies, *, url='', observer=''):
        self.key, self.uid = key, uid
        self.lock = threading.Lock()
        self.last, self.data = 0, {}
        self.opened = self.asked = time.monotonic()     # 什么时候打开的；最近一次往下翻是什么时候
        url, observer = url or HOME + uid, observer or OBSERVE
        if phone is None:
            from . import webpage
            self.tab = webpage.PostsTab(url, cookies, observer)
        else:
            self.tab = phone
            if not phone.openPosts(key, url, observer, login_lines(cookies)):
                raise RuntimeError('抖音主页需要能正常打开网页的系统 WebView，请更新后重试')
        self.timer = None

    def close(self):
        if self.timer:
            self.timer.cancel()
        self.release()

    def release(self):
        tab, self.tab = self.tab, None
        if tab:
            tab.closePosts(self.key)

    def poll(self, js, *, delay=.4):
        left = 22
        while left > 0 and self.tab:
            start = time.monotonic()
            raw = self.tab.readPosts(self.key, js)
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
            time.sleep(delay)
            left -= min(time.monotonic() - start, 4)        # 手机切到后台，网页和这里会一起停住：停住的那段不算
        return {'block': 'timeout' if self.tab else 'expired'}

    def expire_later(self):
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(_IDLE, _close, args=(self.key,))
        self.timer.daemon = True
        self.timer.start()

    def read(self, number):
        with self.lock:
            if number > 1:
                from .extractors import _douyin_pace, _look_around
                _look_around()              # 换了网络以后只点「下一页」，没有解析别的。停止以后再接着读，拿到的还是上一次的，也先看一眼
            if number == self.last:
                return self.data
            if number != self.last + 1 or not self.tab:
                return {'block': 'expired'}
            if self.timer:
                self.timer.cancel()
            if number > 1:
                _douyin_pace.wait(page=True)
            before = self.asked
            if number > 1:
                self.asked = time.monotonic()
            js = _page_script(self.uid, number)
            data = self.poll(js, delay=.2 if number > 1 else .4)
            data.update(opened=self.opened, asked=before if data.get('early') else self.asked)
            self.last, self.data = number, data
            self.expire_later()
            return data


def read(uid, key, number, cookies=None):
    if str(uid).lower() == 'self':
        return {'block': 'self'}
    try:
        if number == 1:
            page = _Page(key, uid, cookies)
            _register(page)
        else:
            with _lock:
                page = _pages.get(key)
        if not page or page.uid != uid:
            return {'block': 'expired'}
        return page.read(number)
    except Exception as exc:  # noqa: BLE001 - 不把地址、网页回包和浏览器底层错误传给界面
        logging.getLogger(__name__).warning('抖音主页读取失败：%s', type(exc).__name__)
        _close(key)
        if gate := human_check.asked(str(exc), HOME):           # 别处正要验证，还在歇着，没有接着翻：去验证的是刚拦人的那一页，主页自己早先也拦过的不算
            return {'block': 'verify', 'gate': human_check.page(gate) or HOME + uid}
        return {'block': 'failed'}


def _rows(uid, data, seen, *, remember=True):
    ids = {url.rstrip('/').rsplit('/', 1)[-1] for url in seen}
    out = []
    for row in data.get('items') or []:
        if not isinstance(row, dict) or row.get('author') != uid:
            continue
        aid = str(row.get('id') or '')
        if not re.fullmatch('[0-9]{1,24}', aid) or aid in ids:
            continue
        ids.add(aid)
        image = bool(row.get('image'))
        url = 'https://www.douyin.com/' + ('note/' if image else 'video/') + aid
        title = ' '.join(str(row.get('title') or '').split()) or ('图文' if image else '视频') + ' ' + aid
        cover = str(row.get('cover') or '')
        stamp, duration = row.get('time'), row.get('duration')
        if remember:
            paid = _keep(aid, row)
        else:
            from .extractors import charged
            paid = charged(row.get('fee') or {})
        date = ''
        if type(stamp) is int and 0 < stamp < 10**10:
            cn = datetime.timezone(datetime.timedelta(hours=8))
            date = datetime.datetime.fromtimestamp(stamp, cn).date().isoformat()
        out.append(dict(id=aid, title=title, url=url, image=image, date=date,
                        thumbnail=cover if cover.startswith('https://') else '',
                        duration=duration / 1000 if not image and type(duration) is int and duration > 0 else None, **({'paid': True} if paid else {})))
    return out


def _keep(aid, row):
    """记下列表里的一个作品，返回是不是付费内容"""
    from . import douyin_detail, extractors
    fee, raw = row.get('fee'), row.get('raw')
    try:
        if isinstance(fee, dict):
            extractors._note_paid({**fee, 'aweme_id': aid})
        if isinstance(raw, dict) and str(raw.get('aweme_id')) == aid and extractors._keep_douyin_item({**raw, **(fee or {})}):
            douyin_detail.keep(raw)
    except Exception as exc:  # noqa: BLE001 - 网页换了写法：照旧一个一个去问分享页
        logging.getLogger(__name__).info('抖音主页列表里的作品没有记下来：%s', type(exc).__name__)
    return extractors._known_paid(aid)


def _parse(uid, key, pn, data, seen, total=0):
    rows = _rows(uid, data, seen)
    if type(data.get('total')) is int and data['total'] > 0:
        total = data['total']
    block = data.get('block')
    note = _MESSAGES.get(block, _MESSAGES['failed'] if block else '')
    gate = data.get('gate')
    if block == 'verify' and not gate:          # 说太频繁、空白的不算：排着的会跟着停住，「去验证」打开又没有东西可点
        gate = data['gate'] = HOME + uid        # 记在这一页上：停止以后再接着读，拿到的还是它，不能又算一次被拦
        if human_check.refused(gate, data.get('asked'), data.get('opened')):
            from .extractors import _douyin_pace
            _douyin_pace.blocked = time.monotonic() + _douyin_pace.REST
    count = len(seen) + len(rows)
    more = bool(data.get('more') and rows and not note)
    if not note and not rows:
        note = '这一页没有新作品，已停止读取' if pn > 1 else _MESSAGES['empty']
    if not note and not more and total > count:
        note = '只列出网页返回的公开作品，重复、隐藏或已删除的作品可能让数量对不上'
    if not more:
        if pn == 1:
            _close(key)
        else:
            # 「停止」和最后一页同时到达时，关闭网页但暂存这一页，允许再点继续。
            with _lock:
                page = _pages.get(key)
            if page:
                page.release()
    return rows, dict(session=key, next=pn + 1 if more else 0, total=total, note=note,
                      verify=gate if block == 'verify' else '')


def first(uid, cookies):
    from . import douyin_lists
    key = uuid.uuid4().hex
    data = read(uid, key, 1, cookies)
    rows, state = _parse(uid, key, 1, data, set())
    state['sources'] = douyin_lists.profile_sources(data)
    state['avatar'] = douyin_lists.avatar(data.get('avatar'))
    if not rows and (not state['sources'] or data.get('block') not in (None, '', 'empty')):
        raise RuntimeError(state['note'])
    state['name'] = str(data.get('name') or '')[:100]
    return rows, state


def more(uid, cursor, seen):
    pn, key = cursor['next'], cursor['session']
    if not pn:
        return [], cursor
    from . import douyin_lists
    data = read(uid, key, pn)
    rows, state = _parse(uid, key, pn, data, seen, cursor['total'])
    if sources := douyin_lists.profile_sources(data):
        state['sources'] = sources
    return rows, state


# 只观察网页自己加载的作者和作品，只带回摘要，不自行调用接口或生成请求参数。
OBSERVE = r"""
(() => {
  if (top !== self || location.hostname !== 'www.douyin.com') return;
  const uid = location.pathname.match(/^\/user\/([\w-]+)\/?$/)?.[1];
  if (!uid || uid.toLowerCase() === 'self') return;
  const state = window.__ldPosts = {uid, pages: [], name: '', total: 0, moved: 1, collections:new Map()};
  const listed = {mix:new Set(), playlet:new Set()};
  // 目录和作品并行到达，同一编号也会从 mix 补成 playlet。按界面实际取页的时间交付变化。
  const pending = new Map(), delivered = new Map();
  state.changes = n => {
    if (state.deliveredPage !== n) delivered.clear();
    state.deliveredPage = n;
    for (const [key, row] of pending) delivered.set(key, row);
    pending.clear();
    return [...delivered.values()];
  };
  const avatar = u => u?.avatar_medium?.url_list?.[0] || u?.avatar_thumb?.url_list?.[0] || u?.avatar_larger?.url_list?.[0];
  const belongs = o => !o?.author?.sec_uid || o.author.sec_uid === uid;
  const series = s => s?.series_id && belongs(s) ? {
    playlet_id:s.series_id, playlet_name:s.series_name, type:s.series_type,
    total_episode:s.stats?.total_episode || s.stats?.updated_to_episode || s.statis?.updated_to_episode || s.total_episode,
    statis:{current_episode:s.stats?.current_episode || s.statis?.current_episode}
  } : undefined;
  const playlet = a => a.playlet_info || series(a.series_info);
  const remember = (mix, series) => {
    for (const [o, route, id, title, count] of [
      [mix, 'mix', mix?.mix_id, mix?.mix_name, mix?.statis?.updated_to_episode],
      [series, 'playlet', series?.playlet_id, series?.playlet_name, series?.total_episode]
    ]) {
      if (!id || (typeof id === 'number' && !Number.isSafeInteger(id)) || !/^\d+$/.test(id)) continue;
      if (!belongs(o)) continue;
      const key = String(id);
      listed[route].add(key);
      const old = state.collections.get(key);
      const row = old?.route === 'playlet' && route === 'mix'
        ? {...old, title:old.title || title, count:old.count || count}
        : {route,id:key,title:title || old?.title,count:count || old?.count,type:o.type ?? old?.type};
      if (old && old.route === row.route && old.title === row.title && old.count === row.count && old.type === row.type) continue;
      state.collections.set(key, row);
      pending.set(key, row);
    }
  };
  // 只在「作品 / 合集 / 短剧」这组按钮内切换。标签被登录框挡着时，保留作品页已经公开的目录。
  function select(label) {
    for (const el of document.querySelectorAll('span')) {
      if (el.innerText?.trim() !== label || el.closest('a,button,input')) continue;
      const tab = el.closest('[role=tab][data-tabkey]');
      const menu = tab?.parentElement || el.parentElement?.parentElement?.parentElement;
      if (!menu) continue;
      const words = Array.from(menu.children, c => c.innerText?.trim().replace(/[\s\d.万+]+$/g, ''));
      if (!words.includes('作品') || !words.includes(label) || !words.every(w => ['作品','图文','视频','合集','短剧'].includes(w))) continue;
      if (!el.getClientRects().length || getComputedStyle(el).visibility === 'hidden') continue;
      const b = el.getBoundingClientRect(), hit = document.elementFromPoint(b.left + b.width/2, b.top + b.height/2);
      if (!el.contains(hit)) continue;
      el.click();
      return true;
    }
    return false;
  }
  state.catalog = () => {
    if (!state.counts) return true;
    const now = Date.now();
    const nav = state.nav ||= {todo:[['mix','合集'],['playlet','短剧']], waiting:'', readyBy:now+4800};
    if (nav.waiting && now - nav.at < (nav.done ? 1000 : 3500)) return false;
    nav.waiting = '';
    while (nav.todo.length) {
      const [key,label] = nav.todo[0];
      if (listed[key].size < (state.counts[key] || 0)) {
        Object.assign(nav, {waiting:key, at:now, done:false});
        if (select(label)) {
          nav.todo.shift();
          nav.switched = true;
          return false;
        }
        nav.waiting = '';
        // 作品接口常早于首屏加载层消失。只等原生按钮自然显示，始终不点被遮挡的元素。
        if (now < nav.readyBy) return false;
      }
      nav.todo.shift();
    }
    if (nav.switched) {
      // 切回来时站点可能重新预载首屏的几页，第二页的游标不能因此错位。
      state.replay ||= new Set(state.pages.map(p => p.items.map(i => i.id).join(',')));
      nav.returnBy ||= now + 2000;
      if (!select('作品')) {
        if (now < nav.returnBy) return false;
        state.returnFailed = true;
      }
      nav.switched = false;
    }
    return true;
  };
  // 原样一个作品上百 KB，只带回解析时用得到的。图文不带：实况图的动态部分列表里不全，照旧去问分享页
  const cut = (o, ...keys) => o && Object.fromEntries(keys.filter(k => o[k] != null).map(k => [k, o[k]]));
  // 是不是付费内容，写着的几处（见 extractors.charged）：每个作品都带
  const fee = a => ({...cut(a, 'is_charge_series', 'series_paid_info'), charge_info: cut(a.charge_info, 'is_charge_content'),
    entertainment_product_info: {...cut(a.entertainment_product_info, 'is_charge_video_origin'),
      market_info: {limit_free: cut(a.entertainment_product_info?.market_info?.limit_free, 'in_free')}}});
  const raw = a => a.images?.length || !a.video?.bit_rate?.length ||
    ![a.mix_info, a.playlet_info, a.series_info].every(belongs) ? undefined : {
    ...cut(a, 'aweme_id', 'desc', 'create_time', 'status', 'is_preview', 'entertainment_video_paid_way'),
    author: cut(a.author, 'nickname', 'unique_id', 'short_id'), statistics: cut(a.statistics, 'digg_count', 'comment_count'),
    mix_info: cut(a.mix_info, 'mix_id', 'mix_name', 'statis', 'is_iaa', 'paid_episodes', 'series_paid_type_list'),
    playlet_info: cut(playlet(a), 'playlet_id', 'playlet_name', 'type', 'total_episode', 'statis'),
    series_info: cut(a.series_info, 'is_charge_series', 'is_iaa', 'paid_episodes', 'series_paid_type_list'),
    video: {...cut(a.video, 'width', 'height', 'duration', 'cover', 'dynamic_cover', 'origin_cover', 'is_drm_source', 'is_drm', 'is_encrypted', 'drm_type'),
      play_addr: cut(a.video.play_addr, 'uri', 'url_list', 'width', 'height', 'data_size'),
      bit_rate: a.video.bit_rate.filter(g => g?.format === 'mp4').map(g => ({
        ...cut(g, 'format', 'bit_rate', 'FPS', 'is_bytevc1', 'is_h265', 'HDR_type', 'HDR_bit'),
        play_addr: cut(g.play_addr, 'width', 'height', 'data_size', 'url_list')}))}
  };
  state.accept = data => {
    const works = data.aweme_list.filter(a => a?.author?.sec_uid === uid && !a.status?.is_delete &&
      !a.status?.is_prohibited && !a.status?.private_status && !a.status?.part_see && !a.is_ads);
    for (const a of works) remember(a.mix_info, playlet(a));
    if (state.replay) {
      if (state.replay.delete(works.map(a => a.aweme_id).join(','))) return;
      state.replay = null;
    }
    const items = works.map(a => ({
        author: uid, id: a.aweme_id, title: a.desc, time: a.create_time,
        image: !!a.images?.length, duration: a.video?.duration || a.duration,
        cover: a.video?.cover?.url_list?.[0] || a.images?.[0]?.url_list?.[0], fee: fee(a), raw: raw(a)
      }));
    if (!state.name) state.name = works[0]?.author?.nickname;
    if (!state.avatar) state.avatar = avatar(works[0]?.author);
    state.pages.push({items, more: !!data.has_more, at: Date.now(),
      login: !!data.not_login_module?.guide_login_tip_exist});
  };
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function(...args) {
    this.addEventListener('load', function() {
      try {
        if (location.pathname.match(/^\/user\/([\w-]+)\/?$/)?.[1] !== uid) return;
        const url = new URL(this.responseURL);
        // 第一页来自 www.douyin.com，往后翻的来自 www-hj.douyin.com：只认同一个域名的话，永远没有第二页
        if (!/(^|\.)douyin\.com$/.test(url.hostname)) return;
        const post = url.pathname === '/aweme/v1/web/aweme/post/';
        const directory = url.pathname.match(/^\/aweme\/v1\/web\/(mix|series)\/list\/?$/);
        if (!post && !directory && url.pathname !== '/aweme/v1/web/user/profile/other/') return;
        if (url.searchParams.get('sec_user_id') && url.searchParams.get('sec_user_id') !== uid) return;
        if (this.status === 429) { state.block = 'limit'; return; }
        if (this.status === 401) { state.block = 'login'; return; }
        if (this.status === 403) { state.block = 'verify'; return; }
        let data;
        try {
          data = this.responseType === 'json' ? this.response : JSON.parse(this.responseText);
        } catch (_) {}
        if (!data || typeof data !== 'object') {
          if (post) state.block = 'blank';
          return;
        }
        if (directory) {
          if (data.status_code) {
            if (data.status_code === 2154 || /验证/.test(data.status_msg)) state.block = 'verify';
            else if (data.status_code === 8 || /登录/.test(data.status_msg)) state.block = 'login';
            else if (/频繁/.test(data.status_msg)) state.block = 'limit';
            return;
          }
          const mix = directory[1] === 'mix';
          const rows = mix ? data.mix_infos || data.mix_list : data.series_infos || data.series_list;
          if (state.nav?.waiting === (mix ? 'mix' : 'playlet')) state.nav.done = true;
          if (!Array.isArray(rows)) return;
          for (const x of rows) {
            if (!x || (x.author?.sec_uid || url.searchParams.get('sec_user_id')) !== uid) continue;
            if (mix) remember(x); else remember(null, series(x));
          }
          return;
        }
        if (!post) {
          if (data.user?.sec_uid === uid) {
            state.name = data.user.nickname;
            state.total = data.user.aweme_count;
            state.avatar = avatar(data.user) || state.avatar;
            state.counts = {mix:data.user.mix_count, playlet:data.user.series_count};
          }
          return;
        }
        if (data.status_code || !Array.isArray(data.aweme_list)) {
          const msg = data.status_msg || '';
          state.block = /登录/.test(msg) ? 'login' : /频繁/.test(msg) ? 'limit' : /验证/.test(msg) ? 'verify' : 'failed';
          return;
        }
        state.accept(data);
      } catch (_) {}
    }, {once:true});
    return send.apply(this, args);
  };
})();
"""

POLL = r"""
(() => {
  if (location.hostname !== 'www.douyin.com') return '';
  // 网页可能在读取途中跳到「我」或别的作者。先核对原始目标，再读取作品和目录，包括 DOM 兜底。
  if (/^\/user\/self(?:\/|$)/i.test(location.pathname)) return JSON.stringify({block:'self'});
  const path = location.pathname.match(/^\/user\/([\w-]+)\/?$/);
  if (!path) return '';
  const n = __PAGE__, state = window.__ldPosts;
  if (path[1] !== __UID__ || state?.uid && path[1] !== state.uid) return JSON.stringify({block:'expired'});
  const t = document.body?.innerText || '';
  const root = document.querySelector('[data-e2e=user-post-list], .user-post-list, .user-video-list');
  let page = state?.pages[n - 1];
  const visible = node => node && node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden';
  let block = state?.block || '';
  if (/^.{0,8}安全验证.{0,4}$|验证码中间页/.test(document.title) || /请完成下列验证|拖动滑块完成|请完成人机验证/.test(t) ||
      visible(document.querySelector('#captcha_container iframe,iframe[src*="captcha"]'))) block = 'verify';
  else if (/访问过于频繁|操作太频繁/.test(t)) block = 'limit';
  else if (/私密账号|作品仅自己可见/.test(t) && !page?.items.length) block = 'private';
  else if (/登录后查看更多|登录后才能查看作品|登录后可查看更多作品/.test(t) || page?.login) block = 'login';
  else if (/暂时没有作品|还没有发布作品|暂无作品/.test(t) && !page) block = 'empty';
  // 某些 WebView 只提供已经排版的列表。只看作品栏里的链接，不能混进推荐区。
  if (!block && !page && !state?.pages.length && root && (performance.now() > 6000 || n > 1)) {
    const dom = window.__ldRows ||= {seen:new Set(), moved:1};
    const items = [];
    for (const a of root.querySelectorAll('a[href]')) {
      const u = new URL(a.href, location.href);
      const m = u.pathname.match(/^\/(?:share\/)?(video|note|slides)\/(\d+)/);
      if (u.origin !== location.origin || !m || dom.seen.has(m[2])) continue;
      const img = a.querySelector('img'), text = a.innerText || '';
      const duration = text.match(/(?:^|\s)(\d{1,2}):(\d{2})(?=\s|$)/);
      items.push({id:m[2], author:path[1], image:m[1]!=='video', title:img?.alt || a.title || text,
        cover:img?.src, duration:duration ? (Number(duration[1])*60 + Number(duration[2]))*1000 : 0});
    }
    if (items.length) page = {items, more: !/没有更多|到底了/.test(root.innerText)};
  }
  // 作品可能先于作者资料到达，稍等头像和目录数量；后续翻页沿用原来的短等待。
  const settle = n === 1 && state?.catalog && !state.counts && !block ? 2400 : 700;
  if (page && Date.now() - page.at < settle && (!block || n === 1 && block === 'login')) return '';
  if (block === 'login' && !page && n === 1 && performance.now() < 9000) return '';
  if (n === 1 && page && !block && state?.catalog && !state.catalog()) return '';
  if (block || page) {
    const dom = window.__ldRows ||= {seen:new Set(), moved:1};
    for (const item of page?.items || []) dom.seen.add(item.id);
    return JSON.stringify({items:page?.items || [], more:page?.more && !state?.returnFailed, total:state?.total, early:n > (state || dom).moved,    // 还没往下滚就拦着：是早先的事
      collections:state?.changes?.(n),
      ...(n === 1 ? {avatar:state?.avatar || document.querySelector('[data-e2e=user-info] img')?.src, counts:state?.counts} : {}),
      name:state?.name || document.querySelector('[data-e2e=user-info] h1')?.innerText, block});
  }
  const pager = state || window.__ldRows;
  if (pager && n > pager.moved && root && root.lastElementChild) {
    pager.moved = n;
    // 作品栏下方还有页脚，滚到最后一条作品不一定到达网页的加载位置。
    let area = root;
    while (area && !(area.scrollHeight > area.clientHeight + 1 &&
        /auto|scroll/.test(getComputedStyle(area).overflowY))) area = area.parentElement;
    area = area || document.scrollingElement;
    area.scrollTo({top:area.scrollHeight, behavior:'__GLIDE__'});
  }
  return '';
})()
"""
