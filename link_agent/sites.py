"""平台只负责定位作品。真实流、封面和音轨的判定与普通网页共用。"""
import itertools
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from .catalog import MAX_IMAGES, MAX_ITEMS, MAX_TRACKS, media_item
from .inspect import LIMITED, cover_ref
from .network import LOGIN, NO_MEDIA, origin_referer
from .runtime import Problem
from .segments import LIVE, PROTECTED

SITES = {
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


def site_name(url):
    host = (urlsplit(url).hostname or '').rstrip('.')
    return next((name for name, domains in SITES.items()
                 if any(host == d or host.endswith('.' + d) for d in domains)), None)


def extractor_classes(site):
    from app import extractors as project

    if site == '抖音':
        return [project.DouyinShareIE]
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


def checked_formats(inspector, info, ref):
    streams, seen = [], set()
    last = None
    entries = info.get('formats') or [info]
    truncated = len(entries) > 256
    # 先看高分辨率、独立音轨，再看其他候选。对过多同类编码先各取一种。
    def rank(f):
        def number(field):
            value = f.get(field)
            return value if isinstance(value, (int, float)) else 0
        return f.get('vcodec') == 'none', number('height'), number('tbr')
    ordered = sorted((f for f in entries[:256] if isinstance(f, dict) and f.get('protocol') != 'mhtml'),
                     key=rank, reverse=True)
    primary, rest, keys = [], [], set()
    for fmt in ordered:
        key = rank(fmt)[:2]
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
                values = inspector.read(url, ref)
            except Problem as exc:
                if exc.code == 'privacy' or 'HTTP 429' in str(exc):
                    raise
                issue = exc
                continue
            return values, issue
        return [], issue

    def parallel(fmt):
        # 仅对两个平台的常规媒体 CDN 做小批量并发。站点登录、网页和清单仍串行。
        urls = [u for u in candidates(fmt) if isinstance(u, str)]
        try:
            return (bool(urls) and fmt.get('protocol') in (None, 'https')
                    and not fmt.get('fragments')
                    and all(urlsplit(u).scheme == 'https' and (urlsplit(u).hostname or '').endswith(
                        ('.googlevideo.com', '.bilivideo.com', '.bilivideo.cn')) for u in urls))
        except ValueError:
            return False

    queue = primary + rest
    with ThreadPoolExecutor(max_workers=3) as pool:
        while queue:
            if len(streams) >= MAX_TRACKS or len(seen) >= 18:
                truncated = True
                break
            batch = [queue.pop(0)]
            if parallel(batch[0]):
                while queue and len(batch) < min(3, 18 - len(seen)) and parallel(queue[0]):
                    batch.append(queue.pop(0))
            results = pool.map(probe, batch) if len(batch) > 1 else [probe(batch[0])]
            for fmt, (values, issue) in zip(batch, results):
                if issue:
                    last = issue
                for stream in values:
                    if len(values) == 1:
                        for k in ('fps', 'tbr', 'abr', 'language_preference'):
                            number = fmt.get(k)
                            if isinstance(number, (float, int)) and -100 <= number <= 10**7:
                                stream[k] = number
                    stream['format_id'] = str(len(streams) + 1)
                    streams.append(stream)
    if not streams and last and not info.get('vd_gallery'):
        raise last
    if (last or truncated or len(streams) > MAX_TRACKS) and LIMITED not in inspector.warnings:
        inspector.warnings.append(LIMITED)
    return streams[:MAX_TRACKS]


def to_item(inspector, info, site, url):
    from app.core.gallery import gallery_items
    from .site_session import MEDIA_ORIGINS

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
    images = inspector.gallery([img['url'] for img in gallery_items(info)], ref)
    formats = checked_formats(inspector, info, ref)
    if not formats and not images:
        if site == 'YouTube':
            from .site_reader import NO_FORMATS
            raise Problem('site', NO_FORMATS)
        raise Problem('empty', NO_MEDIA)
    thumb = info.get('thumbnail') or next((f.get('url') for f in reversed(info.get('thumbnails') or [])
                                          if f.get('url')), None)
    cover = cover_ref(inspector.net, thumb, ref) if not images else None
    return media_item(info.get('title') or site, formats, cover, images, site)


def extract(inspector, url, depth=0, *, allow_login=False):
    site = site_name(url)
    if not site:
        return None
    if depth > 2:
        raise Problem('site', NO_MEDIA)
    from .site_reader import NO_INFO, Reader
    from .site_session import direct_site

    if site == '哔哩哔哩' and urlsplit(url).hostname in ('b23.tv', 'bili2233.cn'):
        with inspector.net.open(url, span='bytes=0-2047') as (_, final):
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
                inspector.warnings.append('本地登录不可用，本次以访客身份解析。可在本机重新登录或导入。')
        if site == '哔哩哔哩':
            from yt_dlp.extractor.bilibili import BiliBiliDynamicIE
            reader.add_info_extractor(BiliBiliDynamicIE())
        info = reader.read(url, cls)
        if not info:
            raise Problem('site', NO_INFO)
        multiple = info.get('_type') in ('multi_video', 'playlist')
        entries = info.get('entries', []) if multiple else [info]
        last = None
        for entry in itertools.islice(entries, MAX_ITEMS):
            if not isinstance(entry, dict):
                continue
            try:
                if entry.get('_type') in ('url', 'url_transparent'):
                    target = entry.get('url')
                    inspector.net.valid(target)
                    if site_name(target) != site or url == target:
                        raise Problem('site', NO_INFO)
                    items.extend(extract(inspector, target, depth+1) or [])
                else:
                    if reader.session.local:
                        # 不让登录后的页面标题、用户名或账号信息进入会话和默认文件名。
                        entry = dict(entry, title=f'{site} 作品')
                    items.append(to_item(inspector, entry, site, url))
            except Problem as exc:
                last = exc
            if len(items) >= MAX_ITEMS:
                break
        if not items:
            raise reader.last_issue or last or Problem('site', NO_INFO)
        if (last or reader.last_issue) and LIMITED not in inspector.warnings:
            inspector.warnings.append(LIMITED)
        return items
