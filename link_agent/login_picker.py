"""仅供专用导入入口的双击操作，不依赖桌面版或 Qt。"""
import ctypes
from ctypes import wintypes as win
from pathlib import Path


class OpenFile(ctypes.Structure):
    _fields_ = [
        ('size', win.DWORD), ('owner', win.HWND), ('instance', win.HINSTANCE),
        ('filter', win.LPCWSTR), ('custom', win.LPWSTR), ('max_custom', win.DWORD),
        ('index', win.DWORD), ('file', win.LPWSTR), ('max_file', win.DWORD),
        ('title_file', win.LPWSTR), ('max_title', win.DWORD), ('directory', win.LPCWSTR),
        ('title', win.LPCWSTR), ('flags', win.DWORD), ('offset', win.WORD),
        ('extension', win.WORD), ('default', win.LPCWSTR), ('data', win.LPARAM),
        ('hook', win.LPVOID), ('template', win.LPCWSTR), ('reserved', win.LPVOID),
        ('reserved_num', win.DWORD), ('extended', win.DWORD),
    ]


def files(buffer):
    """资源管理器多选返回目录和若干文件名，单选返回一个完整路径。"""
    fields = buffer.partition('\0\0')[0].split('\0')
    if len(fields) == 1:
        return fields if fields[0] else []
    folder, *names = fields
    if not all(name and Path(name).name == name for name in names):
        return []
    return [str(Path(folder) / name) for name in names]


def choose():
    selected = ctypes.create_unicode_buffer(65536)
    # DONTADDTORECENT | EXPLORER | FILEMUSTEXIST | PATHMUSTEXIST | ALLOWMULTISELECT | NOCHANGEDIR | HIDEREADONLY
    spec = OpenFile(size=ctypes.sizeof(OpenFile), filter='单站点登录文件 (*.txt)\0*.txt\0\0',
                    file=ctypes.cast(selected, win.LPWSTR), max_file=len(selected),
                    title='每个网站选一份 cookies.txt，可多选。结果见登录状态.txt',
                    flags=0x02000000 | 0x80000 | 0x1000 | 0x800 | 0x200 | 8 | 4)
    if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(spec)):
        return files(selected[:])
    return []
