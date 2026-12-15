"""封面、弹幕与字幕。"""
import glob
import json
import os
import parse_results as results


# ---------------------------------------------------------------- 封面

def cover(key, out_dir):
    """下载封面原图到 out_dir。返回 {path, ext} 或 {error}（格式转换交给安卓端）。"""
    info, _ = results.video(key)
    if not info:
        return json.dumps({'error': '请重新解析这个视频'}, ensure_ascii=False)
    url = bridge._cover_url(info)
    if not url:
        return json.dumps({'error': '这个视频没有封面'}, ensure_ascii=False)
    core = bridge._core
    from yt_dlp.networking import Request
    try:
        with core.new_ydl(core.base_options(bridge._settings(), core._Logger())) as ydl:
            resp = ydl.urlopen(Request(url, headers=bridge._headers(info)))
            data = resp.read()
            ctype = (resp.headers.get('Content-Type') or '').lower()
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': f'下载封面失败：{core.friendly_error(e)[0]}'}, ensure_ascii=False)
    ext = 'webp' if 'webp' in ctype else 'png' if 'png' in ctype else 'jpg'
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f'cover.{ext}')
    with open(path, 'wb') as fp:
        fp.write(data)
    return json.dumps({'path': path, 'ext': ext}, ensure_ascii=False)


# ---------------------------------------------------------------- 弹幕版

def danmaku_prepare(key, index, out_dir, start=0.0, end=0.0, area=75):
    """下载 B站 弹幕并排好位置，供安卓端烧录进视频。
    start、end：只下载了其中一段时，只留这段时间里的弹幕，时间改成从 0 开始。area：弹幕显示范围（画面高度的百分之几）。

    返回 {xml, layout, count}：xml 原始弹幕文件（存档用），layout 排好位置的 JSON 文件；或 {error}
    """
    info, options, index = results.selection(key, index)
    if not info:
        return json.dumps({'error': '请重新解析这个视频'}, ensure_ascii=False)
    if not bridge._core.has_danmaku(info):
        return json.dumps({'error': '这个视频没有弹幕'}, ensure_ascii=False)
    core = bridge._core
    from app import danmaku
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, 'dm')
    o = core.base_options(bridge._settings(), core._Logger())
    o.update({'skip_download': True, 'writesubtitles': True, 'subtitleslangs': ['danmaku'],
              'outtmpl': {'default': base + '.%(ext)s'}})
    try:
        with core.new_ydl(o) as ydl:
            ydl.process_ie_result(dict(info), download=True)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': f'获取弹幕失败：{core.friendly_error(e)[0]}'}, ensure_ascii=False)
    xml = next(iter(glob.glob(glob.escape(base) + '.danmaku.*')), None)
    if not xml:
        return json.dumps({'error': '获取弹幕失败'}, ensure_ascii=False)
    if end > start:
        part = base + '.part.xml'
        danmaku.write_xml_section(xml, part, (float(start), float(end)))
        xml = part
    fmts = {f.get('format_id'): f for f in info.get('formats') or []}
    v = fmts.get(options[index].streams[0][0]) or {}
    with open(xml, 'rb') as fp:
        lay = danmaku.layout(fp.read(), v.get('width') or 1920, v.get('height') or 1080, int(area))
    path = os.path.join(out_dir, 'danmaku_layout.json')
    with open(path, 'w', encoding='utf-8') as fp:
        json.dump(lay, fp, ensure_ascii=False)
    return json.dumps({'xml': xml, 'layout': path, 'count': len(lay['items'])}, ensure_ascii=False)


def _download_subs(info, opt, out_dir, callback, size=0):
    """字幕单独下载（SRT）：失败不影响视频。返回 [{path, lang, name}]"""
    core = bridge._core
    human, autos = core.pick_subtitles(info, 'zh_orig')
    if not (human or autos):
        return []
    callback.on_progress(size, size, 0, '下载字幕')
    base = os.path.join(out_dir, 'subs')
    o = core.base_options(bridge._settings(), core._Logger())
    o.update({'skip_download': True, 'writesubtitles': True, 'writeautomaticsub': bool(autos),
              'subtitleslangs': human + autos, 'subtitlesformat': 'srt/best', 'ignoreerrors': True,
              'outtmpl': {'default': base + '.%(ext)s'}})
    try:
        with core.new_ydl(o) as ydl:
            ydl.process_ie_result(dict(core.fix_hls_subs(ydl, info, human, opt)), download=True)
    except Exception:  # noqa: BLE001
        pass
    out = []
    for lang in human + autos:
        for p in glob.glob(glob.escape(f'{base}.{lang}.') + '*'):
            out.append({'path': p, 'lang': lang, 'name': core.sub_name(lang, lang in autos),
                        'ext': os.path.splitext(p)[1].lstrip('.')})
    return out


# 定义完成后再取共享入口，单独导入本模块也不会拿到一半的定义。
import android_bridge as bridge  # noqa: E402
