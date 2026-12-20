"""独立开发入口。-I 模式仅加入程序目录，不从聊天会话的工作目录加载代码。"""
import sys
from pathlib import Path


def main():
    if not getattr(sys, 'frozen', False):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from link_agent.entry import dispatch
    from link_agent.runtime import default_runtime

    args = sys.argv[1:]
    if not args and getattr(sys, 'frozen', False):
        from link_agent.launcher import ACTIONS
        args = [ACTIONS.get(Path(sys.executable).stem, 'serve')]
    return dispatch(default_runtime(), args)


if __name__ == '__main__':
    try:
        code = main()
    except Exception:
        # 无窗口构建不得因启动失败弹出含本机路径的 Python 回溯窗口。
        if sys.stderr is not None:
            try:
                sys.stderr.write('Link Downloader could not start. Check the local installation and data directory.\n')
            except (ValueError, OSError):
                pass
        code = 1
    raise SystemExit(code)
