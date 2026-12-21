"""程序位置、私有目录及进程边界。路径只能由本机入口指定。"""
import ctypes
import hashlib
import json
import os
import stat
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = getattr(sys, 'frozen', False)
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
# 早期仅访客的本地测试包可能仍在运行。避免它的旧执行器接走带新媒体策略的任务。
STATE_DIR = Path('LinkDownloaderAgent') / 'sessions'


class Problem(Exception):
    """只传固定的用户提示，禁止拼接原始错误和 URL。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    def result(self):
        return {'status': 'error', 'code': self.code, 'message': str(self)}


def check_member(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1)):
        raise Problem('unsafe_path', '目录或文件包含链接或重解析点，请使用普通本地目录。')


def check_local(path):
    if not path.is_absolute() or '..' in path.parts or str(path).startswith('\\\\'):
        raise Problem('unsafe_path', '需要本机的绝对目录。')
    if os.name == 'nt' and ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) != 3:
        raise Problem('unsafe_path', '请使用本机固定磁盘。')
    for item in (*reversed(path.parents), path):
        check_member(item)
    return path


@lru_cache(maxsize=32)
def media_digest(path, identity):
    # 每个进程中只对同一个文件版本计算一次；重命名替换或改写后重新核对。
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_media(root=ROOT):
    """在调用之前核验整套 FFmpeg，避免丢 DLL 时进入 Windows 的加载错误窗口。"""
    manifest = root / ('manifest' if FROZEN else 'tools') / 'ffmpeg.json'
    try:
        expected = json.loads(check_local(manifest).read_bytes())['sha256']
        if not isinstance(expected, dict) or not {'ffmpeg.exe', 'ffprobe.exe'} <= expected.keys():
            raise ValueError()
        for name, digest in expected.items():
            if Path(name).name != name or not name or name in ('.', '..'):
                raise ValueError()
            path = check_local(root / 'ffmpeg' / name)
            info = path.stat()
            identity = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
            if not stat.S_ISREG(info.st_mode) or media_digest(path, identity) != digest:
                raise ValueError()
    except (OSError, ValueError, TypeError, KeyError):
        raise Problem('media_tools', '媒体组件缺失或损坏。请恢复整套程序文件，包含 FFmpeg 及其动态库。') from None


@dataclass(frozen=True)
class Runtime:
    home: Path
    output: Path
    command: tuple[str, ...]
    sample_origin: str = ''  # 仅由未打包的自制素材测试入口注入，没有对应的工具参数或环境变量。

    def prepare(self):
        check_local(self.home).mkdir(parents=True, exist_ok=True)
        # 成品目录可能已被移走。仍允许查历史，只在实际访问前校验它。
        os.environ['YTDLP_NO_PLUGINS'] = '1'
        # app.config 导入时会迁移旧配置。只给本进程一个空配置，阻止该行为和日常资料访问。
        scratch = check_local(self.home / 'isolated' / 'VideoDownloader')
        scratch.mkdir(parents=True, exist_ok=True)
        marker = check_local(scratch / 'config.json')
        try:
            with marker.open('x', encoding='utf-8') as f:
                f.write('{}')
        except FileExistsError:
            pass
        if (scratch / 'import_pending').exists():
            raise Problem('unsafe_path', '隔离环境有待导入文件，已停止。')
        os.environ['APPDATA'] = str(scratch.parent)

    def binary(self, name):
        if FROZEN:
            verify_media()
        path = check_local(ROOT / 'ffmpeg' / (name + '.exe'))
        if not path.is_file():
            raise Problem('missing_ffmpeg', '缺少 FFmpeg 或 FFprobe，请使用完整的智能体程序目录。')
        return path

    def child(self, mode, **kwargs):
        # 不继承 MCP 管道、客户端令牌、代理或任意 Python 模块路径。
        keep = ('SystemRoot', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'LOCALAPPDATA', 'SystemDrive',
                'HOMEDRIVE', 'HOMEPATH', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData', 'COMSPEC', 'PATHEXT')
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env.update(PYINSTALLER_RESET_ENVIRONMENT='1', YTDLP_NO_PLUGINS='1', PYTHONUTF8='1',
                   PATH=os.path.join(os.environ['SystemRoot'], 'System32'))
        return subprocess.Popen([*self.command, mode], creationflags=NO_WINDOW, cwd=self.home,
                                close_fds=True, env=env, **kwargs)


def default_runtime():
    if os.name != 'nt':
        raise Problem('platform', '本地智能体目前需要 Windows。')
    exe = Path(sys.executable)
    cmd = (str(exe),) if FROZEN else (str(exe), '-I', '-B', '-X', 'utf8', str(ROOT / 'agent_main.py'))
    return Runtime(Path(os.environ['LOCALAPPDATA']) / STATE_DIR,
                   Path.home() / 'Downloads' / '链接解析下载器 AI', cmd)
