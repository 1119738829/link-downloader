"""手机支持的清晰度、声音和封装格式。"""


def _only_audio(formats, ok):
    """合并用的音频只留 ok() 认可的（MP4 只能装 AAC、WebM 只能装 Opus）；一条都没有就不动。"""
    audios = [f for f in formats if bridge._core._is_audio(f)]
    if not any(ok(a) for a in audios):
        return formats
    return [f for f in formats if not (f in audios and not ok(f))]


def _is_aac(a):
    """没写编码的（HLS 里单独放的声音）当成 AAC：绝大多数都是"""
    c = (a.get('acodec') or '').lower()
    return c.startswith('mp4a') or a.get('ext') == 'm4a' or (not c and bridge._core._is_audio(a))


def _is_opus(a):
    return (a.get('acodec') or '').lower().startswith('opus')


def _formats(info):
    """各档。整个网站只给一个地址的，内核不另外列出来：它自己就是一档，不写出来，下载时就说「没有找到视频格式」"""
    return info.get('formats') or [{k: v for k, v in f.items() if k == 'http_headers' or not isinstance(v, (dict, list))} for f in bridge._core._listed(info)]


def _phone_formats(info):
    """去掉这台手机合并不了 / 播放不了的 AV1、VP9 视频流，其余标上合并成哪种文件。
    VP9 只能合并成 WebM（配 Opus 音频），在 _phone_options 里另外列出。"""
    core = bridge._core
    formats = _formats(info)
    has_opus = any(_is_opus(f) and f.get('vcodec') == 'none' for f in formats)
    cache, keep = {}, []
    for f in formats:
        fam = core.codec_family(f.get('vcodec'))
        if fam in ('av1', 'vp9') and core._is_video(f) and not core._has_audio(f):
            w, h, fps = int(f.get('width') or 0), int(f.get('height') or 0), float(f.get('fps') or 0)
            hdr = (f.get('dynamic_range') or 'SDR').upper() != 'SDR'      # HDR 要解码器支持 10 位 HDR 规格
            k = (fam, w, h, round(fps), hdr)
            if k not in cache:
                try:
                    cache[k] = str(bridge._media_caps.container_for(fam, w, h, fps, hdr)) if bridge._media_caps else ''
                except Exception:  # noqa: BLE001
                    cache[k] = ''
            c = cache[k]
            if not c or (c == 'webm' and not has_opus):
                continue
            f[bridge._CONTAINER] = c
        keep.append(f)

    # vd_single：只有这一个地址，编号是内核凑的。下次换成了别的清晰度也还叫这个，重新解析时要核对（_refresh_info）
    return {**info, 'formats': keep, **({'vd_single': True} if keep and not info.get('formats') else {})}


def _vp9_first(main, vp9, codec):
    """同一个清晰度既有 MP4 能装的格式 main，又有 VP9（只能存成 WebM）时，按编码偏好 codec 该不该选 VP9。"""
    if codec == 'best':
        return bridge._core._fair_rate(vp9) > bridge._core._fair_rate(main) > 0
    if codec == 'quality':         # 体积优先：VP9 比 H.264 小，和 H.265 / AV1 差不多
        return bridge._core.codec_family(main.get('vcodec')) in ('h264', None)
    return codec == 'vp9'


def _phone_options(info, hdr=None, codec=None):
    """手机版的清晰度列表：VP9（WebM）的选项把音频换成 Opus，其余和电脑版一样配 AAC。hdr 列不列 HDR 的、codec 偏好哪种编码，不写照设置里的"""
    hdr, codec = bridge._show_hdr if hdr is None else hdr, codec or bridge._codec_pref
    core = bridge._core
    if core.is_novel(info):
        return info, core.build_options(info)
    info = _phone_formats(info)
    formats = info.get('formats') or []
    # 主列表：MP4 能装的编码（H.264 / H.265 / AV1）
    main = [f for f in formats if f.get(bridge._CONTAINER) != 'webm']
    # MP4 只能装 AAC：合并视频只用 AAC 音轨；没有 AAC 时不限制（如单文件视频的网站）
    aac_only = _is_aac if any(_is_aac(f) and f.get('vcodec') == 'none' for f in formats) else None
    options = core.build_options({**info, 'formats': main}, codec, merge_audio=aac_only, hdr=hdr)
    # VP9（WebM）另列：2K / 4K 和 AV1 并列给用户选（VP9 码率更高、文件更大）；
    # 1080p 及以下已有 H.264，只在这一档没有别的选择、或者编码偏好该选 VP9 时才列
    vp9_formats = _only_audio([f for f in formats if f.get(bridge._CONTAINER) == 'webm' or f.get('vcodec') == 'none'], _is_opus)
    vp9 = [o for o in core.build_options({**info, 'formats': vp9_formats}, codec, hdr=hdr)
           if o.kind == 'video' and not o.convert and len(o.streams) == 2]
    fmts = {f.get('format_id'): f for f in formats}
    for o in vp9:
        same = [i for i, x in enumerate(options) if x.kind == 'video' and x.tag == o.tag
                and (x.original, x.premium) == (o.original, o.premium)]
        if same:
            if _vp9_first(fmts.get(options[same[0]].streams[0][0]) or {}, fmts.get(o.streams[0][0]) or {}, codec):
                options.insert(same[0], o)
            elif o.res >= 1440:
                options.insert(same[-1] + 1, o)
        else:
            pos = next((i for i, x in enumerate(options) if x.kind != 'video' or x.video_order < o.video_order), len(options))
            options.insert(pos, o)
    opus = [f for f in info.get('formats') or [] if _is_opus(f) and f.get('vcodec') == 'none']
    # 和电脑版选音频的规则一致：原声音轨优先，不要动态范围压缩（drc）的，码率高的优先
    best_opus = max(opus, key=lambda f: ((f.get('language_preference') or 0) > -1,
                                         'drc' not in (f.get('format_id') or ''),
                                         f.get('abr') or f.get('tbr') or 0)) if opus else None
    for o in options:
        v = fmts.get(o.streams[0][0]) if o.streams else None
        if not v or v.get(bridge._CONTAINER) != 'webm' or len(o.streams) != 2 or not best_opus:
            continue
        a_size = core._size(best_opus, info.get('duration'))
        o.streams = [o.streams[0], (best_opus['format_id'], a_size)]
        o.format = f'{v["format_id"]}+{best_opus["format_id"]}'
        o.size = sum(s for _, s in o.streams)
        parts = o.label.split(' · ')
        rate = (v.get('tbr') or v.get('vbr') or 0) + (best_opus.get('abr') or best_opus.get('tbr') or 0)
        o.label = ' · '.join(parts[:2] + ([core.fmt_rate(rate)] if rate else [])
                             + [core.fmt_size(o.size) if o.size else '大小未知', 'WebM'])
    # 实况图：在每种图片质量的「图片 + 视频」后面增加同一质量的动态照片。
    imgs = info.get('vd_gallery') or []
    n = sum(1 for i in imgs if i.get('live'))
    if n:
        label = f'全部 {len(imgs)} 张图片 · 其中 {n} 张存成动态照片' if len(imgs) > 1 else '存成动态照片'
        for i in reversed(range(len(options))):
            o = options[i]
            if o.kind == 'gallery' and o.format in ('gallery+live', 'gallery+live+compressed'):
                size = '压缩图' if o.format.endswith('+compressed') else '原图'
                options.insert(i + 1, core.QualityOption(label=f'{label} · {size}', tag=o.tag,
                               format=o.format.replace('+live', '+motion'), kind='gallery', streams=[('gallery', 0)]))
    # 无损音轨：这里不转存 .flac，原样保存（MP4 容器里的 FLAC，存成 .m4a，播放器都能放）
    for o in options:
        if o.convert == 'mp3':
            source = fmts.get(o.streams[0][0]) or {}
            if core._is_video(source):
                size = core.fmt_size(o.size) if o.size else '大小未知'
                o.label += ' · 需下载视频 ' + size
        if o.convert == 'flac':
            o.convert = ''
            o.label = o.label.replace(' · FLAC · ', ' · M4A · ')
    return info, [o for o in options if _usable(info, o)]


# 图文的几种存法（选图片的页面上也能换）
_GALLERY_SAVE = {'gallery+live': '图片 + 视频', 'gallery+motion': '动态照片', 'gallery': '只要图片'}


def _option_rows(info, options):
    """卡片上列出来给人选的几项"""
    from app.core import direct_media
    from parse_results import _choice
    return [{'choice': _choice(o), 'label': o.label, 'tag': o.tag, 'kind': o.kind, 'size': o.size, 'res': o.res,
             'original': o.original, 'premium': o.premium, 'convertMp3': o.convert == 'mp3',
             'preview': o.preview, 'streams': len(o.streams), 'direct': direct_media.candidate(info, o),
             'compressed': o.kind == 'gallery' and o.format.endswith('+compressed'),
             'save': _GALLERY_SAVE.get(o.format.removesuffix('+compressed'), '') if o.kind == 'gallery' else ''}
            for o in options]


def _usable(info, opt):
    """手机端能处理的选项：允许本机提取声音、转 MP3 和生成 GIF，双流需要能合并。"""
    if opt.convert:
        return opt.convert in ('gif', 'm4a', 'mp3', 'photo_movie')
    if len(opt.streams) < 2:
        return bool(opt.streams)
    fmts = {f.get('format_id'): f for f in info.get('formats') or []}
    v = fmts.get(opt.streams[0][0]) or {}
    a = fmts.get(opt.streams[1][0]) or {}
    if bridge._core.codec_family(v.get('vcodec')) not in bridge._MUX_VIDEO:
        return False
    return _is_opus(a) if v.get(bridge._CONTAINER) == 'webm' else _is_aac(a)


def _merged_ext(info, opt):
    """两条流合并后的文件类型"""
    fmts = {f.get('format_id'): f for f in info.get('formats') or []}
    v = fmts.get(opt.streams[0][0]) or {}
    return 'webm' if v.get(bridge._CONTAINER) == 'webm' else 'mp4'


# 定义完成后再取共享入口，单独导入本模块也不会拿到一半的定义。
import android_bridge as bridge  # noqa: E402
