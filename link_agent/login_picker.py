"""仅供专用导入入口的双击操作，不依赖桌面版或 Qt。"""
import ctypes
from ctypes import wintypes as win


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


def choose():
    selected = ctypes.create_unicode_buffer(32768)
    # DONTADDTORECENT | EXPLORER | FILEMUSTEXIST | PATHMUSTEXIST | NOCHANGEDIR | HIDEREADONLY
    spec = OpenFile(size=ctypes.sizeof(OpenFile), filter='单站点登录文件 (*.txt)\0*.txt\0\0',
                    file=ctypes.cast(selected, win.LPWSTR), max_file=len(selected),
                    title='选择单站点 cookies.txt，结果见程序目录的登录状态.txt',
                    flags=0x02000000 | 0x80000 | 0x1000 | 0x800 | 8 | 4)
    if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(spec)):
        return selected.value
    return ''
