"""图文资源与文件下载。"""
import contextlib
import os
import re
import time
from urllib.parse import urlsplit
from .. import core, douyin_source, fastdl


# 旧任务使用的三个标识保持不变。单选视频不涉及图片质量。
_PARTS = {
    'gallery': (True, False, False),
    'gallery+live': (True, True, False),
    'gallery+motion': (False, False, True),
    'gallery+video': (False, True, False),
    'gallery+image+motion': (True, False, True),
    'gallery+video+motion': (False, True, True),
    'gallery+live+motion': (True, True, True),
}


def save_parts(fmt):
    """是否分别保留静图、独立短片、合成动态照片。"""
    return _PARTS[fmt.removesuffix('+compressed')]


def save_label(fmt):
    return ' + '.join(name for name, wanted in zip(('图片', '视频', '动态照片'), save_parts(fmt)) if wanted)


def _picture_source(info, img, compressed):
    """旧版卡片可能仍把水印版列在前面。压缩图没有干净地址时，改用同页原图在本机压缩。"""
    src = (img.get('compressed') if compressed else None) or img
    urls = [src['url'], *(src.get('alt_urls') or [])]
    if info.get('extractor_key') == 'DouyinShare':
        clean = douyin_source.unmarked(urls)
        if not clean and src is not img:
            return _picture_source(info, img, False)
        urls = clean or urls
    return src, urls


def gallery_items(info):
    """图文的每张图（选图片的网格用）：[{'i': 第几张（从 1 起）, 'thumb': 小图地址, 'url': 原图, 'headers': 请求头,
    'live': 有没有实况视频, 'width', 'height'}]"""
    out = []
    for i, img in enumerate((info or {}).get('vd_gallery') or [], 1):
        url, thumb = img['url'], img.get('thumb')
        if info.get('extractor_key') == 'DouyinShare':
            url = _picture_source(info, img, False)[1][0]
            if thumb and not douyin_source.unmarked([thumb]):
                thumb = _picture_source(info, img, True)[1][0]
        out.append({'i': i, 'thumb': thumb or url, 'url': url,
                    'headers': img.get('http_headers') or info.get('http_headers') or {},
                    'live': bool((img.get('live') or {}).get('url')),
                    'width': img.get('width') or 0, 'height': img.get('height') or 0})
    return out


def picked_label(label, info, pick):
    """图文只选了几张时，清晰度框里跟着写「所选 2 张图片」（原来是「全部 17 张图片」），实况视频也只数选中的。
    手机版是 MainViewModel.kt 的 pickedLabel，改这里要一起改。"""
    if not pick:
        return label
    lives = sum(1 for it in gallery_items(info) if it['live'] and it['i'] in pick)
    label = re.sub(r'^全部 \d+ 张图片', f'所选 {len(pick)} 张图片', label)
    label = re.sub(r'^\d+ 段实况视频', f'{lives} 段实况视频' if lives else '所选图片没有实况视频', label)
    label = re.sub(r'其中 \d+ 张存成动态照片', f'其中 {lives} 张存成动态照片', label)
    return re.sub(r' \+ \d+ 段实况视频', f' + {lives} 段实况视频' if lives else '（都没有实况视频）', label)


def gallery_files(info, with_live=True, pick=None, codec_pref='compat', compressed=False):
    """图文要下载的文件：[(第几张, [地址, 备用地址…], 请求头, 扩展名, 是不是实况视频)]。
    pick：只要这几张（第几张，从 1 起）；None = 全部。codec_pref：实况有 H.264 版本时，看重兼容就用它，否则用原片"""
    out = []
    pick = set(pick) if pick else None
    for i, img in enumerate((info or {}).get('vd_gallery') or [], 1):
        if pick is not None and i not in pick:
            continue
        headers = img.get('http_headers') or info.get('http_headers') or {}
        # 没有单独的压缩地址时仍下原图，两个客户端各自用本地图片库压缩。缩略图永远不作为下载源。
        src, urls = _picture_source(info, img, compressed)
        out.append((i, urls, src.get('http_headers') or headers, src.get('ext') or 'jpg', False))
        live = img.get('live') or {}
        if with_live and live.get('url'):
            urls = [live['url'], *(live.get('alt_urls') or [])]
            if live.get('h264'):
                urls.insert(0 if codec_pref in ('compat', 'h264') else 1, live['h264'])
            if info.get('extractor_key') == 'DouyinShare':
                urls = douyin_source.unmarked(urls) or urls
            out.append((i, urls, live.get('http_headers') or headers, live.get('ext') or 'mp4', True))
    return out


def _check_atlas(old, new):
    """快手同一图集可能切换 CDN 和 JPG/WebP。作品或图片序号对不上时，不拿新视频拼旧照片。"""
    if old.get('extractor_key') != 'KuaishouShare':
        return
    previous = old.get('vd_source_id') or old.get('id')
    current = new.get('vd_source_id') or new.get('id')
    if previous and str(previous) != str(current):
        raise core.yt().DownloadError('快手作品已变化，请重新解析')
    for was, now in zip(old['vd_gallery'], new['vd_gallery']):
        before = urlsplit(was.get('url') or '').path
        after = urlsplit(now.get('url') or '').path
        if before.startswith('/ufile/atlas/'):
            before, after = os.path.splitext(before)[0], os.path.splitext(after)[0]
        if before != after and (was.get('live') or now.get('live') or before.startswith('/ufile/atlas/')):
            raise core.yt().DownloadError('快手图集的图片顺序或内容有变化，请重新解析')


def keep_lives(old, new):
    """重新解析了图文，张数一样。抖音的哪几张带着实况视频，要打开作品的网页才知道，这次没打开的一张也没有写：原来有的照旧，不然只下了图片就当成下完了。
    写了的、别的网站的照这次的：小红书的笔记能改，图片会换先后"""
    _check_atlas(old, new)
    site = old.get('extractor_key')
    if site == 'KuaishouShare' or (site == 'DouyinShare' and not any(i.get('live') for i in new['vd_gallery'])):
        for was, now in zip(old['vd_gallery'], new['vd_gallery']):
            if not (was.get('live') or {}).get('url') or (now.get('live') or {}).get('url'):
                continue
            now['live'] = was['live']


def renewed_files(old, new, jobs, codec_pref='compat', compressed=False):
    """图片的地址过期了（抖音、小红书的只管几个小时），重新解析了一次：jobs 里没下成的这几个换上新地址，按第几张、是不是实况视频对。
    张数变了，分不清哪张是哪张：抛错"""
    if len(new.get('vd_gallery') or ()) != len(old['vd_gallery']):
        raise core.yt().DownloadError('这篇图文改过了，图片的张数和原来不一样：请重新解析一次再下载')
    _check_atlas(old, new)
    fresh = {(j[0], j[4]): j for j in gallery_files(new, True, None, codec_pref, compressed)}
    return [fresh.get((j[0], j[4]), j) for j in jobs]


def gallery_paths(ydl, info, title, outtmpl, jobs):
    """图文的保存位置。返回 (每个文件的路径, 任务的「文件」)：
    帖子里只有一张图（没有实况）→ 和视频一样按文件名模板存成一个文件；
    多张 → 按文件名模板建一个文件夹，里面是「标题_01.jpg」「标题_01.mp4」（实况视频和它那张图同名）。
    只选了其中几张时也放进文件夹、保留原来的序号（标题_07.jpg），以后再补下别的几张不会冲突"""
    from yt_dlp.utils import sanitize_filename
    base = ydl.prepare_filename({**info, 'ext': 'jpg'}, outtmpl=outtmpl)
    base = base[:-4] if base.lower().endswith('.jpg') else os.path.splitext(base)[0]
    suffix = ' [压缩图]' if info.get('_vd_compressed') else ''
    base += suffix
    count = len((info or {}).get('vd_gallery') or []) or len(jobs)
    if info.get('extractor_key') == 'Pixiv':
        # 单张、选页、整本都用同一作品目录。相同标题的作品按编号区分。
        work = str(info.get('id') or '')
        if not re.fullmatch('[1-9][0-9]{0,19}', work):
            raise ValueError('Pixiv 作品编号无效，请重新解析')
        name = sanitize_filename(title or info.get('title') or 'Pixiv')[:90].strip(' .') or 'Pixiv'
        folder = os.path.join(os.path.dirname(base), f'{name} [Pixiv {work}]{suffix}')
        width = max(3, len(str(count)))
        return [os.path.join(folder, f'{i:0{width}d}.{ext}') for i, _u, _h, ext, _live in jobs], folder
    if len(jobs) == 1 and count == 1:
        path = f'{base}.{jobs[0][3]}'
        return [path], path
    width = max(2, len(str(count)))
    short = sanitize_filename(title or info.get('id') or 'image')[:40].strip(' .') or 'image'
    return [os.path.join(base, f'{short}_{i:0{width}d}.{ext}') for i, _u, _h, ext, _live in jobs], base


IMAGE_EXTS = ('jpg', 'png', 'webp', 'gif', 'heic', 'avif', 'jpeg')
VIDEO_EXTS = ('mp4', 'mov', 'webm')


def sniff_ext(head):
    """按文件开头的几个字节认出真正的格式（网站给的扩展名常常不对：小红书原图可能是 HEIC / PNG）。认不出返回 ''"""
    if head[:3] == b'\xff\xd8\xff':
        return 'jpg'
    if head[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if head[:4] == b'GIF8':
        return 'gif'
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'webp'
    if head[4:8] == b'ftyp':
        brand = head[8:12]
        if brand in (b'heic', b'heix', b'hevc', b'heim', b'heis', b'mif1', b'msf1'):
            return 'heic'
        if brand in (b'avif', b'avis'):
            return 'avif'
        if brand in (b'M4A ', b'M4B ', b'M4P ', b'kvif'):  # KVIF 静图也以 ftyp 开头，不能当作 MP4
            return ''
        if brand == b'qt  ':
            return 'mov'
        return 'mp4'
    if head[:4] == b'\x1a\x45\xdf\xa3':
        return 'webm'
    return ''


def existing_variant(path, video=False):
    """同名但扩展名可能被纠正过的已下载文件（续传时判断这张图下过没有）"""
    stem = os.path.splitext(path)[0]
    for ext in (os.path.splitext(path)[1].lstrip('.'), *(VIDEO_EXTS if video else IMAGE_EXTS)):
        p = f'{stem}.{ext}'
        if ext and core._file_size(p) > 0:
            return p
    return ''


def _put(tmp, dest, should_stop):
    """改成正式的文件名。Windows 上常被杀毒软件，或者同一篇图文的另一个任务短暂占着：等一会儿再试，和下视频时一样"""
    for wait in (*(core._FILE_RETRY_WAIT if os.name == 'nt' else ()), None):
        try:
            return os.replace(tmp, dest)
        except PermissionError:
            if wait is None:
                raise
        until = time.monotonic() + wait
        while time.monotonic() < until:
            if should_stop and should_stop():
                raise core._Stopped()
            time.sleep(0.05)


def fetch_file(ydl, urls, headers, dest, on_bytes=None, should_stop=None, chunk=256 * 1024):
    """下载一个小文件（图片 / 实况视频）：先写 dest.part，下完改名。地址依次试，网站返回网页（不是图片 / 视频）也算失败。
    扩展名和文件真实格式不符时按真实格式改名。on_bytes(增加的字节数)：失败时会把这个地址已经报过的字节数减回去。
    返回 (文件大小, 最终路径)。"""
    from yt_dlp.networking import Request
    from yt_dlp.networking.exceptions import HTTPError
    tmp = dest + '.part'
    if getattr(ydl, 'vd_gallery_files', False) is True:
        import uuid
        tmp += '.' + uuid.uuid4().hex
    clean = {k: v for k, v in (headers or {}).items() if k.lower() not in ('cookie', 'range')}
    last = None
    pixiv_image = getattr(ydl, 'vd_pixiv_images', False) is True
    if pixiv_image:
        from .. import pixiv
    for url in urls:
        if isinstance(last, HTTPError):  # 换地址时关掉上一个错误响应。最终抛出的仍交给调用方读取。
            with contextlib.suppress(OSError):
                last.close()
        n = 0
        try:
            resp = ydl.urlopen(Request(url, headers=clean))
            try:
                if pixiv_image:
                    size = pixiv.check_image_response(url, resp)
                ctype = (resp.headers.get('Content-Type') or '').lower()
                if 'text/html' in ctype or 'application/json' in ctype:
                    raise fastdl.DownloadFailed(fastdl.PAGE_TEXT)       # 地址过期了的常常这样：两端都会重新解析一次
                with open(tmp, 'wb') as f:
                    while True:
                        if should_stop and should_stop():
                            raise core._Stopped()
                        block = resp.read(chunk)
                        if not block:
                            break
                        f.write(block)
                        n += len(block)
                        if on_bytes:
                            on_bytes(len(block))
                if pixiv_image and size is not None and n != size:
                    raise pixiv.PixivError('Pixiv 图片未完整下载，请重试')
            finally:
                resp.close()
            if not n:
                raise OSError('下载到的文件是空的')
            with open(tmp, 'rb') as f:
                real = sniff_ext(f.read(16))
                if real in ('mp4', 'mov') and clean.get('Referer') == 'https://m.gifshow.com/':
                    from ..motion_video import has_video_track
                    if not has_video_track(f, n):
                        raise fastdl.DownloadFailed('快手返回的文件不含完整视频轨')
            if pixiv_image and real not in IMAGE_EXTS:
                raise pixiv.PixivError('Pixiv 未返回可识别的原图，请重新解析')
            if pixiv_image and should_stop and should_stop():
                raise core._Stopped()
            cur = os.path.splitext(dest)[1].lstrip('.').lower().replace('jpeg', 'jpg')
            # 错误页、封面也可能以 200 返回。实况视频不能改名成同序号的图片，覆盖已保存的原图。
            if ((cur in IMAGE_EXTS and real not in IMAGE_EXTS)
                    or (cur in VIDEO_EXTS and real not in VIDEO_EXTS)):
                raise fastdl.DownloadFailed(fastdl.PAGE_TEXT)
            if real and real != cur:
                dest = f'{os.path.splitext(dest)[0]}.{real}'
            _put(tmp, dest, should_stop)
            return n, dest
        except (core._Stopped, fastdl.Cancelled):
            if getattr(ydl, "vd_gallery_files", False) is True:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            raise core._Stopped() from None
        except Exception as e:  # noqa: BLE001 - 换下一个地址
            last = e
            if n and on_bytes:
                on_bytes(-n)
            if isinstance(e, PermissionError):      # 存不进去，换个地址也没用
                break
    try:
        os.remove(tmp)
    except OSError:
        pass
    raise last or OSError('没有下载地址')
