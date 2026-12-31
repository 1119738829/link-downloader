"""合集 / 分P / 播放列表：识别视频所属的列表，返回可以勾选下载的各集。

返回格式：{'kind': '合集'|'分P'|'播放列表', 'title': 列表名, 'current': 当前视频在列表中的下标（-1 表示没有）,
          'entries': [{'url', 'title', 'duration', 'id'}]}。抖音的付费内容带着 'paid': True，选不了
抖音视频属于某个合集时先不读整个合集（'entries': None，点「选集」时才用 'lazy' 地址去读），卡片上用 'no' / 'episodes' 显示第几集。
B站 合集里某一集自己有好几个分P时，这一集展开成每个分P一行：这些行带 'group'（这一集的标题）、'no'（第几集）、'p'（第几P），
界面上按集分组显示（点组名整集勾选）；合集里每一行都带 'no'，列表带 'episodes'（一共几集）。
"""
import re
import time
import urllib.parse

from . import bilibili

MAX_ENTRIES = 1000
MAX_PAGES = 3000        # B站 合集里每集的分P都展开时，最多列这么多行

PROFILES = {'抖音主页': ('抖音', 'douyin'), '快手主页': ('快手', 'ks')}


def asks(info):
    """所属的合集要不要另外去问网站：B站、YouTube 要；抖音的就写在作品里，别的网站没有"""
    return (info.get('extractor_key') or '').startswith(('BiliBili', 'Youtube'))


def probe(info, url, flat_extract):
    """flat_extract(url) -> yt-dlp 平铺解析的播放列表 info（只取标题/链接，不解析每个视频）。
    不属于哪个合集是 None；没查成（网络不稳）是 False：只是不显示「选集」，不影响当前视频，下次解析再查"""
    key = info.get('extractor_key') or ''
    try:
        if key.startswith('BiliBili'):
            return _bilibili(info, url)
        if key == 'Youtube':
            return _youtube(info, url, flat_extract)
        if key == 'DouyinShare':
            return _douyin(info)
        if key == 'KuaishouShare' and (series := info.get('ks_series')):
            if series.get('id') and series.get('uid') and info.get('id'):
                from . import ks_catalog
                no = _number(series.get('episode'))
                if data := ks_catalog.find(series, info['id']):
                    no = data['ids'].index(info['id']) + 1
                return dict(kind='短剧', title=series.get('title') or '', current=-1, entries=None,
                            ks_series=series, video_id=info['id'], episodes=series.get('total'),
                            no=no, lazy=f'https://www.kuaishou.com/short-video/{info["id"]}')
    except Exception:  # noqa: BLE001
        return False
    return None


def kept(col, at, url):
    """早先解析时一起读到的列表（parse_cache）：记下是什么时候、照哪个链接查的"""
    from .result_store import open_list
    return col and open_list({**col, 'read': at, 'link': url})


def outdated(col):
    """列表是早先读的，过了一个多小时，也许又多了几集：打开选集以前先 renew"""
    return col.get('entries') is not None and bool(col.get('read')) and not 0 <= time.time() - col['read'] < 3600


def renew(col, info, flat_extract, settings=None):
    """再查一次所属的合集，直接改 col。没查成的照旧用原来的"""
    new = probe(info, col['link'], flat_extract)
    if new and new['entries'] is None:          # 抖音合集、YouTube 频道：里面有哪些视频要另外去读，不能拿空的换掉已经读好的
        try:
            load_lazy(new, flat_extract, settings)
        except Exception:  # noqa: BLE001
            return
    if new:
        col.update({'episodes': None, **new})
        col['read'] = time.time()


def _bilibili(info, url):
    m = re.search(r'BV[0-9A-Za-z]{10}', url) or re.search(r'BV[0-9A-Za-z]{10}', info.get('webpage_url') or '')
    if not m:
        return None
    bvid = m.group(0)
    answer = bilibili._session_with_cookies().get('https://api.bilibili.com/x/web-interface/view', params={'bvid': bvid}, timeout=10).json()
    if answer.get('code'):              # 问得太频繁之类的：没问成，不是没有合集
        raise RuntimeError(f'B站返回错误 {answer["code"]}')
    data = answer.get('data') or {}
    p = _page_of(url, info)
    season = data.get('ugc_season')
    if season:
        eps = [e for sec in season.get('sections') or [] for e in sec.get('episodes') or []]
        if len(eps) > 1:
            entries = _season_entries(eps)
            cur = next((i for i, e in enumerate(entries) if e['id'] in (bvid, f'{bvid}_p{p}')), -1)
            return {'kind': '合集', 'title': season.get('title') or '', 'current': cur, 'entries': entries,
                    'episodes': len(eps)}
    pages = data.get('pages') or []
    if len(pages) > 1:
        entries = [{'url': f'https://www.bilibili.com/video/{bvid}/?p={pg["page"]}', 'id': f'{bvid}_p{pg["page"]}', 'p': pg['page'],
                    'title': f'P{pg["page"]}  {pg.get("part") or ""}'.strip(), 'duration': pg.get('duration')}
                   for pg in pages][:MAX_ENTRIES]
        number_entries(entries, '分P', len(pages))
        cur = next((i for i, pg in enumerate(pages) if str(pg.get('page')) == p), -1)
        return {'kind': '分P', 'title': data.get('title') or '', 'current': cur, 'entries': entries}
    return None


def _page_of(url, info):
    """当前是第几P：链接里的 ?p=；b23.tv 短链没有，就看解析出来的网址和 id（BV…_p4）"""
    for u in (url, info.get('webpage_url') or ''):
        p = urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get('p', [''])[0]
        if p.isdigit():
            return p
    m = re.search(r'_p(\d+)$', info.get('id') or '')
    return m.group(1) if m else '1'


def _season_entries(eps):
    """B站 合集的各集。某一集自己有好几个分P时展开成每个分P一行（用户反馈：合集里的分P选不到）"""
    entries = []
    for no, e in enumerate(eps, 1):
        if not e.get('bvid'):
            continue
        title = e.get('title') or e['bvid']
        pages = e.get('pages') or []
        if len(pages) > 1:
            for pg in pages:
                entries.append({'url': f'https://www.bilibili.com/video/{e["bvid"]}/?p={pg["page"]}',
                                'id': f'{e["bvid"]}_p{pg["page"]}',
                                'title': f'P{pg["page"]}  {pg.get("part") or ""}'.strip(), 'duration': pg.get('duration'),
                                'group': title, 'no': no, 'p': pg['page']})
        else:
            entries.append({'url': f'https://www.bilibili.com/video/{e["bvid"]}/', 'id': e['bvid'], 'title': title,
                            'duration': (e.get('arc') or {}).get('duration'), 'no': no})
        if len(entries) >= MAX_PAGES:
            break
    number_entries(entries, '合集', len(eps))
    return entries[:MAX_PAGES]


def _douyin(info):
    """抖音视频属于合集：先只记下合集 ID 和第几集，点「选集」时再读整个合集（合集接口一页只给 15 个，读完要好几秒）"""
    mix = info.get('douyin_mix') or {}
    if not mix.get('id') or (mix.get('total') or 0) == 1:
        return None
    route = 'playlet' if mix.get('route') == 'playlet' else 'mix'
    return {'kind': mix.get('kind') or '合集', 'title': mix.get('title') or '', 'current': -1, 'entries': None,
            'lazy': f'https://www.iesdouyin.com/share/{route}/detail/{mix["id"]}/', 'video_id': info.get('id'),
            'no': mix.get('no'), 'episodes': mix.get('total')}


def position(col):
    """卡片上的位置：「5/51」，合集里有分P时「4/32 · P4」（第几集 / 一共几集）；没有当前视频时「51 个」。
    还没读的列表（'entries' 为 None）：知道第几集就是「2/120」，不知道是空的"""
    if col.get('ks_series'):
        no, total = col.get('no'), col.get('episodes')
        if no and total:
            return f'{no}/{total}'
        return f'{total} 集' if total else ''
    if col.get('entries') is None:
        no, n = col.get('no'), col.get('episodes')
        return f'{no}/{n}' if no and n else (f'{n} 个' if n else '')
    entries = col.get('entries') or []
    cur = col.get('current', -1)
    n_eps = col.get('episodes')
    if 0 <= cur < len(entries):
        e = entries[cur]
        if n_eps and e.get('no'):
            return f'{e["no"]}/{n_eps}' + (f' · P{e["p"]}' if e.get('p') else '')
        return f'{cur + 1}/{len(entries)}'
    return f'{n_eps or len(entries)} 个'


def _youtube(info, url, flat_extract):
    lst = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get('list', [''])[0]
    if not lst or lst.startswith(('RD', 'UL')):      # RD = 自动生成的「合辑」电台，没有尽头
        # YouTube 的「分享」按钮会去掉 list 参数：退而提供频道全部视频，点按钮时才去获取（不拖慢解析）
        cid = info.get('channel_id') or ''
        if cid.startswith('UC'):
            return {'kind': '频道视频', 'title': info.get('channel') or '', 'current': -1, 'entries': None,
                    'lazy': f'https://www.youtube.com/playlist?list=UU{cid[2:]}', 'video_id': info.get('id')}
        return None
    pl = flat_extract(f'https://www.youtube.com/playlist?list={lst}')
    col = from_playlist(pl)
    if col:
        col['current'] = next((i for i, e in enumerate(col['entries']) if e['id'] == info.get('id')), -1)
    return col


def load_lazy(col, flat_extract, settings=None):
    """获取「频道视频」这类延迟加载的列表，填好 entries / current。"""
    if series := col.get('ks_series'):
        from . import ks_lists
        full = ks_lists.load_series(series, col['video_id'], settings)
        if not full or not full.get('entries'):
            raise RuntimeError('快手网页没有返回这部短剧的选集')
        number_entries(full['entries'], '短剧', full.get('episodes') or series.get('total'))
        col.update(full)
        if col.get('read'):
            col['read'] = time.time()
        return col
    playlist = flat_extract(col['lazy'])
    full = from_playlist(playlist, (playlist or {}).get('vd_kind') or col['kind'])
    if not full:
        raise RuntimeError('没有获取到视频列表')
    if full['kind'] in ('合集', '短剧'):
        col['kind'] = full['kind']
        if full.get('title'):
            col['title'] = full['title']
        if full.get('episodes'):
            col['episodes'] = full['episodes']
    col['entries'] = full['entries']
    col['current'] = next((i for i, e in enumerate(full['entries']) if e['id'] == col.get('video_id')), -1)
    if col.get('read'):                 # 早先解析时只记着属于哪个合集，里面有哪些是现在才读的（outdated）
        col['read'] = time.time()
    return col


KIND_LABELS = {'UP 主': 'UP 主主页', '频道视频': '频道'}


def kind_label(col):
    """列表卡片上的类型：UP 主主页 / 收藏夹 / 合集 / 系列 / 稍后再看 / 播放列表…"""
    k = col.get('kind') or '播放列表'
    return KIND_LABELS.get(k, k)


def summary(col):
    """列表卡片 / 解析记录里的一行说明：「投稿视频 305 个 · 共 19 个列表」「51 个视频」"""
    entries = col.get('entries') or []
    srcs = col.get('sources') or []
    if col.get('source', '').startswith('pixiv:'):
        title = next((x['label'] for x in srcs if x['key'] == col['source']), '作品')
        if col.get('private'):
            return title
        total = (col.get('posts') or {}).get('total')
        return f'{title}已读 {len(entries)}' + (f' / {total}' if total else '') + ' 个'
    if col.get('kind') in PROFILES:
        selected = next((s for s in srcs if s['key'] == col.get('source')), {})
        name = selected.get('label') or '作品'
        total = (col.get('posts') or {}).get('total') or selected.get('count')
        if (col.get('posts') or {}).get('numbered', 0) not in (0, len(entries)):
            total = 0
        count = f'已读 {len(entries)}' + (f' / {total}' if total else '') if col.get('posts') else f' {len(entries)}'
        parts = [name + count + ' 个']
        for kind in ('合集', '短剧', '收藏夹'):
            if n := sum(s.get('kind') == kind for s in srcs):
                parts.append(f'{kind} {n}')
        return ' · '.join(parts)
    if col.get('posts') and col.get('source', '').startswith(('douyin:', 'up:', 'opus:')):
        total = col['posts']['total']
        what = {'douyin': '作品', 'up': '投稿视频', 'opus': '图文投稿'}[col['source'].partition(':')[0]]
        return f'{what}已读 {len(entries)}' + (f' / {total}' if total else '') + ' 个'
    if len(srcs) > 1:
        cur = next((x for x in srcs if x.get('key') == col.get('source')), srcs[0])
        n = cur.get('count') or len(entries)
        name = cur.get('label') or cur.get('title') or '当前列表'
        return f'{name} {n} 个 · 共 {len(srcs)} 个列表'
    n = (srcs[0].get('count') if srcs else 0) or len(entries)
    paid = sum(1 for e in entries if e.get('paid'))
    return (f'{n} 个视频' + (f'，{paid} 个要付费' if paid else '')) if n else ''


def paid_part(entries):
    """列表里哪几集是付费内容：「第 6～73 集」，挨着的连起来写。不知道是第几集的、太零散的只说有几个。没有的是空的。手机上是 Models.kt 的 paidPart"""
    paid = [e.get('no') or 0 for e in entries or () if e.get('paid')]
    spans = []
    for no in sorted(set(paid)):
        if spans and no == spans[-1][1] + 1:
            spans[-1][1] = no
        else:
            spans.append([no, no])
    if not paid or 0 in paid or len(spans) > 4:
        return f'有 {len(paid)} 个' if paid else ''
    return '第 ' + '、'.join(f'{a}～{b}' if a < b else str(a) for a, b in spans) + ' 集'


def switch(col, key, settings):
    """切换时调用方传入独立副本。只接受当前页面实际列出的来源。"""
    src = next((s for s in col.get('sources') or [] if s['key'] == key), None)
    if src is None:
        raise RuntimeError('列表已过期，请重新解析')
    platform = col.get('platform')
    if platform == 'Pixiv':
        from . import pixiv_lists
        return pixiv_lists.switch(col, key, settings)
    if platform in ('抖音', '快手'):
        col.pop('note', None)
        if src.get('posts') and 'post_entries' in src:
            if platform == '抖音' and col.get('private'):
                from . import douyin_lists
                douyin_lists.verify_mine(col, settings)
            col.update(source=key, entries=src['post_entries'], posts=src['posts'], note=src['posts'].get('note', ''))
            return col['entries']
        if platform == '抖音':
            from . import douyin_lists as lists
        else:
            from . import ks_lists as lists
        rows = lists.switch(col, key, settings)
        if not col.get('private'):
            number_entries(rows, src.get('kind'), src.get('count'))
        if col.get('posts'):
            src.update(posts=col['posts'], post_entries=rows)
        return rows
    from . import bili_lists
    return bili_lists.switch(col, key, settings.proxy)


def post_page(source, cursor, seen, proxy=None):
    """选集只接收当前这一页，调用方确认没有停止后再追加。"""
    if source['key'].startswith('pixiv:'):
        from . import pixiv_lists
        return pixiv_lists.post_page(source, cursor, seen, proxy=proxy)
    if source['key'].startswith('douyin:') and source.get('kind') == '作者作品':
        from . import douyin_posts
        return douyin_posts.more(source['uid'], cursor, seen)
    if source['key'].startswith(('dy', 'douyin:')):
        from . import douyin_lists
        return douyin_lists.post_page(source, cursor, seen, proxy=proxy)
    if source['key'].startswith('ks'):
        from . import ks_lists
        rows, state = ks_lists.post_page(source, cursor, seen, proxy=proxy)
        number_entries(rows, source.get('kind'), state.get('total') or source.get('count'))
        return rows, state
    from . import bili_lists
    return bili_lists.post_page(source, cursor, seen, proxy=proxy)


def _number(value):
    if isinstance(value, str) and re.fullmatch('[0-9]{1,9}', value):
        value = int(value)
    return value if type(value) is int and 0 < value < 10 ** 9 else 0


def _episode(no, total, part=0, parts=0):
    label = f'第{no:0{max(2, len(str(total)))}d}集' if no else ''
    return f'{label} P{part:0{max(2, len(str(parts)))}d}'.strip() if part else label


def number_entries(entries, kind, total=0):
    """在筛选、勾选前记下列表位置。主页、收藏夹不编集号；短剧必须有网站提供的集号。"""
    if kind not in ('合集', '系列', '播放列表', '短剧', '分P') or not entries:
        return
    if all(e.get('episode') for e in entries):
        return
    if kind == '分P':
        numbers = [_number(e.get('p')) or i for i, e in enumerate(entries, 1)]
    else:
        numbers = [_number(e.get('no')) or _number(e.get('playlist_index')) or i for i, e in enumerate(entries, 1)]
    count = max(_number(total) or len(entries), max(numbers))
    # 合集第 2 集有 100 个分P：第02集 P001。不能把展开以后的行数当成合集集数。
    parts = {}
    if kind == '合集':
        for no, e in zip(numbers, entries):
            if p := _number(e.get('p')):
                parts[no] = max(parts.get(no, 0), p)
    for no, e in zip(numbers, entries):
        if e.get('episode'):
            continue  # 恢复存下来的列表时保留原来的补零宽度
        if kind == '分P':
            e['episode'] = _episode(0, 0, no, count)
        elif kind != '短剧' or _number(e.get('no')) and (e.get('playlet') or str(e.get('url')).startswith('https://www.kuaishou.com/short-video/')):
            e['episode'] = _episode(no, count, _number(e.get('p')), parts.get(no, 0))


def current_episode(info, col, selected=''):
    """单条链接也可能有所属合集。选集加入的编号由卡片单独保留，不写进通用解析缓存。"""
    given = _episode(_number(info.get('episode_number')), _number(info.get('episode_count')))
    # 短剧也可能收入别的合集。作品编号已核对且标题采用的是短剧集号时，不能再加合集位置。
    if given and info.get('extractor_key') == 'DouyinShare' and str(info.get('title')).partition(' ')[0] == given:
        return given
    if selected:
        return selected
    if col and col.get('kind') in ('合集', '系列', '播放列表', '短剧', '分P'):
        entries = col.get('entries') or []
        current = col.get('current', -1)
        if type(current) is int and 0 <= current < len(entries):
            entry = entries[current]
            if not entry.get('episode'):
                number_entries(entries, col['kind'], col.get('episodes'))
            return entry.get('episode', '')
        if no := _number(col.get('no')):
            return _episode(no, _number(col.get('episodes')))
    return given


def playlet_title(title, no, total):
    """只格式化作品自己带的集号。放在标题前，文件名截短后仍能辨认。"""
    label = _episode(no, total or 0)
    text = re.sub(rf'第\s*0*{no}\s*集', ' ', title, count=1)
    return (label + ' ' + ' '.join(text.split())).strip()


def apply_playlet(info, selected):
    """单条重新解析后先核对作品，再沿用选集标题。"""
    if str(info.get('id')) != selected['id']:
        return False
    info['title'] = selected['title']
    return True


def split_playlist(entries):
    """完整视频直接出卡片，其余链接待选集。先记原位置，缺项和已出卡的条目也占一个位置。"""
    videos, refs = [], []
    for index, e in enumerate(entries or (), 1):
        if not e:
            continue
        if e.get('formats') or e.get('url') and e.get('_type', 'video') == 'video':
            videos.append(e)
        elif e.get('url') or e.get('webpage_url'):
            refs.append(e if _number(e.get('playlist_index')) else dict(e, playlist_index=index))
    return videos, refs


def merge_sources(col, items):
    """只接纳本次读取的作者公开列表。按来源编号合并，旧来源的翻页进度和已选项都不动。"""
    if col.get('kind') not in PROFILES or col.get('private'):
        return
    allowed = ({'dymix': {'合集', '短剧'}, 'dyplaylet': {'合集', '短剧'}} if col['platform'] == '抖音'
               else {'ksseries': {'短剧'}, 'ksfav': {'收藏夹'}, 'ksmix': {'合集'}})
    sources = col['sources']
    by_key = {src['key']: src for src in sources}
    # 作品页用 mix，目录页可能用 playlet 表示同一编号。保留原 key，已勾选的行也跟着它。
    douyin = {key.split(':')[1]: s for key, s in by_key.items() if key.startswith(('dymix:', 'dyplaylet:'))}
    for item in items or ():
        if not isinstance(item, dict) or not item.get('label') or item.get('private'):
            continue
        key = item.get('key')
        if not isinstance(key, str) or not re.fullmatch(r'[a-z]+:[a-zA-Z0-9_-]+', key):
            continue
        if item.get('kind') not in allowed.get(key.partition(':')[0], ()):
            continue
        if key.startswith(('dymix:', 'dyplaylet:')):
            ident = key.partition(':')[2]
            other = douyin.get(ident)
            if other:
                if other.get('resolved') or (key.startswith('dymix:') and
                                             (other.get('playlet') or other['key'].startswith('dyplaylet:'))):
                    continue
                if key.startswith('dyplaylet:'):
                    other.update(kind=item['kind'], playlet=True)
                key = other['key']
        if key in by_key:
            src = by_key[key]
            if src.get('local_catalog') and key.startswith('ksseries:') and not item.get('local_catalog'):
                if src.get('uid') != item.get('uid'):
                    continue
                # 新增的剧集或不同的作品编号都需要用最新分享页重新核对。
                src.pop('local_catalog', None)
                src['session'] = item.get('session', '')
                src['count'] = item.get('count') or 0
            for field in ('label', 'title', 'count', 'video_id'):
                if item.get(field):
                    src[field] = item[field]
        else:
            by_key[key] = dict(item)
            sources.append(by_key[key])
            if key.startswith(('dymix:', 'dyplaylet:')):
                douyin[key.partition(':')[2]] = by_key[key]
    if len(sources) > 1 and col.get('source') == sources[0]['key'] and col.get('posts'):
        sources[0].update(posts=col['posts'], post_entries=col['entries'])


def _profile(col, pl):
    platform, code = PROFILES[col['kind']]
    uid, state = pl['id'], pl['vd_posts']
    key = f'{code}:{uid}'
    src = dict(key=key, uid=uid, kind='作者作品', label='作品', count=state.get('total') or 0)
    col.update(platform=platform, source=key, sources=[src], posts=state)
    merge_sources(col, pl.get('vd_sources'))
    avatar = pl.get('vd_avatar')
    hosts = ('douyin|douyinpic|douyinstatic|douyincdn|byteimg|pstatp' if platform == '抖音'
             else 'kuaishou|kwimgs|yximgs|kwaicdn')
    if isinstance(avatar, str) and len(avatar) <= 4096 and re.fullmatch(
            rf'https://(?:[a-z0-9-]+\.)*(?:{hosts})\.com(?::443)?/[^\s\\]+', avatar, re.I):
        col['avatar'] = avatar


def from_playlist(pl, kind=None):
    """把 yt-dlp 平铺的播放列表 info 转成选集格式。类型默认用提取器给的 vd_kind（抖音的「合集」「短剧」），没有就是「播放列表」；
    每一项带 episode_number 时记成 'no'（选集窗口里显示真正的集数）"""
    pl = pl or {}
    kind = kind or pl.get('vd_kind')
    if not kind and pl.get('extractor_key') == 'YoutubeTab':
        # 直接贴频道地址也由 YoutubeTab 解析，不能当作按集连载的播放列表。
        if re.match(r'https?://(?:[\w-]+\.)?youtube\.com/(?:@|(?:channel|user|c)/)', pl.get('webpage_url') or ''):
            kind = '频道视频'
    kind = kind or '播放列表'
    entries = []
    for index, e in enumerate(pl.get('entries') or [], 1):
        if not e:
            continue
        u = e.get('url') or e.get('webpage_url')
        if not u:
            continue
        if not u.startswith('http') and e.get('ie_key') == 'Youtube':
            u = f'https://www.youtube.com/watch?v={u}'
        entries.append({'url': u, 'id': e.get('id') or u, 'title': e.get('title') or e.get('id') or u,
                        'duration': e.get('duration')})
        if kind in PROFILES:
            entries[-1].update({k: e.get(k) for k in ('date', 'image', 'thumbnail')})
        if no := _number(e.get('episode_number')):
            entries[-1]['no'] = no
        elif kind in ('合集', '系列', '播放列表'):
            # 平铺列表可能省去不可用的视频。列表位置只用于命名，不当作付费段的真实集号。
            entries[-1]['playlist_index'] = _number(e.get('playlist_index')) or index
        if e.get('vd_paid'):
            entries[-1]['paid'] = True
        if len(entries) >= MAX_ENTRIES:
            break
    col = {'kind': kind, 'title': pl.get('title') or '', 'current': -1, 'entries': entries}
    if kind in PROFILES and pl.get('vd_posts') and pl.get('id'):
        _profile(col, pl)
    if not entries and len(col.get('sources', ())) <= 1:
        return None
    if kind == '短剧':
        total = pl.get('playlist_count')
        if type(total) is not int or total < 1:
            total = len(entries)
        col['episodes'] = total
        # 列表可能不完整。只用真实集号决定补零宽度，不把最高集号当成已知总集数。
        largest = max((e['no'] for e in entries if type(e.get('no')) is int), default=0)
        padding = max(total, largest)
        for e in entries:
            no = e.get('no')
            if type(no) is int and no > 0 and e['url'] == f'https://www.douyin.com/video/{e["id"]}':
                e['title'] = playlet_title(e['title'], no, padding)
                e['playlet'] = {'id': str(e['id']), 'title': e['title']}
    number_entries(entries, kind, pl.get('playlist_count'))
    if pl.get('uploader'):
        col['uploader'] = pl['uploader']
    return col
