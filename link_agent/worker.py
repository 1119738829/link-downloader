"""串行处理本机队列。只有转码等短期子进程跟随当前执行器退出。"""
import ctypes
import hashlib
import http.client
import os
import shutil
import time

from app import proc_job

from .media import CHANGED, MAX_IMAGE, check_image, render
from .network import NETWORK, Network
from .output import Stage, owner
from .runtime import Problem, check_local
from .store import ACTIVE, Store, lookup, unseal

MAX_BYTES = 64 * 1024**3
RESERVE_BYTES = 32 * 1024**2
EXECUTOR_BUSY = 75  # 仅表示本次没拿到执行锁，与入口参数错误、解释器启动失败区分。


def available_space(folder):
    return shutil.disk_usage(check_local(folder)).free


class Transfer:
    def __init__(self, store, key):
        self.store = store
        self.runtime = store.runtime
        self.key = key
        self.stage = None
        self.next_check = self.next_report = self.next_space_check = 0
        self.received = self.total = 0
        self.progress = None
        self.net = Network(self.runtime, check=self.check, limit=30000)
        self.deadline = time.monotonic() + 12 * 3600

    def require_space(self, needed=0):
        # 保留一点空间让 Windows 和任务账本仍能写入错误及回滚记录。
        if available_space(self.stage.work) < needed + RESERVE_BYTES:
            raise Problem('space', '下载盘可用空间不足。视频处理时需要同时存放源文件和成品，请腾出空间后重试。')
        self.next_space_check = time.monotonic() + 1

    def stopped(self):
        now = time.monotonic()
        if now > self.deadline:
            raise Problem('timeout', '本次下载超过 12 小时，已停止。')
        if now < self.next_check:
            return False
        self.next_check = now + .15
        with self.store.db() as db:
            if lookup(db, self.key, state_only=True)['status'] == 'canceling':
                return True
        if self.stage and now >= self.next_space_check:
            self.require_space()
        return False

    def check(self):
        if self.stopped():
            raise InterruptedError()

    def report(self, phase, progress=None, *, force=False):
        if progress is None and self.total:
            progress = min(89, self.received * 89 / self.total)
        if progress is not None:
            self.progress = round(max(self.progress or 0, progress), 1)
        if force or time.monotonic() >= self.next_report:
            self.next_report = time.monotonic() + .25
            self.store.update(self.key, bytes=self.received, total=self.total, phase=phase,
                              progress=self.progress)

    def copy(self, source, dest, phase, limit=MAX_BYTES):
        self.check()
        span = source.get('span', '')
        playback = None
        if '_playback' in source:
            from .tiktok_media import Playback
            playback = Playback.restore(self.net, source['_playback'])
        with self.net.open(source['url'], referer=source.get('referer', ''), span=span,
                           playback=playback) as (response, _):
            size = response.getheader('Content-Length')
            expected = source.get('filesize')
            etag = source.get('etag')
            if (response.status != (206 if span else 200)
                    or (span and response.getheader('Content-Range', '').partition('/')[0] != 'bytes ' + span[6:])
                    or (etag and etag != response.getheader('ETag'))):
                raise Problem('changed', CHANGED)
            if size is not None and (not size.isdecimal() or len(size) > 15 or int(size) > limit):
                raise Problem('too_large', '媒体超过单次允许的大小。')
            if size is not None and expected and expected != int(size):
                raise Problem('changed', CHANGED)
            if size is not None and not self.total and int(size) > RESERVE_BYTES:
                self.require_space(int(size))
            count = 0
            digest = hashlib.sha256()
            left = source.get('head_size', 0)
            while True:
                self.check()
                block = response.read1(128 * 1024)
                if not block:
                    break
                count += len(block)
                self.received += len(block)
                if count > limit or self.received > MAX_BYTES:
                    raise Problem('too_large', '本次下载超过允许的大小。')
                if left:
                    digest.update(block[:left])
                    left = max(0, left - len(block))
                    if not left and digest.hexdigest() != source['head_sha256']:
                        raise Problem('changed', CHANGED)
                dest.write(block)
                self.report(phase)
            if left or not count or (size is not None and count != int(size)) or (expected and count != expected):
                raise Problem('incomplete', '媒体传输中断或大小不符，未保存不完整文件。')

    def image(self, source, name):
        temp = self.stage.work / (name + '.bin')
        with self.stage.create(temp) as f:
            self.copy(source, f, '保存' + name, MAX_IMAGE)
        ext, meta = check_image(self.runtime, temp)
        path = self.stage.ready / f'{name}.{ext}'
        self.stage.remember(path, owner(temp.stat()))
        os.rename(temp, path)
        self.stage.add(path, meta)

    def execute(self, plan):
        option = plan['option']
        streams = option.get('_streams') or []
        resources = [*streams, *(image for _, image in plan['images'])]
        if plan['cover']:
            resources.append(plan['cover'])
        if resources and all(s.get('filesize') for s in resources):
            self.total = sum(s['filesize'] for s in resources)
            if self.total > MAX_BYTES:
                raise Problem('too_large', '媒体超过单次允许的大小。')
        self.stage = Stage(self.store, self.key)
        try:
            self.require_space(self.total)
            if streams:
                paths = []
                for i, source in enumerate(streams):
                    path = self.stage.work / f'part-{i}.bin'
                    with self.stage.create(path) as f:
                        parts = source.get('parts') or [source]
                        for index, part in enumerate(parts, 1):
                            phase = '下载中' if len(parts) == 1 else f'下载第 {i+1} 路 · 分片 {index}/{len(parts)}'
                            self.copy(part, f, phase)
                            if not self.total and len(parts) > 1:
                                self.report(phase, (i + index / len(parts)) * 89 / len(streams))
                    paths.append(path)
                # 合并视频保留原编码，先为额外的一份成品核对空间。提取声音不按整部视频估算。
                if option['kind'] == 'video':
                    self.require_space(sum(check_local(p).stat().st_size for p in paths))
                self.progress = 90
                self.store.update(self.key, status='processing', phase='处理音视频', progress=self.progress,
                                  bytes=self.received, total=self.total)
                path, meta = render(self.runtime, paths, self.stage, option,
                                    lambda p: self.report('处理音视频', 90 + p * 8), self.stopped)
                self.stage.add(path, meta)
            if plan['cover']:
                self.image(plan['cover'], '封面')
            for ordinal, (index, image) in enumerate(plan['images'], 1):
                self.image(image, f'图片_{index:02d}')
                self.report('保存图片', 98 * ordinal / len(plan['images']), force=True)
            self.check()
            self.report('核对成品', 99, force=True)
            self.stage.publish(plan['title'])
        finally:
            self.stage.close()


def in_windows_job():
    answer = ctypes.c_int()
    ok = ctypes.windll.kernel32.IsProcessInJob(ctypes.c_void_p(-1), None, ctypes.byref(answer))
    return not ok or bool(answer.value)


def handle(store, row):
    key = row['id']
    failure = None
    try:
        if row['expires'] <= time.time():
            raise Problem('expired', '下载排队时间过长，请重新解析。')
        Transfer(store, key).execute(unseal(row['plan']))
    except InterruptedError:
        failure = Problem('canceled', '任务已取消。')
    except Problem as exc:
        failure = exc
    except (http.client.HTTPException, ConnectionError, TimeoutError):
        failure = Problem('network', NETWORK)
    except OSError:
        failure = Problem('disk', '无法读写下载目录，请检查本机剩余空间、路径和文件占用。')
    except Exception:
        failure = Problem('worker', '处理媒体时出现异常，未确认保存。请重新查询本机任务。')
    if failure:
        with store.db(True) as db:
            state = lookup(db, key, state_only=True)['status']
            if state == 'publishing':
                from .output import recover_publish
                recover_publish(store.runtime, db, lookup(db, key))
            elif state == 'canceling' or failure.code == 'canceled':
                db.execute("UPDATE jobs SET status='canceled',updated=?,phase='已取消',plan=NULL WHERE id=?",
                           (time.time(), key))
            elif state != 'completed':
                db.execute("UPDATE jobs SET status='failed',updated=?,code=?,message=?,phase='失败' WHERE id=?",
                           (time.time(), failure.code, str(failure), key))


def run_queue(runtime, independent=False):
    store = Store(runtime)
    with store.execution_lock() as acquired:
        if not acquired:
            return EXECUTOR_BUSY
        store.recover_locked()
        proc_job.install()
        with store.db(True) as db:
            db.execute("INSERT INTO runner(id,independent,in_job) VALUES(1,?,?)", (independent, in_windows_job()))
        idle = time.monotonic()
        try:
            while True:
                with store.db(True) as db:
                    worker = db.execute('SELECT * FROM runner').fetchone()
                    if worker['stop'] < 0:
                        idle = time.monotonic()
                        db.execute('UPDATE runner SET stop=0')
                    # queued 状态下 updated 就是本次入队时间，重试排在已等待的任务之后。
                    job = db.execute("SELECT id,expires,plan FROM jobs WHERE status='queued' "
                                     "ORDER BY updated,rowid LIMIT 1").fetchone()
                    if job:
                        db.execute("UPDATE jobs SET status='running',updated=?,phase='准备下载' WHERE id=?",
                                   (time.time(), job['id']))
                    elif worker['stop'] > 0 or time.monotonic() - idle > (43200 if worker['independent'] else 1.0):
                        db.execute('DELETE FROM runner')
                        return 0
                if job:
                    handle(store, job)
                    idle = time.monotonic()
                else:
                    time.sleep(.7 if independent else .25)
        finally:
            with store.db(True) as db:
                db.execute('DELETE FROM runner')


def launch(store, independent=False):
    # 用无名临时文件隔开 MCP 管道，也兼容 NUL 不可用的电脑。
    import tempfile
    with tempfile.TemporaryFile(dir=store.runtime.home) as empty:
        return store.runtime.child('independent' if independent else 'drain',
                                   stdin=empty, stdout=empty, stderr=empty)


def handoff(store, key):
    """先持久化再接单，跨进程确认队列有消费者。进程在启动中消失也留可查询的记录。"""
    proc = None
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        with store.db() as db:
            state = lookup(db, key, state_only=True)['status']
            runner = db.execute('SELECT * FROM runner').fetchone()
        if state not in ACTIVE:
            break
        if runner:
            with store.execution_lock() as free:
                if not free:
                    break
                store.recover_locked()
            continue
        if proc is None or proc.poll() is not None:
            if proc and proc.returncode != EXECUTOR_BUSY:
                break
            try:
                proc = launch(store)
            except OSError:
                break
        time.sleep(.08)
    with store.db(True) as db:
        if not db.execute('SELECT 1 FROM runner').fetchone():
            db.execute("UPDATE jobs SET status='interrupted',code='startup',phase='未接单',"
                       "message='后台下载进程未能启动。可以按任务号重试。' WHERE id=? AND status='queued'", (key,))
    return store.status(key)
