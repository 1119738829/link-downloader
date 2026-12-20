"""程序位置、私有目录及进程边界。路径只能由本机入口指定。"""
import ctypes
import os
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = getattr(sys, 'frozen', False)
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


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
        path = check_local(ROOT / 'ffmpeg' / (name + '.exe'))
        if not path.is_file():
            raise Problem('missing_ffmpeg', '缺少 FFmpeg 或 FFprobe，请使用完整的智能体程序目录。')
        return path

    def child(self, mode, **kwargs):
        # 不继承 MCP 管道、客户端令牌、代理或任意 Python 模块路径。
        keep = ('SystemRoot', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'LOCALAPPDATA', 'SystemDrive',
                'HOMEDRIVE', 'HOMEPATH', 'ProgramFiles', 'ProgramData', 'COMSPEC', 'PATHEXT')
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
    return Runtime(Path(os.environ['LOCALAPPDATA']) / 'LinkDownloaderAgent',
                   Path.home() / 'Downloads' / '链接解析下载器 AI', cmd)
