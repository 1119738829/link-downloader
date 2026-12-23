"""平台只负责定位作品。真实流、封面和音轨的判定与普通网页共用。"""
import itertools
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from .catalog import MAX_IMAGES, MAX_ITEMS, MAX_TRACKS, media_item
from .inspect import LIMITED, MAX_PAGE, cover_ref
from .network import LOGIN, NO_MEDIA, origin_referer
from .runtime import Problem
from .segments import LIVE, PROTECTED

NO_LOGIN = '软件里保存的登录用不了，这次按没登录解析。可以在软件「设置 → 网络与登录」里重新登录这个网站。'
PARTS = ('这个视频分成好几 P，这里只列了第 {} P。要别的，在网址后面加 ?p=2（已经有 ? 的加 &p=2）再解析。全都要，请在软件里下。')
SITES = {
    '汽水音乐': ('qishui.douyin.com', 'music.douyin.com'),       # 抖音的子域名，要先认它
    '抖音': ('douyin.com', 'iesdouyin.com'),
    '快手': ('kuaishou.com', 'kuaishouapp.com', 'gifshow.com', 'chenzhongtech.com'),
    '小红书': ('xiaohongshu.com', 'rednote.com', 'xhslink.com', 'xhslink.cn'),
    '哔哩哔哩': ('bilibili.com', 'b23.tv', 'bili2233.cn'),
    'YouTube': ('youtube.com', 'youtu.be', 'youtube-nocookie.com'),
    'TikTok': ('tiktok.com', 'tiktokv.com'),
    'Vimeo': ('vimeo.com',),
    'Instagram': ('instagram.com',),
    'X': ('x.com', 'twitter.com'),
    'Reddit': ('reddit.com', 'redd.it'),
}

# 只映射实际拉到的 DASH 格式编号。网页列出的权益或可购买的清晰度不能生成下载选项。
BILI_FORMATS = {
    6: '240P', 16: '360P', 32: '480P', 64: '720P', 74: '720P 60帧', 80: '1080P',
    112: '1080P 高码率', 116: '1080P 60帧', 120: '4K', 125: 'HDR 真彩',
    126: '杜比视界', 127: '8K',
}


def bili_quality(fmt, stream):
    """沿用桌面版按官方画质分组的规则，但不能把声称的分辨率套到另一个实测流上。"""
    tier = fmt.get('quality')
    if (type(tier) is not int or tier not in BILI_FORMATS or stream.get('vcodec') == 'none'
            or not stream.get('height') or not stream.get('width')
            or any(fmt.get(k) != stream[k] for k in ('width', 'height'))):
        return
    if (tier in (74, 116) and not 50 <= (stream.get('fps') or 0) <= 65
            or tier == 120 and max(stream['width'], stream['height']) < 3800
            or tier == 127 and max(stream['width'], stream['height']) < 7600):
        return
    stream.update(quality=tier, format=BILI_FORMATS[tier])
    if fmt.get('dynamic_range') in ('DV', 'HDR10'):
        stream['dynamic_range'] = fmt['dynamic_range']


def site_name(url):
    host = (urlsplit(url).hostname or '').rstrip('.')
    return next((name for name, domains in SITES.items()
                 if any(host == d or host.endswith('.' + d) for d in domains)), None)


def extractor_classes(site):
    from app import extractors as project

    if site == '抖音':
        return [project.DouyinShareIE]
    if site == '汽水音乐':
        return [project.QishuiTrackIE]
    if site == '快手':
        return [project.KuaishouShareIE]
    if site == '小红书':
        return [project.XiaoHongShuNoteIE]
    if site == '哔哩哔哩':
        from yt_dlp.extractor.bilibili import BiliBiliIE, BilibiliAudioIE
        project.install_once('bilibili', project._patch_bilibili)
        return [project.BilibiliOpusIE, BiliBiliIE, BilibiliAudioIE]
    if site == 'YouTube':
        from yt_dlp.extractor.youtube import YoutubeIE
        return [YoutubeIE]
    if site == 'TikTok':
        from yt_dlp.extractor.tiktok import TikTokIE, TikTokVMIE
        for key in ('tiktok_web', 'tiktok_app'):
            project.install_once(key, lambda k=key: project._patch_tiktok(project.PATCHES[k][0][2]))
        return [project._tiktok_photo_ie(), TikTokIE, TikTokVMIE]
    if site == 'Instagram':
        from yt_dlp.extractor.instagram import InstagramIE
        project.install_once('instagram', project._patch_instagram)
        return [InstagramIE]
    if site == 'X':
        from yt_dlp.extractor.twitter import TwitterIE
        project.install_once('twitter', project._patch_twitter)
        return [TwitterIE]
    if site == 'Vimeo':
        from yt_dlp.extractor.vimeo import VimeoIE
        return [VimeoIE]
    if site == 'Reddit':
        from yt_dlp.extractor.reddit import RedditIE
        return [RedditIE]
    return []


def candidates(fmt):
    if fmt.get('format_id') == 'gallery' or fmt.get('has_drm') or fmt.get('protocol') == 'mhtml':
        return []
    url, protocol = fmt.get('url'), fmt.get('protocol')
    if protocol in ('http_dash_segments', 'm3u8_native', 'm3u8') or fmt.get('fragments'):
        return [fmt.get('manifest_url') or url]
    if protocol not in (None, 'http', 'https'):
        return []
    return [fmt.get('vd_verified_url'), url, *(fmt.get('url_candidates') or [])[:2]]


def checked_formats(inspector, info, ref, playback=None):
    streams, seen = [], set()
    last = None
    entries = info.get('formats') or [info]
    truncated = len(entries) > 256
    bili = ref == 'https://www.bilibili.com/'
    # 先看高分辨率、独立音轨，再看其他候选。对过多同类编码先各取一种。
    def rank(f):
        def number(field):
            value = f.get(field)
            return value if isinstance(value, (int, float)) else 0
        sound = f.get('vcodec') == 'none'
        # 配音很多的视频，核对的名额先给原声。不然轮不到它，画面就只能配上外语
        return sound, number('height'), number('language_preference') if sound else 0, number('tbr')
    ordered = sorted((f for f in entries[:256] if isinstance(f, dict) and f.get('protocol') != 'mhtml'),
                     key=rank, reverse=True)
    primary, rest, keys = [], [], set()
    verified_sizes = set()

    def playback_size(fmt):
        # TikTok 的同一清晰度会分配多条地址。只在首个有声版本实测成功后忽略其同档备选。
        if not playback or not fmt.get('height') or not fmt.get('width'):
            return None
        return fmt['width'], fmt['height'], fmt.get('fps'), fmt.get('dynamic_range')

    for fmt in ordered:
        key = playback_size(fmt) or (*rank(fmt)[:2], fmt.get('quality') if bili else None)
        (rest if key in keys else primary).append(fmt)
        keys.add(key)
    lock = threading.Lock()

    def probe(fmt):
        if fmt.get('has_drm'):
            return [], Problem('protected', PROTECTED)
        issue = None
        for url in candidates(fmt):
            with lock:
                if not isinstance(url, str) or url in seen:
                    continue
                if len(seen) >= 18:
                    return [], Problem('limited', LIMITED)
                seen.add(url)
            try:
                ticket = playback.issue(url, ref) if playback else None
                values = inspector.read(url, ref, playback=ticket) if ticket else inspector.read(url, ref)
            except Problem as exc:
                if exc.code == 'privacy' or 'HTTP 429' in str(exc):
                    raise
                issue = exc
                continue
            return values, issue
        return [], issue

    def parallel(fmt):
        # 仅对这几个平台的常规媒体 CDN 做小批量并发。站点登录、网页仍串行，清单一份一份来（里面的各档最多三个一起）。
        urls = [u for u in candidates(fmt) if isinstance(u, str)]
        try:
            return (bool(urls) and fmt.get('protocol') in (None, 'https')
                    and not fmt.get('fragments')
                    and all(urlsplit(u).scheme == 'https' and (urlsplit(u).hostname or '').endswith(
                        ('.googlevideo.com', '.bilivideo.com', '.bilivideo.cn', '.twimg.com')) for u in urls))
        except ValueError:
            return False

    queue = primary + rest
    with ThreadPoolExecutor(max_workers=3) as pool:
        while queue:
            if len(streams) >= MAX_TRACKS or len(seen) >= 18:
                truncated = True
                break
            batch = [queue.pop(0)]
            if playback_size(batch[0]) in verified_sizes:
                continue
            if parallel(batch[0]):
                while queue and len(batch) < min(3, 18 - len(seen)) and parallel(queue[0]):
                    batch.append(queue.pop(0))
            results = pool.map(probe, batch) if len(batch) > 1 else [probe(batch[0])]
            for fmt, (values, issue) in zip(batch, results):
                if issue:
                    last = issue
                for stream in values:
                    if len(values) == 1:
                        size = playback_size(fmt)
                        if (size and size[:2] == (stream.get('width'), stream.get('height'))
                                and stream.get('vcodec') != 'none' and stream.get('acodec') != 'none'):
                            verified_sizes.add(size)
                        for k in ('fps', 'tbr', 'abr', 'language_preference'):
                            number = fmt.get(k)
                            if k == 'fps' and (stream.get(k) or bili):
                                continue
                            if isinstance(number, (float, int)) and -100 <= number <= 10**7:
                                stream[k] = number
                        if bili:
                            bili_quality(fmt, stream)
                    stream['format_id'] = str(len(streams) + 1)
                    streams.append(stream)
    if not streams and last and not info.get('vd_gallery'):
        raise last
    if (last or truncated or len(streams) > MAX_TRACKS) and LIMITED not in inspector.warnings:
        inspector.warnings.append(LIMITED)
    return streams[:MAX_TRACKS]


def to_item(inspector, info, site, url, playback=None):
    from app import song_tags
    from app.core import preview_note
    from app.core.gallery import gallery_items
    from .site_session import MEDIA_ORIGINS, login_route

    if info.get('is_live') or info.get('live_status') in ('is_live', 'is_upcoming'):
        raise Problem('live', LIVE)
    if info.get('has_drm'):
        raise Problem('protected', PROTECTED)
    if info.get('availability') in ('private', 'needs_auth', 'premium_only', 'subscriber_only'):
        raise Problem('access', LOGIN)
    if len(info.get('vd_gallery') or []) > MAX_IMAGES:
        raise Problem('gallery', '图集超过本地助手一次支持的数量。')
    # 不把短链接、分享参数或账号页地址带进媒体计划。
    ref = MEDIA_ORIGINS.get(site) or origin_referer(url)
    if site == 'TikTok' and login_route(site, urlsplit(url), 'GET'):
        ref = urlsplit(url)._replace(query='', fragment='').geturl()
    images = inspector.gallery([img['url'] for img in gallery_items(info)], ref)
    formats = checked_formats(inspector, info, ref, playback)
    if (site == 'TikTok' and not images and formats and all(f.get('vcodec') == 'none' for f in formats)):
        inspector.warnings.append('TikTok 只核实到音频，可能是配乐。未取得可用的视频画面。')
    if not formats and not images:
        if site == 'YouTube':
            from .site_reader import NO_FORMATS
            raise Problem('site', NO_FORMATS)
        raise Problem('empty', NO_MEDIA)
    thumb = info.get('thumbnail') or next((f.get('url') for f in reversed(info.get('thumbnails') or [])
                                          if f.get('url')), None)
    cover = cover_ref(inspector.net, thumb, ref) if not images else None
    extra = {}
    if site == '哔哩哔哩' and all(f.get('format') for f in formats if f.get('vcodec') != 'none'):
        extra['extractor_key'] = 'BiliBili'
    item = media_item(info.get('title') or site, formats, cover, images, site, extra=extra)
    if site == '汽水音乐':           # 存下来都叫「音频」，是哪首歌、谁唱的写在文件里面。歌词太长（两万字）命令行放不下，不写
        tags = {k: v for k, v in song_tags.of(dict(info, extractor_key='QishuiTrack')).items() if len(v) < 20000}
        for option in item['options']:
            if option['kind'] in ('audio', 'mp3'):
                option['_tags'] = tags
        if note := preview_note(info):          # 会员歌：问的时候、下完以后都要说清楚只有一段
            item['notice'] = note
    return item


def desktop_url(url):
    """手机浏览器里复制的 B站视频地址是 m. 开头的，提取器只认 www. 的，编号和参数都一样"""
    return re.sub(r'(?i)^(https?://)m(?=\.bilibili\.com/video/)', r'\1www', url)


def extract(inspector, url, depth=0, *, allow_login=False):
    site = site_name(url)
    if not site:
        return None
    url = desktop_url(url)
    if depth > 2:
        raise Problem('site', NO_MEDIA)
    from .site_reader import NO_INFO, Reader
    from .site_session import direct_site, login_route

    if site == '哔哩哔哩' and urlsplit(url).hostname in ('b23.tv', 'bili2233.cn'):
        # 只看它跳到哪，不去要后面那一页。B站的网页说了不要压缩也照样发压缩的，去要就报错，每条短链都解析不了（2026-12-23 碰到）
        with inspector.net.open(url, metadata_limit=MAX_PAGE, first_location=True) as (_, final):
            pass
        if site_name(final) != site or final == url:
            raise Problem('site', NO_INFO)
        return extract(inspector, final, depth+1, allow_login=allow_login and urlsplit(url).scheme == 'https')
    cls = next((ie for ie in extractor_classes(site) if ie.suitable(url)), None)
    if not cls:
        return None
    items = []
    with Reader(inspector, site) as reader:
        if allow_login and direct_site(site, url):
            from .local_login import site_login
            try:
                reader.session.authorize(inspector.net, site_login(inspector.runtime, site))
            except Problem:
                inspector.warnings.append(NO_LOGIN)
        if site == '哔哩哔哩':
            from yt_dlp.extractor.bilibili import BiliBiliDynamicIE
            reader.add_info_extractor(BiliBiliDynamicIE())
        info = None
        if site == '抖音' and allow_login:
            from .douyin_page import extract as desktop_page
            info = desktop_page(inspector.runtime, reader, url)
        if info is None:
            info = reader.read(url, cls)
        if not info:
            raise Problem('site', NO_INFO)
        # 网址里写着 p=1，编号就带 _p1（手机分享出来的都这样）。真有好几 P 的，标题里才有「 p01 分P名」
        if (site == '哔哩哔哩' and (part := re.search(r'_p(\d+)$', str(info.get('id'))))
                and f' p{int(part[1]):02d} ' in str(info.get('title'))):
            inspector.warnings.append(PARTS.format(part[1]))
        multiple = info.get('_type') in ('multi_video', 'playlist')
        entries = info.get('entries', []) if multiple else [info]
        last = None
        for entry in itertools.islice(entries, MAX_ITEMS):
            if not isinstance(entry, dict):
                continue
            try:
                if entry.get('_type') in ('url', 'url_transparent'):
                    target = entry.get('url')
                    dest = inspector.net.valid(target)
                    if site_name(target) != site or url == target:
                        raise Problem('site', NO_INFO)
                    # TikTok 的短链提取器只用 HEAD 定位作品。只把本人发来的官方短链
                    # 解析为同站规范作品页时保留授权，网页嵌入和其他递归不继承。
                    original = urlsplit(url)
                    canonical = (allow_login and site == 'TikTok' and original.scheme == 'https'
                                 and (original.hostname in ('vm.tiktok.com', 'vt.tiktok.com')
                                      or original.hostname == 'www.tiktok.com' and original.path.startswith('/t/'))
                                 and login_route(site, dest, 'GET'))
                    items.extend(extract(inspector, target, depth+1, allow_login=canonical) or [])
                else:
                    if reader.session.local:
                        # 不让登录后的页面标题、用户名或账号信息进入会话和默认文件名。
                        entry = dict(entry, title=f'{site} 作品')
                    items.append(to_item(inspector, entry, site, url, reader.session.playback))
            except Problem as exc:
                last = exc
            if len(items) >= MAX_ITEMS:
                break
        if not items:
            raise reader.last_issue or last or Problem('site', NO_INFO)
        if (last or reader.last_issue) and LIMITED not in inspector.warnings:
            inspector.warnings.append(LIMITED)
        return items
