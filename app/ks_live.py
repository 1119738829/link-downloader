"""快手图集的逐图实况片段。只读明确的清单字段，不在整篇文本里猜地址。"""
import json
import re
from urllib.parse import unquote, urlsplit


_FLAGS = ('isLivePhoto', 'mIsLivePhoto', 'is_live')
_TYPES = {'video/mp4': 'mp4', 'video/quicktime': 'mov', 'video/mov': 'mov', 'video/webm': 'webm'}


def _items(value):
    return value if isinstance(value, list) else [value] if value is not None else []


def _representations(info):
    if info.get('live_url') and info.get('static_url'):
        yield {}, {}, {'url': info['live_url'], 'backupUrls': info.get('backup_urls')}
    for key in ('streamManifest', 'mMediaManifest'):
        manifest = info.get(key)
        if isinstance(manifest, str):
            try:
                manifest = json.loads(manifest)
            except (ValueError, RecursionError):
                continue
        if not isinstance(manifest, dict):
            continue
        for group in _items(manifest.get('adaptationSet')):
            if isinstance(group, dict):
                for rep in _items(group.get('representation')):
                    yield manifest, group, rep
        for name in ('highestResolutionRep', 'repList'):
            for rep in _items(manifest.get(name)):
                yield manifest, {}, rep


def video_hint(*layers):
    """None 表示不应采纳，空串表示必须靠地址后缀确认。音频组即使以 mp4 结尾也不能用。"""
    hint = ''
    for layer in layers:
        if layer.get('isAudio') is True or layer.get('isCover') is True:
            return None
        for key in ('mimeType', 'contentType', 'mediaType', 'type', 'kind', 'role'):
            label = str(layer.get(key, '')).split(';', 1)[0].strip().lower()
            if label.startswith(('audio', 'image', 'music', 'cover', 'thumb', 'poster', 'text')):
                return None
            if label.startswith('video/'):
                if label not in _TYPES:
                    return None
                hint = _TYPES[label]
            elif label == 'video':
                hint = hint or 'video'
        codec = str(layer.get('videoCodec') or layer.get('codecs') or layer.get('codec') or '').lower()
        if codec.startswith(('mp4a', 'aac', 'opus', 'vorbis', 'mp3', 'flac', 'none')):
            return None
        if codec.startswith(('avc', 'hevc', 'h26', 'hvc', 'hev1', 'vp8', 'vp9', 'vp0', 'av1', 'av01')):
            hint = hint or 'video'
    return None if not hint and any(layer.get('audioCodec') for layer in layers) else hint


def _address(value, hint):
    if not isinstance(value, str) or re.search(r'[\s\\\x00-\x1f]', value):
        return
    try:
        url = urlsplit(value)
        if url.scheme not in ('http', 'https') or not url.hostname or url.username is not None or url.port == 0:
            return
    except ValueError:
        return
    path = unquote(url.path).lower()
    if re.search(r'/(?:audio|music|cover|thumb|thumbnail|poster)(?:[./_-]|$)', path):
        return
    name = path.rsplit('/', 1)[-1]
    if '.' in name:
        ext = name.rsplit('.', 1)[1]
        if ext not in _TYPES.values() or hint not in ('', 'video', ext):
            return
    elif hint and (name or url.query):
        ext = 'mp4' if hint == 'video' else hint
    else:
        return
    return value, ext


def _number(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _best(info):
    best, score = None, None
    for manifest, group, rep in _representations(info):
        if isinstance(rep, str):
            rep = {'url': rep}
        if not isinstance(rep, dict):
            continue
        hint = video_hint(manifest, group, rep)
        if hint is None:
            continue
        raw = rep.get('videoUrl') or rep.get('url') or rep.get('kUrl') or rep.get('originUrl') or rep.get('path')
        primary = _address(raw, hint or ('video' if rep.get('videoUrl') else ''))
        if not primary:
            continue
        width, height = _number(rep.get('width')), _number(rep.get('height'))
        quality = ((width or height) * (height or width), _number(rep.get('avgBitrate') or rep.get('bitrate')))
        if score is not None and quality <= score:
            continue
        score = quality
        url, ext = primary
        # 其他清晰度的 URL 不是当前文件的镜像，尤其不能拿来续传。
        mirrors = {}
        for key in ('backupUrl', 'backupUrls'):
            for value in _items(rep.get(key)):
                if isinstance(value, dict):
                    if video_hint(value) not in ('', 'video', ext) or any(
                            str(rep[k]) != str(value[k]) for k in ('width', 'height', 'videoCodec', 'avgBitrate')
                            if k in rep and k in value):
                        continue
                    value = value.get('url')
                backup = _address(value, ext)
                if backup and backup != primary:
                    mirrors[backup[0]] = None
        best = {'url': url, 'alt_urls': list(mirrors), 'ext': ext}
    return best


def _allowed(info):
    return all(info.get(key, True) in (True, 'true', '1') for key in _FLAGS)


def paired(entry):
    # 这类清单把原图、视频、两组备用节点放在同一项中，不用重新编号。
    if isinstance(entry, dict) and _allowed(entry) and entry.get('static_url'):
        return _best(entry)


def clips(owner, count) -> dict[int, dict]:
    """以过滤无效图片前的原始下标配对。列表错位、重复下标都不能猜。"""
    if not isinstance(owner, dict) or type(count) is not int or count <= 0 or not _allowed(owner):
        return {}
    entries = owner.get('atlasLivePhotoInfos')
    if count == 1 and not entries and any(key in owner for key in _FLAGS):
        entries = [owner]
    if not isinstance(entries, list):
        return {}
    slots = {}
    for pos, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        index = entry.get('index', pos if len(entries) == count else None)
        if type(index) is int and 0 <= index < count:
            slots[index] = entry if index not in slots else None
    return {i: clip for i, entry in slots.items() if entry and _allowed(entry) and (clip := _best(entry))}


# 可选的单次补全。只从外部结果接收与作品及图片分别匹配的快手视频地址，
# 不替换图片、作者等元数据，也不保留外部服务地址、请求头或响应。
def source_url(info, original_url):
    """确认时显示的也是实际会发送的链接，不带分享参数或文案。"""
    for value in (original_url, info.get('webpage_url')):
        if not isinstance(value, str):
            continue
        url = re.split(r'[?#]', value.strip(), maxsplit=1)[0].rstrip('/')
        if re.fullmatch(r'https://v\.kuaishou(?:app)?\.com/[A-Za-z0-9_-]+', url):
            return url
        match = re.fullmatch(r'https://(?:www\.)?kuaishou\.com/short-video/([A-Za-z0-9_-]+)', url)
        if match and match[1] in (info.get('id'), info.get('vd_source_id')):
            return 'https://www.kuaishou.com/short-video/' + match[1]
    raise ValueError('未找到可提交的快手作品链接，请改为粘贴解析结果')


def _cdn_path(value):
    if not isinstance(value, str) or len(value) > 8192 or re.search(r'[\x00-\x20\\\x7f-\uffff]', value):
        return ''
    try:
        url = urlsplit(value)
        if (url.scheme not in ('https', 'http') or url.username is not None or url.fragment
                or not re.fullmatch(r'(?:[A-Za-z0-9-]+\.)+(?:wsukwai|wskwai|kwimgs|yximgs)\.com', url.netloc)):
            return ''
        return url.path.lstrip('/')
    except ValueError:
        return ''


def _still_key(url):
    path = _cdn_path(url)
    if path.startswith('ufile/atlas/'):
        return re.sub(r'\.(?:jpe?g|webp|png|kvif)$', '', path, flags=re.I)
    return path


def _external_clip(row):
    url = row.get('video') or row.get('live_url')
    if not url or not _allowed(row):
        return None
    # 不使用对方给的重定向、代理或任意站点。备用地址也必须属于快手。
    def ok(u):
        return (_cdn_path(u) and u.startswith('https://') and _address(u, '') and
                not re.search(r'(?i)%2f|%5c|(?:^|/)\.\.?(?:/|$)', urlsplit(u).path))
    if not ok(url):
        return None
    ext = _address(url, '')[1]
    alternatives = [u for u in _items(row.get('backup_urls')) if ok(u) and u != url and _address(u, ext)]
    return {'url': url, 'alt_urls': list(dict.fromkeys(alternatives)), 'ext': ext,
            'http_headers': {'Referer': 'https://m.gifshow.com/'}}


class NoClips(ValueError):
    """静态作品没有视频是正常结果。手动查询时给出反馈，自动模式不打扰。"""


def _check_response(data):
    """只把可信的错误分类交给界面。服务端消息可能包含链接、令牌或 HTML。"""
    from . import ks_request
    code = str(data.get('code'))
    if code in ('None', '0', '1', '200') and data.get('success') is not False and data.get('ok') is not False:
        return
    msg = str(data.get('msg') or data.get('message') or '')[:1000].lower()
    if code == '429' or any(w in msg for w in ('频繁', '限流', '次数上限', 'too many requests', 'rate limit')):
        raise ks_request.RateLimited('接口请求过于频繁，请稍后再试。')
    if any(w in msg for w in ('验证码', '人机验证', 'captcha')):
        raise ValueError('接口提示需要验证，已停止查询。')
    if code in ('401', '403') or any(w in msg for w in ('登录', '权限', 'unauthorized', 'forbidden')):
        raise ValueError('接口拒绝访问，请检查接口是否免登录。')
    if code == '404' or any(w in msg for w in ('不存在', '已删除', '不可见', '不支持', '私密')):
        raise ValueError('接口无法读取这个作品，请核对链接。')
    if code in ('408', '504') or any(w in msg for w in ('timeout', 'timed out', '超时')):
        raise ks_request.TransientError('接口解析超时，请稍后再试。')
    if code in ('500', '502', '503'):
        raise ks_request.TransientError('接口暂时无法解析，请稍后再试。')
    raise ValueError('接口没有成功返回实况数据，请稍后再试。')


def _pairs(info, data):
    ids = {str(x) for x in (info.get('vd_ks_photo_id'), info.get('id'), info.get('vd_source_id')) if x}
    extra = data.get('extra') if isinstance(data.get('extra'), dict) else {}
    supplied = [str(x) for x in (extra.get('aweme_id'), data.get('photoId'), data.get('photo_id')) if x is not None]
    if any(x not in ids for x in supplied):
        raise ValueError('解析结果与当前快手作品编号不符，请核对链接或重新解析原作品')
    rows = data.get('live_photo') or data.get('images')
    if rows is None or rows == []:
        raise NoClips('接口未提供逐图实况视频，原解析结果已保留')
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ValueError('实况视频列表格式有误，原解析结果已保留')
    images = info['vd_gallery']
    positions = {}
    for pos, image in enumerate(images):
        key = _still_key(image.get('url'))
        if key:
            positions[key] = pos if key not in positions else None
    matches, videos = {}, set()
    for row in rows:
        if not isinstance(row, dict) or not (clip := _external_clip(row)):
            continue
        pic = row.get('image') or row.get('static_url')
        if not pic and len(images) == len(rows) == 1 and supplied:
            pos = 0
        else:
            key = _still_key(pic)
            pos = positions.get(key)
            if pos is None or (not supplied and not key.startswith('ufile/atlas/')):
                raise ValueError('图片与当前作品对不上，无法确定实况归属，请核对解析结果')
        video_path = _cdn_path(clip['url'])
        if pos in matches or video_path in videos:
            raise ValueError('存在重复的图片或实况视频，无法安全配对')
        videos.add(video_path)
        matches[pos] = clip
    if not matches:
        if not any(isinstance(row, dict) and (row.get('video') or row.get('live_url')) for row in rows):
            raise NoClips('这份结果只有图片，没有实况视频，原图已保留')
        raise ValueError('未找到可确认来源的快手实况视频，原解析结果已保留')
    # CDN 前缀和签名可能不同。按路径复核旧片段及所有新片段，再过滤跨页的备用地址。
    # 先确定主地址归属，不能让较早出现的备用节点抢占后面一张的主视频。
    owners = {}
    for pos, image in enumerate(images):
        old = image.get('live') or {}
        for value in (old.get('url'), old.get('h264'), *_items(old.get('alt_urls'))):
            if path := _cdn_path(value):
                if owners.setdefault(path, pos) != pos:
                    owners[path] = None
    for pos, clip in matches.items():
        if owners.setdefault(_cdn_path(clip['url']), pos) != pos:
            raise ValueError('实况视频与其他图片的片段重复，原解析结果已保留')
    backups = {}
    for pos, clip in matches.items():
        for url in clip['alt_urls']:
            path = _cdn_path(url)
            if path not in owners and backups.setdefault(path, pos) != pos:
                backups[path] = None
    owners.update(backups)
    for pos, clip in matches.items():
        clip['alt_urls'] = [u for u in clip['alt_urls'] if owners[_cdn_path(u)] == pos]
    return matches


def supplement(info, text, share_url='', *, stopped=None):
    """只补当前卡片，返回新字典和实际补齐的段数。没有明确确认的作品链接时绝不联网。"""
    if info.get('extractor_key') != 'KuaishouShare' or not info.get('vd_gallery'):
        raise ValueError('请先解析快手图集或单张照片')
    raw = text.strip().lstrip('\ufeff') if isinstance(text, str) else ''
    if raw.lower().startswith('https://'):
        if not share_url:
            raise ValueError('请先确认要提交的快手链接和接口地址')
        from . import ks_request
        raw = (ks_request.query(raw, share_url) if stopped is None else
               ks_request.query(raw, share_url, stopped=stopped))
    if not raw or len(raw.encode('utf-8', 'replace')) > 2 << 20:
        raise ValueError('请粘贴不超过 2 MB 的解析结果，或填写 HTTPS 接口地址')
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError('无法读取 JSON，请粘贴完整的解析结果或填写 HTTPS 接口地址') from None
    if isinstance(data, dict):
        _check_response(data)
        data = data.get('data', data)
    if not isinstance(data, dict):
        raise ValueError('解析结果缺少作品数据')
    images = list(info['vd_gallery'])
    added = 0
    for pos, clip in _pairs(info, data).items():
        if not (images[pos].get('live') or {}).get('url'):
            images[pos] = dict(images[pos], live=clip)
            added += 1
    if not added:
        raise NoClips('本次结果没有新增实况视频，原解析结果已保留')
    updated = dict(info, vd_gallery=images, vd_ks_supplemented=True)
    updated.pop('vd_photo_movie', None)
    updated.pop('vd_still_soundtrack', None)
    return updated, added
