"""安装版更新只认正在运行的程序和同目录的 Inno 卸载记录。"""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from . import fsutil, proc_job

APP_ID = '{6F1E3C5A-8B2D-4C7E-9A41-2D5B7E0C9F13}'
_HEADER = b'Inno Setup Uninstall Log (b) 64-bit'


def _link(path):
    return path.is_symlink() or getattr(path, 'is_junction', lambda: False)()


def directory():
    """只接受与安装器同 AppId 的卸载记录。不能依赖注册表，也不能把别的软件的卸载程序当成自己的。"""
    if not getattr(sys, 'frozen', False):
        return None
    exe = Path(sys.executable)
    root = exe.parent
    try:
        if not exe.is_absolute() or exe.name.lower() != 'linkdownloader.exe' or not exe.is_file() or _link(exe):
            return None
        # 给 C 盘腾地方的工具会把文件夹搬走、原处留个链接。还是同一份，只是安装程序不能顺着链接写，要给它真正的位置
        if any(map(_link, (root, *root.parents))):
            root = root.resolve(strict=True)
        for log in root.glob('unins[0-9][0-9][0-9].dat'):
            uninstaller = log.with_suffix('.exe')
            if _link(log) or _link(uninstaller) or not uninstaller.is_file():
                continue
            with log.open('rb') as stream:
                head = stream.read(104)
            if head.startswith(_HEADER) and head[64:103].upper() == APP_ID.encode('ascii') + b'\0':
                return root
    except (OSError, RuntimeError):
        pass
    return None


def launch(path, digest):
    root = directory()
    if root is None:
        raise RuntimeError('无法确认当前安装位置。请在原安装目录修复安装后再更新。')
    try:
        with tempfile.TemporaryFile(dir=root):
            pass
    except OSError as exc:
        raise RuntimeError(f'无法写入当前安装目录 {root}。请让管理员授予这个目录的写入权限后重试。') from exc
    path = Path(path)
    if (not path.is_absolute() or not re.fullmatch(r'LinkDownloader-[\d.]+-windows-setup\.exe', path.name)
            or _link(path) or not digest or fsutil.sha256(path) != digest):
        raise RuntimeError('安装包校验失败，请重新下载。')
    cmd = [str(path), '/SILENT', '/NORESTART', f'/DIR={root}', f'/LDUPDATE={root}', f'/WAITPID={os.getpid()}',
           f'/LDEXE={fsutil.sha256(sys.executable)}']
    with proc_job.detached():
        subprocess.Popen(cmd, close_fds=True, creationflags=getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0))
