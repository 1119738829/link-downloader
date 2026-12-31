"""快手公开选集清单。只保存用户导入的作品编号和目录，不保存分享参数、媒体直链或登录。"""
import re
from itertools import islice
from pathlib import Path

from . import config, fsutil

HEADER = '快手选集清单 v1'
WORK = 'https://www.kuaishou.com/short-video/'
NOTE = '来自本机选集清单，作品能否访问以快手实际返回为准'
MAX_BYTES = 192 * 1024
_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
_ROW = re.compile(r'第([1-9][0-9]{0,3})集\t' + re.escape(WORK) + r'([A-Za-z0-9_-]{1,64})')


def dumps(info, ids):
    header = f"{info['uid']}\t{info['id']}\t{info['total']}\t{info['title']}"
    return '\n'.join([HEADER, header, *(f'第{i}集\t{WORK}{aid}' for i, aid in enumerate(ids, 1)), ''])


def parse(text):
    if not isinstance(text, str) or len(text) > MAX_BYTES:
        raise ValueError('请选择 192 KiB 以内的快手选集清单')
    lines = text.lstrip('\ufeff').splitlines()
    if len(lines) < 3 or lines[0] != HEADER:
        raise ValueError('请选择快手选集清单文本文件')
    parts = lines[1].split('\t')
    if len(parts) != 4 or not _ID.fullmatch(parts[0]) or not _ID.fullmatch(parts[1]):
        raise ValueError('选集清单缺少作者或剧号')
    uid, sid, total, title = parts
    if not title.strip() or len(title) > 160 or not title.isprintable() or '://' in title or '\ufffd' in title:
        raise ValueError('选集清单的剧名无效')
    if total != str(len(lines) - 2) or len(lines) > 1002:
        raise ValueError('选集清单的集数与内容不一致')
    ids = []
    for no, line in enumerate(lines[2:], 1):
        found = _ROW.fullmatch(line)
        if not found or int(found[1]) != no:
            raise ValueError(f'第{no}集的集号或作品地址不正确')
        ids.append(found[2])
    if len(set(ids)) != len(ids):
        raise ValueError('清单中有重复作品，未导入')
    return dict(uid=uid, id=sid, title=title.strip(), total=len(ids), ids=ids)


def _folder(uid):
    if not isinstance(uid, str) or not _ID.fullmatch(uid):
        raise ValueError('作者编号无效')
    root = Path(config.data_root()) / 'kuaishou-series'
    folder = root / ('author-' + uid)
    if any(p.is_symlink() or getattr(p, 'is_junction', lambda: False)() for p in (root, folder)):
        raise ValueError('选集文件夹不可用')
    return folder


def _read(path, uid):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        return None
    data = parse(path.read_text(encoding='utf-8'))
    if data['uid'] == uid and path.name == 'series-' + data['id'] + '.txt':
        return data


def install(text):
    info = parse(text)
    folder = _folder(info['uid'])
    folder.mkdir(parents=True, exist_ok=True)
    with fsutil.atomic_writer(folder / ('series-' + info['id'] + '.txt'), unique=True) as f:
        f.write(dumps(info, info['ids']))
    return sheet(info)


def find(series, video_id):
    """新解析的单集须与清单的作者、剧号、总数及当前作品同时吻合。"""
    uid, sid = series.get('uid'), series.get('id')
    if series.get('paid') or not isinstance(sid, str) or not _ID.fullmatch(sid):
        return None
    try:
        data = _read(_folder(uid) / ('series-' + sid + '.txt'), uid)
    except (OSError, ValueError):
        return None
    if not data or data['total'] != series.get('total') or video_id not in data['ids']:
        return None
    if series.get('episode') and data['ids'].index(video_id) + 1 != series['episode']:
        return None
    return data


def for_author(uid):
    items = []
    try:
        for path in islice(_folder(uid).glob('series-*.txt'), 128):
            try:
                if info := _read(path, uid):
                    items.append(info)
            except (OSError, ValueError):
                continue
    except (OSError, ValueError):
        return []
    return sorted(items, key=lambda item: item['title'])


def sheet(info, current=''):
    from . import collection
    rows = [dict(id=aid, url=WORK + aid, title=info['title'], no=no) for no, aid in enumerate(info['ids'], 1)]
    collection.number_entries(rows, '短剧', info['total'])
    index = info['ids'].index(current) if current else -1
    return dict(platform='快手', kind='短剧', title=info['title'], current=index, entries=rows,
                episodes=len(rows), no=index + 1 or None, note=NOTE, local_catalog=True, posts=None)
