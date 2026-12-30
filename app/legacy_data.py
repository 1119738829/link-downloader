"""桌面主实例在打开历史库之前导入旧版数据。"""
import json
import shutil
import sqlite3
import stat
import sys
import tempfile
from contextlib import closing, suppress
from pathlib import Path

from . import config

_ITEMS = ('config.json', 'history.db', 'tasks.json', 'cookies', 'avatar')
_JOURNALS = ('history.db-wal', 'history.db-shm', 'history.db-journal')


def has_legacy_data(folder):
    return any((Path(folder) / name).is_file() for name in ('config.json', 'history.db'))


def _check_entries(folder, names):
    for name in names:
        item = Path(folder) / name
        if item.is_symlink() or item.is_junction():
            raise OSError('旧版数据中有链接，请选择原文件所在的文件夹。')
    return ()


def _copy_file(src, dest):
    # 备份介质可能是只读的。保留修改时间（用于判断登录信息的新旧），让工作副本可写。
    path = Path(shutil.copy2(src, dest))
    mode = path.stat().st_mode
    if not mode & stat.S_IWUSR:
        path.chmod(mode | stat.S_IWUSR)
    return str(path)


def _validate_json(path):
    try:
        body = json.loads(path.read_text(encoding='utf-8'))
        if path.name == 'config.json':
            if isinstance(body, dict):
                return
        elif isinstance(body, list) and all(
                isinstance(item, dict) and isinstance(item.get('video'), dict)
                and isinstance(item.get('option'), dict) for item in body):
            return
    except (ValueError, RecursionError):
        pass
    raise OSError(f'旧版数据里的 {path.name} 已损坏。')


def _copy(src, dest, *, first_run=False, merge=None):
    _check_entries(src, _ITEMS + _JOURNALS)
    copied = []
    for name in _ITEMS:
        item = src / name
        if not item.exists() or first_run and (Path(config.DATA) / name).exists():
            continue
        folder = name in ('avatar', 'cookies')
        if item.is_dir() != folder or (merge and (merge / name).exists() and (merge / name).is_dir() != folder):
            raise OSError(f'{name} 的类型不正确，请检查旧版和当前的数据目录。')
        if folder:
            if merge and (merge / name).is_dir():
                shutil.copytree(merge / name, dest / name, ignore=_check_entries)
            shutil.copytree(item, dest / name, dirs_exist_ok=True, ignore=_check_entries, copy_function=_copy_file)
        else:
            _copy_file(item, dest / name)
        copied.append(name)
    if not has_legacy_data(dest):
        raise OSError('没有找到旧版的设置或历史记录。')
    for name in ('config.json', 'tasks.json'):
        if name in copied:
            _validate_json(dest / name)
    if 'history.db' in copied:
        # 在副本上读取未合入主库的记录，不能让 SQLite 写回旧版目录。共享内存由它自行重建。
        for name in ('history.db-wal', 'history.db-journal'):
            if (src / name).is_file():
                _copy_file(src / name, dest / name)
        try:
            with closing(sqlite3.connect(dest / 'history.db')) as db:
                # 零字节文件和别的程序的库也能通过 quick_check。先核对初版就有的列。
                db.execute('SELECT id, vkey, title, platform, uploader, url, quality, filepath, size, ts FROM downloads LIMIT 0')
                if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
                    raise sqlite3.DatabaseError
        except sqlite3.Error as exc:
            raise OSError('无法读取旧版的历史记录，请先退出旧版软件。') from exc
    return copied


def stage_import(folder, *, first_run=False):
    """重新选择时只保留这一次选中的内容，复制失败则上一份仍然有效。"""
    data, pending = Path(config.DATA), Path(config.PENDING)
    data.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data, ignore_cleanup_errors=True) as tmp:
        incoming = Path(tmp) / 'incoming'
        incoming.mkdir()
        copied = _copy(Path(folder), incoming, first_run=first_run)
        previous = data / 'import_pending.previous'
        replacing = pending.is_dir()
        if replacing:
            if previous.exists():
                raise OSError('上一份待导入的数据还在，请先检查数据目录。')
            pending.rename(previous)
        try:
            incoming.rename(pending)
        except OSError:
            if replacing:
                previous.rename(pending)
            raise
        if replacing:
            # 新快照已经就位，旧快照被占用时留到主实例启动再清理。
            with suppress(OSError):
                previous.rename(Path(tmp) / 'retired')
    return copied


def _restore(data, switch):
    """中途断电也能按已发生的移动倒回去。回滚本身被打断，下次仍能继续。"""
    for name in _ITEMS + _JOURNALS:
        old, new = switch / 'old' / name, switch / 'new' / name
        current = data / name
        if (old.exists() or (switch / (name + '.added')).exists()) and current.exists() and not new.exists():
            current.rename(new)
        if old.exists():
            old.rename(current)
    shutil.rmtree(switch)


def _apply(data, pending):
    _check_entries(data, _ITEMS + _JOURNALS)
    switch = pending / '.switch'
    with tempfile.TemporaryDirectory(dir=data, ignore_cleanup_errors=True) as tmp:
        # 上次更换待导入目录时若在最后一步中断，旧快照仍在。必须先撤下它，避免下次启动重新导入。
        previous = data / 'import_pending.previous'
        if previous.is_dir():
            previous.rename(Path(tmp) / 'retired')
        ready = Path(tmp) / 'ready'
        (ready / 'old').mkdir(parents=True)
        (ready / 'new').mkdir()
        names = _copy(pending, ready / 'new', merge=data)
        if 'history.db' in names:
            names.extend(_JOURNALS)
        ready.rename(switch)
        for name in names:
            current, new = data / name, switch / 'new' / name
            if current.exists():
                current.rename(switch / 'old' / name)
            elif new.exists():
                (switch / (name + '.added')).touch()
            if new.exists():
                new.rename(current)
        # 只有整批成功才撤下待导入目录。清理临时文件失败也不会在下次启动时重复导入。
        pending.rename(Path(tmp) / 'done')


def _previous_install():
    root = Path(config.ROOT)
    folders = [root]
    if not getattr(sys, 'frozen', False):
        folders += [root / 'dist' / name for name in ('链接解析下载器', '视频解析下载器')]

    def mtime(folder):
        return max((folder / n).stat().st_mtime for n in ('history.db', 'config.json') if (folder / n).is_file())
    return max(filter(has_legacy_data, folders), key=mtime, default=None)


def prepare_data():
    data, pending = Path(config.DATA), Path(config.PENDING)
    data.mkdir(parents=True, exist_ok=True)
    previous = data / 'import_pending.previous'
    _check_entries(data, (pending.name, previous.name))
    if previous.is_dir() and not pending.exists() and has_legacy_data(previous):
        previous.rename(pending)
    switch = pending / '.switch'
    if switch.is_dir():
        _restore(data, switch)
    source = None
    try:
        if not pending.is_dir():
            if has_legacy_data(data) or not (source := _previous_install()):
                return
            stage_import(source, first_run=True)
        _apply(data, pending)
    except OSError:
        if switch.is_dir():
            _restore(data, switch)
        return '旧版数据没有导入，当前数据已保留。请退出旧版软件，检查文件后再试。'
    if source:
        try:
            (data / 'migrated_from.txt').write_text(str(source), encoding='utf-8')
        except OSError:
            pass
