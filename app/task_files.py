"""电脑版任务的临时文件清单。只有写入时登记的文件才允许取消清理。"""
import contextlib
import os
import re
import stat
import threading
import uuid


from .config import FILENAME_TEMPLATES


def output_template(task, s, now_name):
    """输出文件名模板（完整路径，yt-dlp 格式）：下载目录 [/平台[/作者]]/文件名模板"""
    tmpl = FILENAME_TEMPLATES[s.filename_template][1].replace('{quality}', task.tag.replace('%', '%%'))
    if task.live:
        # yt-dlp 会在标题后面加上现在的时间，但是只到分钟，标题太长时还会被截掉，再录一次就和上次的重名：自己加
        tmpl = re.sub(r'%\(title\)(\.\d+s)', lambda m: f'%(vd_title){m.group(1)} {task.began or now_name()}', tmpl)
    # 自动分文件夹：平台名是我们自己的中文名，作者交给 yt-dlp 模板（会自动去掉非法字符）
    platform_dir = re.sub(r'[\\/:*?"<>|]+', ' ', task.video.platform or '其它').strip().replace('%', '%%')
    if s.subfolder == 'platform':
        tmpl = os.path.join(platform_dir, tmpl)
    elif s.subfolder == 'platform_uploader':
        tmpl = os.path.join(platform_dir, '%(uploader,channel,creator|未知作者).40s', tmpl)
    return os.path.join(task.out_dir, tmpl)


def signature(path, directory=False):
    try:
        s = os.lstat(path)
        if not (stat.S_ISDIR if directory else stat.S_ISREG)(s.st_mode) or not s.st_ino:
            return None
        return [s.st_dev, s.st_ino] + ([] if directory else [s.st_size, s.st_mtime_ns])
    except (OSError, ValueError):
        return None


def output_paths(outputs, fallback):
    """旧记录只认明确的单文件，新记录按清单核对。目录不能当成文件清单。"""
    if outputs is None:
        stamp = signature(fallback) if fallback else None
        return [(fallback, stamp)] if stamp else []
    return [(f['path'], f['stamp']) for f in outputs if isinstance(f, dict) and f.get('stamp')
            and isinstance(f.get('path'), str) and signature(f['path']) == f['stamp']]


def batch_paths(tasks):
    """引擎只交回选中的成品，文件编号同 queue.OutputFile。"""
    for task in tasks:
        base = task.get('filePath')
        if task.get('status') != 'completed' or not base:
            continue
        if 'outputs' not in task:
            yield from output_paths(None, base)
            continue
        for f in task.get('outputs') or []:
            rel = f.get('relative', '')
            path = os.path.join(base, rel) if rel else base
            if rel and (os.path.splitdrive(rel)[0] or os.path.isabs(rel) or '..' in rel.replace('\\', '/').split('/')
                        or os.path.realpath(path) != os.path.join(os.path.realpath(base), rel)):
                continue
            stamp = signature(path)
            if not stamp:
                continue
            # GetFileInformationByHandle 返回 32 位卷序列号，Python 的 st_dev 可能是 64 位。
            volume = stamp[0] & 0xffffffff if os.name == 'nt' else stamp[0]
            if f.get('id') == f'{volume:x}:{stamp[1]:x}' and stamp[2:] == [f.get('size'), f.get('modified')]:
                yield path, stamp


class TaskFiles:
    def __init__(self, root):
        self.root = os.path.realpath(root)
        self._lock = threading.RLock()
        self._dirs = {}
        self._files = {}
        self._streams = set()
        self._live = set()
        self._active = set()

    def _inside(self, path):
        try:
            return os.path.commonpath([self.root, os.path.realpath(path)]) == self.root
        except (ValueError, OSError):
            return False

    def output(self, path, kind, index=0, existing=False):
        stamp = signature(path) if path and self._inside(path) else None
        if stamp and (not existing or self._files.get(path) == stamp):
            return dict(path=path, kind=kind, index=index, ext=os.path.splitext(path)[1][1:].lower(), stamp=stamp)

    def temp(self, target):
        """yt-dlp 的 temp 和最终输出分开。同名的另一个任务不会复用这些分片。"""
        parent, name = os.path.split(os.path.abspath(target))
        with self._lock:
            for folder, (original, identity) in self._dirs.items():
                if not identity or original != target or signature(folder, True) != identity:
                    continue
                # 暂停期间被换过文件、有人放进同名文件，整组都不接管。
                if folder in self._active or all(
                        self._files.get(p) and self._files[p] == signature(p)
                        for p in (os.path.join(folder, x) for x in os.listdir(folder))
                        if not re.search(r'\.old-[0-9a-f]{32}$', p)):  # 留存的旧资源，既不复用也不删
                    self._active.add(folder)
                    self.stream(os.path.join(folder, name))
                    return os.path.join(folder, name)
            folder = os.path.join(parent, '.vd-' + uuid.uuid4().hex[:16])
            os.makedirs(folder)
            self._active.add(folder)
            self._dirs[folder] = [target, signature(folder, True)]
            path = os.path.join(folder, name)
            self.stream(path)
            return path

    def stream(self, path):
        with self._lock:
            self._streams.add(os.path.abspath(path))

    def watch(self, ydl, task, *, temp_source=False):
        self._active.clear()
        if task.live:
            name = task._expected_name
            if name:
                self._live = {p for p in (name, os.path.splitext(name)[0] + '.ts') if not os.path.lexists(p)}
            return
        if not hasattr(ydl, 'get_output_path'):
            return
        output, download = ydl.get_output_path, ydl.dl

        def path(dir_type='', filename=None):
            dest = output(dir_type, filename)
            # 从视频提取音轨时，yt-dlp 交还的整段视频也属于临时文件。不能读取或替换用户的同名视频。
            video_source = temp_source and dir_type in ('', 'default')
            return self.temp(dest) if filename and (dir_type == 'temp' or video_source) else dest

        def dl(name, *args, **kwargs):
            self.stream(name)
            part = os.path.abspath(name) + '.part'
            state = part + '.vdstate'
            if os.path.lexists(state) or os.path.lexists(state + '.tmp'):
                from . import fastdl, fastfd
                info = args[0] if args else kwargs.get('info')
                # 多连接预分配的文件中间还有空洞。只保留本任务的旧进度，普通下载器从头开始。
                with self._lock:
                    for p in (part, state, state + '.tmp'):
                        if os.path.lexists(p) and (p not in self._files or self._files[p] != signature(p)):
                            raise fastdl.DownloadFailed('临时文件已变动，请检查保存目录')
                    if not fastfd.can_resume(info, ydl.params):
                        fastdl.park_partial(part, state)
            return download(name, *args, **kwargs)

        ydl.get_output_path, ydl.dl = path, dl

    def remember(self, path):
        with self._lock:
            stamp = signature(path)
            if stamp and self._inside(path):
                self._files[path] = stamp

    def collect(self):
        """只在下载器交还文件时调用。取消、重开软件都不能重新认领。"""
        with self._lock:
            for path in self._live:
                self.remember(path)
            for folder, (original, identity) in self._dirs.items():
                if folder not in self._active or not identity or signature(folder, True) != identity:
                    continue
                base, ext = os.path.splitext(os.path.basename(original))
                exact = {base + '.temp' + ext}
                for path in self._streams:
                    if os.path.dirname(path) == folder:
                        name = os.path.basename(path)
                        exact.update(name + x for x in ('', '.part', '.part.vdstate', '.part.vdstate.tmp', '.ytdl', '.ytdl.tmp'))
                with contextlib.suppress(OSError):
                    for name in os.listdir(folder):
                        if name in exact or re.sub(r'-Frag\d+(?:\.part)?$', '', name) in exact:
                            self.remember(os.path.join(folder, name))

    def cleanup(self, old=None):
        with self._lock:
            removed = 0
            for path, stamp in list(self._files.items()):
                folder = os.path.dirname(path)
                if old and self._dirs.get(folder, [None])[0] != old:
                    continue
                if not stamp or not self._inside(path) or signature(path) != stamp:
                    continue
                try:
                    os.remove(path)
                except OSError:
                    continue
                del self._files[path]
                removed += 1
            for folder, (original, identity) in list(self._dirs.items()):
                if identity and (not old or old == original) and self._inside(folder) and signature(folder, True) == identity:
                    with contextlib.suppress(OSError):
                        os.rmdir(folder)
                        del self._dirs[folder]
            return removed

    def dump(self):
        with self._lock:
            return {'dirs': self._dirs.copy(), 'files': self._files.copy()}

    def restore(self, data):
        if not isinstance(data, dict):
            return
        for key in ('dirs', 'files'):
            entries = data.get(key)
            if not isinstance(entries, dict):
                continue
            for path, value in entries.items():
                if not isinstance(path, str) or not isinstance(value, list) or not self._inside(path):
                    continue
                if key == 'dirs':
                    if (len(value) == 2 and isinstance(value[0], str) and value[1]
                            and re.fullmatch(r'\.vd-[a-f0-9]{16}', os.path.basename(path))
                            and signature(path, True) == value[1]):
                        self._dirs[path] = value
                elif len(value) == 4 and signature(path) == value:
                    self._files[path] = value
