"""仅在测试入口显式启用，在本轮的服务或下载进程中制造指定故障。"""
import os
import threading
import time
from pathlib import Path


def disconnect_server(base):
    """只让当前测试服务在发出信号后退出一次，不按进程号结束任何程序。"""
    if (base/'service-exited').exists():
        (base/'service-restarted').touch()
        return

    def wait():
        for _ in range(600):
            if (base/'exit-service').exists():
                (base/'service-exited').touch()
                os._exit(73)
            time.sleep(.1)
    threading.Thread(target=wait, daemon=True).start()


def install(base):
    marker = base / 'test-fault'
    if not marker.is_file():
        return
    kind = marker.read_text('ascii')
    if kind == 'advance-idle':
        from types import SimpleNamespace
        from link_agent import worker

        def monotonic():
            return time.monotonic() + (43201 if (base/'advance-idle').is_file() else 0)

        worker.time = SimpleNamespace(monotonic=monotonic, time=time.time, sleep=time.sleep)
    if kind in ('disk-before', 'disk-after'):
        from link_agent import worker

        def available_space(folder):
            if marker.exists() and (kind == 'disk-before' or any(p.stat().st_size for p in folder.glob('part-*.bin'))):
                return 12
            return 1024**3
        worker.available_space = available_space
    if kind in ('render-crash', 'render-fail'):
        from app import ffmpeg_runner

        def abort_render(*args, render_path, **kwargs):
            Path(render_path).write_bytes(b'partial file from the fixture')
            if kind == 'render-crash':
                os._exit(71)
            raise RuntimeError('controlled failure')
        ffmpeg_runner.run_ffmpeg = abort_render
    if kind == 'published':
        from link_agent.store import Store
        original = Store.update

        def after_rename(self, job_id, **changes):
            if changes.get('status') == 'completed':
                os._exit(72)
            return original(self, job_id, **changes)
        Store.update = after_rename
