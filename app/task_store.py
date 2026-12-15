"""未完成任务的保存与恢复：排队 / 下载中 / 暂停的任务写进 tasks.json，下次启动恢复为「已暂停」。

文件里只留断点续传要用的内容：
- 不写登录 Cookie（yt-dlp 会把和视频地址同域名的 Cookie 放进每个格式的 cookies 字段和请求头里）。
  恢复后的下载从加密保存的登录信息里重新取 Cookie；网站临时发的 Cookie 丢了的话，下载报 403 时会自动重新解析一次。
- 只留选中的那几条流、会用到的自动字幕。YouTube 一个视频的完整信息有 1 MB 左右，任务多了每次状态变化都要写一遍。
写文件在后台线程里做，界面不等它。
"""
import json
import os
import threading
import time
from dataclasses import asdict

from . import core
from .config import DATA, SUB_LANG_MODES

PATH = os.path.join(DATA, 'tasks.json')
UNFINISHED = (core.QUEUED, core.RUNNING, core.MERGING, core.PAUSED)

# 续传要用的身份、命名、媒体格式、分片和附件。其他站点私有字段不落盘。
_MEDIA = set("""
    url url_candidates ext protocol manifest_url manifest_stream_number fragment_base_url fragments path duration
    fragment_count fragment_index filesize filesize_approx http_headers format format_id format_note
    language language_preference quality preference source_preference abr vbr tbr asr fps audio_channels
    width height resolution vcodec acodec dynamic_range aspect_ratio container has_drm is_from_start
    downloader_options hls_media_playlist_data extra_param_to_segment_url extra_param_to_key_url
    is_dash_periods needs_testing name data h264 alt_urls live vd_kind vd_source_id
""".split())
_INFO = _MEDIA | set(core._IDENTITY_KEYS) | set("""
    _type ie_key thumbnail thumbnails subtitles automatic_captions vd_gallery vd_gif vd_no_login
    is_live was_live live_status timestamp release_timestamp upload_date description tags
    channel_url uploader_url view_count like_count playlist playlist_id playlist_index playlist_title
    season_number episode_number track artist album chapter_number section_start section_end
""".split())
_HEADERS = {'user-agent', 'referer', 'origin', 'accept', 'accept-language', 'accept-encoding', 'range', 'connection'}


def _clean(value, allowed=_MEDIA):
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for key, item in value.items():
        if key not in allowed:
            continue
        if key == 'http_headers':
            if isinstance(item, dict):
                out[key] = {k: v for k, v in item.items() if k.lower() in _HEADERS and isinstance(v, str)}
        elif key in ('subtitles', 'automatic_captions'):
            out[key] = {lang: _clean(tracks) for lang, tracks in (item or {}).items() if isinstance(tracks, list)}
        elif key == 'downloader_options':
            out[key] = _clean(item, {'http_chunk_size', 'ffmpeg_args', 'hls_use_mpegts'})
        else:
            out[key] = _clean(item)
    return out


def slim_info(info, option):
    """这个任务续传需要的视频信息（不含 Cookie）。"""
    out = _clean({k: v for k, v in info.items() if k != 'automatic_captions'}, _INFO)
    ids = {fid for fid, _ in option.streams or []}
    formats = info.get('formats') or []
    keep = [f for f in formats if f.get('format_id') in ids] or formats
    if formats:
        out['formats'] = [_clean(f) for f in keep]
    auto = info.get('automatic_captions')
    if auto:
        want = set()
        for mode in SUB_LANG_MODES:
            want.update(core.pick_subtitles(info, mode)[1])
        out['automatic_captions'] = {k: _clean(v) for k, v in auto.items() if k in want}
    return out


def _snapshot(tasks):
    items = []
    for t in tasks:
        if t.status not in UNFINISHED or t.live:        # 直播不能接着录：录到的部分已经是能放的文件了
            continue
        v = t.video
        slim = getattr(t, '_slim_info', None)
        if slim is None or slim[0] is not v.info:       # 过期重新解析后 info 会换成新的
            slim = t._slim_info = (v.info, slim_info(v.info, t.option))
        if t.status in (core.RUNNING, core.MERGING):
            t.files.collect()  # 退出时后台下载可能还没停
        items.append({
            'video': {'url': v.url, 'info': slim[1], 'title': v.title, 'platform': v.platform,
                      'duration': v.duration, 'uploader': v.uploader, 'locked': v.locked},
            'option': asdict(t.option),
            'out_dir': t.out_dir, 'save_cover': t.save_cover, 'save_subs': t.save_subs,
            'save_danmaku': t.save_danmaku, 'overwrite': t.overwrite, 'section': t.section, 'precise': t.precise,
            'cloud': t.cloud, 'cloud_account': t.cloud_account if t.cloud else '',
            'expected_name': t._expected_name, 'files': t.files.dump(),
            'pick': list(t.pick) if t.pick else None,
            'progress': t.progress, 'downloaded': t.downloaded, 'total': t.total,
            'skipped': t._frag.dump(),              # 跳过了哪几片：下完以后要告诉用户缺了多少
        })
    return items


_file_lock = threading.Lock()
_latest = None              # 等着写的最新一份 (序号, 内容)；写的过程中又有新的，只写最后那份
_latest_lock = threading.Lock()
_writer = None
_seq = 0                    # 每份快照的序号（越新越大）
_written = 0                # 已经写进文件的那份的序号：更旧的快照不能再覆盖它


def _next_seq():
    global _seq
    with _latest_lock:
        _seq += 1
        return _seq


def _write(items, seq):
    global _written
    tmp = PATH + '.tmp'
    with _file_lock:
        if seq <= _written:     # 后台线程拿着旧快照等锁时，退出保存已经写了新的：旧的作废
            return
        _written = seq
        if not items:
            for p in (PATH, tmp):
                try:
                    os.remove(p)
                except OSError:
                    pass
            return
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(items, f, ensure_ascii=False, default=str)
        os.replace(tmp, PATH)


def _drain():
    global _latest, _writer
    while True:
        with _latest_lock:
            job, _latest = _latest, None
            if job is None:
                _writer = None
                return
        try:
            _write(job[1], job[0])
        except (OSError, TypeError, ValueError):
            pass


def save(tasks):
    """立即保存（退出软件时用）。返回保存了几个任务。"""
    global _latest
    # 退出刚发出暂停时，分段下载还会换一次进度文件。等它交回最终清单，所有任务共用一个时限。
    deadline = time.monotonic() + 1
    for t in tasks:
        if t._stop == 'pause':
            t._settled.wait(max(0, deadline - time.monotonic()))
    items = _snapshot(tasks)
    seq = _next_seq()
    with _latest_lock:
        _latest = None          # 后台还没写的旧内容作废
    _write(items, seq)
    return len(items)


def save_async(tasks):
    """在后台线程里保存（任务状态变化时用），界面线程只负责收集要写的内容。"""
    global _latest, _writer
    items = _snapshot(tasks)
    seq = _next_seq()
    with _latest_lock:
        if _latest is None or _latest[0] < seq:
            _latest = (seq, items)
        if _writer is None:
            _writer = threading.Thread(target=_drain, daemon=True, name='tasks-save')
            _writer.start()


def load():
    try:
        with open(PATH, encoding='utf-8') as f:
            items = json.load(f)
    except (OSError, ValueError):
        return []
    tasks = []
    for it in items:
        try:
            v = it['video']
            video = core.ParsedVideo(url=v['url'], info=v['info'], title=v['title'], platform=v['platform'],
                                     duration=v['duration'], uploader=v['uploader'], options=[],
                                     locked=v.get('locked', ''))
            opt = it['option']
            opt['streams'] = [tuple(s) for s in opt.get('streams') or []]
            option = core.QualityOption(**opt)
            video.options = [option]
            t = core.DownloadTask(video, option, it['out_dir'], save_cover=it.get('save_cover', False))
            t.save_subs = it.get('save_subs', True)
            t.save_danmaku = it.get('save_danmaku', True)
            t.overwrite = it.get('overwrite', False)
            t.section = tuple(it['section']) if it.get('section') else None
            t.precise = it.get('precise', False)
            t.pick = tuple(it['pick']) if it.get('pick') else None
            t.cloud = it.get('cloud') is True
            t.cloud_account = it.get('cloud_account') or ''
            t._expected_name = it.get('expected_name') or ''
            t.files.restore(it.get('files'))
            t.progress = it.get('progress', 0.0)
            t.downloaded = it.get('downloaded', 0)
            t.total = it.get('total', 0)
            t._frag.load(it.get('skipped'))
            t.status = core.PAUSED
            tasks.append(t)
        except (KeyError, TypeError, ValueError):
            continue
    return tasks
