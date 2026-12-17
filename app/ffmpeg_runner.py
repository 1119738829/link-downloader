"""电脑版 ffmpeg 的执行、进度和取消。下载器仍由 yt-dlp 创建进程，直播收尾由 ffdl 决定。"""
import os
import subprocess
import tempfile
import threading

PROGRESS = ['-progress', 'pipe:1', '-nostats']


def start_readers(*readers):
    """同时读多个管道，避免其中一条写满，另一条一直等。"""
    threads = [threading.Thread(target=read, args=(pipe,), daemon=True) for read, pipe in readers]
    for thread in threads:
        thread.start()
    return threads


def wait_with_poll(wait, interval, tick):
    """下载时传父类的 wait，避免再次进入下载器包装过的 wait。"""
    while True:
        try:
            return wait(interval)
        except subprocess.TimeoutExpired:
            tick()


def _check_stop(proc, should_stop):
    if should_stop and should_stop():
        proc.kill()
        proc.wait()
        raise InterruptedError('cancelled') from None


def progress_fields(pipe):
    for line in pipe:
        if isinstance(line, bytes):
            line = line.decode('ascii', 'replace').strip()
        key, _, value = line.partition('=')
        yield key, value


def read_render(proc, duration, on_progress, should_stop):
    errors = []
    reader, = start_readers((errors.extend, proc.stderr))
    try:
        for key, value in progress_fields(proc.stdout):
            _check_stop(proc, should_stop)
            if key == 'out_time_us' and duration and on_progress:
                try:
                    on_progress(min(1.0, int(value) / 1e6 / duration))
                except ValueError:
                    pass
        proc.wait()
    finally:
        if proc.returncode is None:
            proc.kill()
            proc.wait()
        reader.join()
        for pipe in (proc.stdout, proc.stderr):
            if hasattr(pipe, 'close'):
                pipe.close()
    return ''.join(errors[-5:]).strip()


def run_ffmpeg(cmd, cwd=None, should_stop=None, *, render_path=None, duration=None, on_progress=None, flags=0):
    """字幕和 GIF 定时检查取消。弹幕版还读取进度，并确认输出已经生成。"""
    flags |= getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    if render_path is not None:
        proc = subprocess.Popen([*cmd, *PROGRESS, render_path], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=flags, text=True, encoding='utf-8', errors='replace')
        error = read_render(proc, duration, on_progress, should_stop)
        if proc.returncode != 0 or not os.path.exists(render_path):
            raise RuntimeError(error or f'ffmpeg 退出码 {proc.returncode}')
        return
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                                creationflags=flags)
        wait_with_poll(proc.wait, 0.2, lambda: _check_stop(proc, should_stop))
        if proc.returncode:
            err.seek(0)
            raise RuntimeError(err.read().decode('utf-8', 'replace').strip()[-300:] or f'ffmpeg 退出码 {proc.returncode}')
