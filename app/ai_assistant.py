"""AI 助手：让 Codex、Claude Code 等 AI 工具用本软件解析和下载（MCP）。

AI 工具启动的是 agent_main.py（打包后叫 LinkDownloaderMCP.exe），代码在 link_agent 里。这里是软件这一边要做的：
准备给 AI 工具打开的对话文件夹、给出接到别处用的命令、软件开着时替它下载、看它在下什么。界面在 settings_dialog.py。
"""
import contextlib
import sqlite3
import subprocess
import time

from link_agent import desktop, workspace
from link_agent.runtime import FROZEN, ROOT, Problem, default_runtime, execution_lock

__all__ = ('Assistant', 'Problem')


class Assistant:
    def __init__(self, runtime=None):
        self.runtime = runtime or default_runtime()
        self._proc = None
        self._wanted = False

    # ------------------------------------------------------------ 接入
    @property
    def folder(self):
        return str(self.runtime.chat)

    def ready(self):
        return workspace.ready(self.runtime.chat)

    def prepare(self):
        """准备对话文件夹。已经有了就更新成现在的程序位置和说明。文件被人改过时报 Problem，不覆盖。"""
        workspace.configure(self.runtime.chat, self.runtime.command)

    def refresh(self):
        """软件更新、换了文件夹以后，对话文件夹里记的程序位置要跟着变。用户改过的不动。"""
        if FROZEN:              # 更新时正被 AI 工具用着的旧助手，安装器改名留在这里（installer.iss）。还在用就下次再删
            with contextlib.suppress(OSError):
                (ROOT / 'mcp.old').unlink(missing_ok=True)
        if self.ready():
            with contextlib.suppress(Problem, OSError):
                self.prepare()

    def remove(self):
        """撤下自己放进去的文件，别的都留着"""
        workspace.configure(self.runtime.chat, self.runtime.command, disconnect=True)
        with contextlib.suppress(OSError):
            self.runtime.chat.rmdir()               # 里面还有用户的东西就删不掉，正好

    def snippet(self, kind):
        """接到别处用的内容：claude、codex 是在终端里运行的命令，json 是通用配置"""
        if kind == 'json':
            return workspace.json_config(self.runtime.command)
        program = subprocess.list2cmdline(self.runtime.command)
        scope = '--scope user ' if kind == 'claude' else ''
        return f'{kind} mcp add {scope}{workspace.SERVER} -- {program}'

    # ------------------------------------------------------------ 替它下载
    def tick(self, asked):
        """软件开着时隔一会儿叫一次。助手来请了，就启动一个下载进程。它跟着软件一起退出，排队的做完自己也会退出。"""
        self._wanted = self._wanted or asked
        if self._wanted and not self.downloading():
            self._wanted = False
            self.runtime.home.mkdir(parents=True, exist_ok=True)
            self._proc = self.runtime.start('app-drain')

    def downloading(self):
        return self._proc is not None and self._proc.poll() is None

    def stop(self):
        """退出软件时用。没下完的记为中断，可以在 AI 工具里重试。"""
        if self.downloading():
            self._proc.kill()
            self._proc.wait(5)

    # ------------------------------------------------------------ 看状态
    def output(self):
        return str(desktop.downloads(self.runtime))

    def jobs(self):
        """{状态: 个数}，只算最近一天的。没用过、读不出时是空的"""
        path = self.runtime.home / 'agent.db'
        try:
            if not path.is_file():
                return {}
            with contextlib.closing(sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True, timeout=.3)) as db:
                return dict(db.execute('SELECT status, count(*) FROM jobs WHERE updated>? GROUP BY status',
                                       (time.time() - 86400,)))
        except (sqlite3.Error, OSError):
            return {}

    def pending(self, *, everyone=False):
        """还没下完的有几个。平时只算软件替它下的；更新软件时要连 AI 工具自己在下的一起算，用的是同一套程序文件。"""
        jobs = self.jobs() if self.downloading() or everyone and self._taken() else {}
        return sum(jobs.get(s, 0) for s in ('queued', 'running', 'processing', 'publishing', 'canceling'))

    def _taken(self):
        """AI 工具自己开的下载进程正在干活。只看有没有占着那把锁，记录里的状态可能是断电留下的"""
        lock = self.runtime.home / 'executor.lock'
        try:
            if not lock.is_file():
                return False
            with execution_lock(lock) as free:
                return not free
        except (Problem, OSError):
            return False
