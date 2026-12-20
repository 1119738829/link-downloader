"""仅为上游 YouTube 提取器提供随包核验的运行时，不搜索 PATH 或下载脚本。"""
import os
import stat
from pathlib import Path

from .runtime import FROZEN, ROOT, Problem, check_local, media_digest

DENO_VERSION = 'v2.9.9'
DENO_ASSET = 'deno-x86_64-pc-windows-msvc.zip'
ZIP_HASH = 'efdeb5d780faba02b4af2dddaaae6b360c188f97f0e43774df56e0240b7aeade'
LICENSE_HASH = 'f62497fffecc0852960c8d3e6934b9db86d16396e9b604072e923892cae3a588'
DENO_HASH = '0c4af03c7512cd49fb3133539a75d4df13359ea4dc60fbf0029c8303ec061b88'
EJS = {
    'core.min.js': '0d53402acfb7633a0cef0f7721a4c6afcaf535e69b9929b3735cd91d86b4d304',
    'lib.min.js': 'e6fe4b2737342acc9d89fa5f92d396327f70e4eb440502559dd10698db4eeb92',
}
MISSING = 'YouTube 本地播放组件缺失或校验失败。请恢复完整的本地助手程序目录。'


def checked(path, expected):
    try:
        info = check_local(path).stat()
        key = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
        if stat.S_ISREG(info.st_mode) and media_digest(path, key) == expected:
            return path
    except OSError:
        pass
    raise Problem('youtube_runtime', MISSING)


def verify_js(folder, scripts):
    for name, expected in EJS.items():
        checked(scripts / name, expected)
    return checked(folder / 'deno.exe', DENO_HASH)


def local_js(runtime):
    if FROZEN:
        folder, scripts = ROOT / 'runtime', ROOT / 'yt_dlp_ejs' / 'yt' / 'solver'
    else:
        folder = ROOT / 'build' / 'agent-deno'
        if not (folder / 'deno.exe').exists():
            return {}
        try:
            import yt_dlp_ejs.yt.solver as solver
        except ImportError:
            return {}
        scripts = Path(solver.__file__).parent
    exe = verify_js(folder, scripts)
    # 子进程只继承 Runtime.child 的最小环境。上游 Deno 以 --no-prompt、--no-remote、
    # --no-config、--no-npm、--cached-only 启动，不提供文件、网络或子进程授权。
    cache = check_local(runtime.home / 'isolated' / 'deno')
    os.environ.update(DENO_DIR=str(cache), DENO_NO_UPDATE_CHECK='1', DENO_NO_PROMPT='1')
    return {'deno': {'path': str(exe)}}
