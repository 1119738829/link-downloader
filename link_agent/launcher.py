"""只供人在程序目录直接启动，MCP 没有接入配置、启停后台或写路径的工具。"""
import contextlib
import json
import sys
import time
from pathlib import Path

from .runtime import FROZEN, ROOT, Problem, check_local, verify_media
from .store import Store
from .worker import EXECUTOR_BUSY, launch
from .workspace import PROJECT, configure_projects, current, replace

ACTIONS = {'1-开始使用': 'start', '2-停止后台': 'stop', '3-断开接入': 'disconnect'}
LOGIN_ACTIONS = {'4-复用原软件登录': 'login-share', '5-导入登录文件': 'login-import',
                 '6-查看登录设置': 'login-status', '7-停用登录并清除导入': 'login-off'}
GUIDE = f'请用 Codex 或 Claude Code 从本目录的“{PROJECT}”新建会话，发送“检查下载助手连接”。'
MESSAGES = {
    'prepared': GUIDE + '长任务建议先双击“1-开始使用”。',
    'independent': GUIDE + '独立后台正在运行。连续空闲 12 小时后会退出。',
    'busy': GUIDE + '已有按需执行的任务。等它结束后再双击“1-开始使用”启动独立后台。',
    'stopping': '已通知独立后台。处理完队列后自动退出，接入配置保留。',
    'stopped': '未发现正在运行的独立后台，接入配置保留。',
    'disconnected': '已撤下专用接入，重新打开客户端后生效。后台完成队列后退出，个人文件和下载记录保留。',
}
HEADER = '链接解析下载器 AI · 最近一次本地操作\r\n'
LOGIN_HEADER = '链接解析下载器 AI · 最近一次本地登录操作\r\n'


def flag_worker(store, stop):
    store.reconcile()
    with store.db(True) as db:
        runner = db.execute('SELECT * FROM runner').fetchone()
        if not runner:
            return ''
        if not runner['independent']:
            return 'busy'
        # 再次主动启动时重新计算空闲时间，已经提交的任务不被中断。
        db.execute('UPDATE runner SET stop=? WHERE id=1', (1 if stop else -1,))
        return 'stopping' if stop else 'independent'


def begin(store):
    process = None
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        # 等子进程登记时只读账本。反复执行恢复检查会与刚启动的子进程争用同一把文件锁。
        with store.db() as db:
            registered = db.execute('SELECT 1 FROM runner').fetchone()
        if registered:
            state = flag_worker(store, False)
            if state:
                return state
        elif process is None or process.poll() is not None:
            if process is not None and process.returncode != EXECUTOR_BUSY:
                break
            # 另一客户端可能正在短暂核对现场。只有锁已释放，才在原时限内再启动。
            if store.reconcile():
                process = launch(store, independent=True)
        time.sleep(.1)
    raise Problem('startup', '接入目录已准备，独立后台未能确认启动。请检查本机运行限制或稍后再试。')


def check_components():
    verify_media()
    if FROZEN:
        from .youtube_runtime import verify_js
        verify_js(ROOT / 'runtime', ROOT / 'yt_dlp_ejs' / 'yt' / 'solver')
    try:
        from .sites import SITES, extractor_classes
        from .site_reader import Reader

        # 只加载本地代码，验证打包后按需导入的模块可用，不发起访问。
        if not Reader or not all(extractor_classes(site) for site in SITES):
            raise ImportError()
    except Exception:
        raise Problem('parser', '分享链接解析组件加载失败，请核对整套程序文件。') from None


def apply(runtime, action, package):
    if action in ('start', 'prepare'):
        check_local(runtime.output)
        check_components()
        configure_projects(package, runtime.command)
        return 'prepared' if action == 'prepare' else begin(Store(runtime))
    if action == 'disconnect':
        configure_projects(package, runtime.command, disconnect=True)
    state = flag_worker(Store(runtime), True) if (runtime.home / 'agent.db').exists() else ''
    if action == 'disconnect':
        return 'disconnected'
    return 'stopping' if state == 'stopping' else 'stopped'


def manage(runtime, action, package=None, *, source=None):
    package = package or (Path(sys.executable).parent if FROZEN else ROOT / 'build' / 'agent-local')
    local = action in LOGIN_ACTIONS.values()
    try:
        check_local(package).mkdir(parents=True, exist_ok=True)
        if local:
            from .local_login import change
            # 在 prepare 隔离 APPDATA 前处理单独的本地操作。不会启动 MCP 或后台。
            result = dict(status=action, message=change(runtime, action, source=source))
            if action != 'login-off':
                result['message'] += '\r\n旧版会话不会自动升级。首次使用请双击“1-开始使用”。' + GUIDE
        else:
            runtime.prepare()
            state = apply(runtime, action, package)
            result = dict(status=state, message=MESSAGES[state])
    except Problem as exc:
        result = exc.result()
    except Exception:
        result = Problem('setup', '未能完成操作，请检查程序目录是否完整、可写，或是否有其他进程占用。').result()
    # 只更新专用状态文件，不启动记事本、资源管理器或命令行窗口。
    with contextlib.suppress(Problem, OSError):
        path = package / ('登录状态.txt' if local else '助手状态.txt')
        header = LOGIN_HEADER if local else HEADER
        before = current(path)
        if before is None or before.startswith(header.encode('utf-8-sig')):
            text = header + time.strftime('%Y-%m-%d %H:%M:%S') + '\r\n' + result['message'] + '\r\n'
            replace(path, before, text.encode('utf-8-sig'))
    if sys.stdout:
        sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode() + b'\n')
    return 1 if result['status'] == 'error' else 0
