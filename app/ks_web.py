"""快手电脑主页与手机 WebView 共用。只观察该作者作品栏和手动选择的公开收藏栏。"""

OBSERVE = r"""
(() => {
  if (top !== self || location.origin !== 'https://www.kuaishou.com') return;
  const path = location.pathname, uid = path.match(/^\/profile\/([A-Za-z0-9_-]+)\/?$/)?.[1];
  if (!uid || window.__ldKS) return;
  const state = window.__ldKS = {uid, pages: [], moved: 1, fav: false, seen: new Set()};
  function target(input, raw) {
    const u = new URL(input, location.href);
    if (u.origin !== location.origin || location.pathname !== path) return;
    const fav = u.pathname === '/rest/v/collect/list';
    if (fav !== state.fav || !fav && u.pathname !== '/rest/v/profile/feed') return;
    let params = raw;
    if (typeof raw === 'string') {
      try { params = JSON.parse(raw); }
      catch (_) { params = new URLSearchParams(raw); }
    }
    const key = fav ? 'userId' : 'user_id';
    if ((params?.get ? params.get(key) : params?.[key]) !== uid) return;
    return u.pathname;
  }
  function accept(endpoint, url, status, data) {
    const u = new URL(url, location.href);
    if (u.origin !== location.origin || location.pathname !== path || u.pathname !== endpoint ||
        (endpoint === '/rest/v/collect/list') !== state.fav) return;
    if (status === 429) { state.block = 'limit'; return; }
    if (status === 401) { state.block = 'login'; return; }
    if (status >= 500) { state.block = 'server'; return; }
    if (data?.result !== 1 || !Array.isArray(data.feeds)) {
      const msg = data?.error_msg || '';
      state.block = /人机验证|验证码|安全验证|拖动滑块/.test(msg) ? 'verify' : /频繁/.test(msg) ? 'limit' :
        /登录/.test(msg) ? 'login' : /隐私|私密/.test(msg) ? 'private' :
        /服务器异常|服务异常/.test(msg) ? 'server' : status === 403 ? 'forbidden' : 'failed';
      return;
    }
    if (status === 403) { state.block = 'forbidden'; return; }
    const items = [];
    for (const feed of data.feeds) {
      const p = feed?.photo, a = feed?.author;
      if (!p?.id || !a?.id || (!state.fav && a.id !== uid) || feed.isAd || p.isPrivate ||
          p.isDeleted || p.disableSensitivePhoto || p.isProhibited) continue;
      items.push({author:a.id, id:p.id, title:p.caption, cover:p.coverUrl, time:p.timestamp,
        duration:p.duration, image:/ATLAS|PICTURE/.test(p.photoType || ''),
        paid:!!(p.needPay || p.isPaid || p.isPreview || p.isEncrypted)});
    }
    // 官网偶尔同时返回两份相同的收藏。只记一次，也不让连续重复的页一直触发翻页。
    const id = items.map(x => x.id).join(',') || 'empty:' + (data.pcursor || '');
    if (state.seen.has(id)) {
      if (state.moved > state.pages.length) state.block = 'repeated';
      return;
    }
    state.seen.add(id);
    state.pages.push({items, more:!!data.pcursor && data.pcursor !== 'no_more', time: Date.now()});
  }
  const open = XMLHttpRequest.prototype.open, send = XMLHttpRequest.prototype.send;
  const requests = new WeakMap();
  XMLHttpRequest.prototype.open = function(...args) {
    requests.set(this, args[1]);
    return open.apply(this, args);
  };
  XMLHttpRequest.prototype.send = function(...args) {
    try {
      const endpoint = target(requests.get(this), args[0]);
      if (endpoint) this.addEventListener('load', () => {
        let data;
        try { data = this.responseType === 'json' ? this.response : JSON.parse(this.responseText); } catch (_) {}
        try { accept(endpoint, this.responseURL, this.status, data); } catch (_) {}
      }, {once:true});
    } catch (_) {}
    return send.apply(this, args);
  };
  const fetch = window.fetch;
  if (fetch) window.fetch = function(...args) {
    const promise = fetch.apply(this, args);
    try {
      const endpoint = target(args[0]?.url || args[0], args[1]?.body);
      if (endpoint) promise.then(async response => {
        let data;
        try { data = await response.clone().json(); } catch (_) {}
        accept(endpoint, response.url, response.status, data);
      }).catch(() => {});
    } catch (_) {}
    return promise;
  };
})();
"""

POLL = r"""
(() => {
  const s = window.__ldKS;
  if (location.origin !== 'https://www.kuaishou.com' || !s || s.uid !== __UID__ ||
      location.pathname.replace(/\/$/, '') !== '/profile/' + s.uid) return '';
  const n = __PAGE__, fav = __FAV__, main = document.querySelector('.profile-view');
  const area = main?.querySelector('.wb-content');
  // 状态栏可能与作品文案共用容器，只信独立的提示。不能用某条作品的标题判定整个作者受限。
  const notices = [...(area?.querySelectorAll?.('[role="alert"], [role="status"], .empty, .empty-text, .error-text, .no-more') || [])]
    .filter(e => !e.closest('a, [data-photo-id]')).map(e => e.innerText?.trim() || '');
  notices.push((area?.innerText || '').trim());
  const notice = re => notices.some(x => re.test(x));
  const tabs = [...(main?.querySelectorAll('.tab-nav > .tab-item') || [])];
  const collect = tabs.find(e => e.innerText.trim() === '收藏');
  // 本人主页还会显示非公开内容。只在他人主页且收藏栏对访问者可见时点击。
  const shown = e => !!e?.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
  const visible = shown(collect) && shown(main?.querySelector('.profile-top .follow-btn')) &&
    !tabs.some(e => /私密|仅自己/.test(e.innerText));
  const msg = document.body?.innerText || '';
  if (/安全验证|验证码中间页/.test(document.title) || /请完成下列验证|拖动滑块完成|请完成人机验证/.test(msg) ||
      document.querySelector('iframe[src*="captcha"]')?.getClientRects().length) s.block = 'verify';
  if (/访问过于频繁|操作太频繁/.test(msg)) s.block = 'limit';
  if ((!s.block || s.block === 'failed') && notice(/^(?:服务器|服务)异常[，, ]*请?稍后重试[。！!]?$/))
    s.block = 'server';
  if (!s.block && notice(/^(?:(?:该用户|这是|对方)?(?:是|为)?(?:一个)?私密账号(?:[，,].{0,30})?|(?:作品|收藏)仅自己可见)[。！!]?$/))
    s.block = 'private';
  if (!s.block && /登录后查看更多|登录后才能查看|登录后可查看更多/.test(msg)) s.block = 'login';
  if (s.block) return JSON.stringify({block:s.block});
  if (!main || !area) return '';
  if (fav && !s.fav) {
    if (!visible) return performance.now() > 6000 ? JSON.stringify({block:'hidden'}) : '';
    s.fav = true; s.pages = []; s.seen.clear(); s.moved = 1;
    collect.click();
    return '';
  }
  if (fav && !visible) return JSON.stringify({block:'hidden'});
  const page = s.pages[n-1];
  if (page) {
    if (Date.now() - page.time < 450 || (!tabs.length && performance.now() < 4500)) return '';
    const top = main.querySelector('.profile-top');
    return JSON.stringify({...page, public:visible,
      name:top?.querySelector('.user-info .name')?.innerText,
      avatar:top?.querySelector('.header img')?.src});
  }
  if (n > s.moved) {
    s.moved = n;
    area.scrollTo({top:area.scrollHeight, behavior:'instant'});
  }
  if (notice(/^(?:暂时没有作品|还没有发布作品|暂无作品|暂时没有收藏|暂无收藏|没有更多了)[~～。！!]*$/) &&
      performance.now() > 3500) return JSON.stringify({block:'empty', public:visible,
        name:main.querySelector('.profile-top .user-info .name')?.innerText,
        avatar:main.querySelector('.profile-top .header img')?.src});
  return '';
})()
"""
