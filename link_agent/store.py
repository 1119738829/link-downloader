"""跨进程账本。短期资源和成品路径只以当前 Windows 用户的 DPAPI 密文存储。"""
import contextlib
import hashlib
import json
import msvcrt
import secrets
import sqlite3
import time

from app.secure_store import dpapi

from .catalog import public, select
from .runtime import Problem, check_local, check_member

OFFER_TTL = 30 * 60
JOB_TTL = 24 * 3600
HISTORY_TTL = 30 * 86400
QUEUE_LIMIT = 20
ACTIVE = ('queued', 'running', 'processing', 'publishing', 'canceling')
INTERRUPTED = '执行进程已中断。请检查任务状态，确认后可按原选择重试。'
EXPIRED = '选择已过期或不属于这个本地助手。请重新解析，再核对作品和档位。'
# 轮询不把几兆字节的分片计划读进 Python，重试只需判断计划是否仍保留。
SUMMARY_FIELDS = ('id,created,status,updated,attempt,phase,bytes,total,progress,code,message,expires,'
                  'plan IS NOT NULL AS retry_plan')
SCHEMA = """
CREATE TABLE IF NOT EXISTS offers(id TEXT PRIMARY KEY, expires REAL NOT NULL, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
    id TEXT PRIMARY KEY, selection TEXT NOT NULL UNIQUE, status TEXT NOT NULL, created REAL NOT NULL,
    updated REAL NOT NULL, expires REAL NOT NULL, plan BLOB, attempt INTEGER NOT NULL DEFAULT 1,
    phase TEXT NOT NULL DEFAULT '', bytes INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
    progress REAL, code TEXT NOT NULL DEFAULT '', message TEXT NOT NULL DEFAULT '', result BLOB, pending BLOB);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(status, created);
CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS staging(id TEXT PRIMARY KEY, journal BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS runner(
    id INTEGER PRIMARY KEY CHECK(id=1), independent INTEGER NOT NULL, in_job INTEGER NOT NULL, stop INTEGER DEFAULT 0);
"""


def seal(data):
    return dpapi(json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode(), True)


def unseal(data):
    try:
        return json.loads(dpapi(data, False))
    except (ValueError, OSError, TypeError):
        raise Problem('unreadable', '无法读取此 Windows 用户的本地任务，请重新解析。') from None


def lookup(db, job_id, *, state_only=False):
    fields = 'status' if state_only else SUMMARY_FIELDS + ',result,pending'
    job = db.execute(f'SELECT {fields} FROM jobs WHERE id=?', (job_id,)).fetchone()
    if job is None:
        raise Problem('unknown_job', '没有这个任务，请核对任务号或查询近期任务。')
    return job


def require_queue_slot(db):
    # 在同一个写事务内检查首次提交和重试。已提交请求的重放不占用空位。
    if db.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0] >= QUEUE_LIMIT:
        raise Problem('busy', '下载队列已满，请等待前面的任务完成。')


def summary(job, runner=None, *, runtime=None):
    state = job['status']
    doc = dict(job_id=job['id'], status=state, attempt=job['attempt'], phase=job['phase'],
               bytes_received=job['bytes'], total_bytes=job['total'] or None, percent=job['progress'],
               created_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(job['created'])))
    if job['message']:
        doc.update(message=job['message'], code=job['code'])
    if state in ACTIVE:
        doc['execution'] = 'starting'
        if runner:
            doc['execution'] = 'independent' if runner['independent'] else 'on_demand'
            if not runner['independent']:
                doc['notice'] = ('下载进程由当前客户端启动。客户端可能在退出时结束其进程树，'
                                 '长任务建议使用独立下载模式。断开后可用任务号查询。')
            doc['windows_job'] = bool(runner['in_job'])
    if state == 'completed':
        doc.update(percent=100)
        if runtime is not None:
            from .output import verify_files
            try:
                doc['files'] = verify_files(runtime, unseal(job['result']))
            except (Problem, TypeError, KeyError, ValueError):
                doc['files'] = []
            if not doc['files']:
                doc['notice'] = '交付已记录，但无法读出成品回执。请检查默认下载目录，不会自动重下。'
            elif any(f['availability'] != 'available' for f in doc['files']):
                doc['notice'] = '曾经交付成功，但原位置的文件已移动、更改或无法核对。不会自动重下或覆盖。'
    if state in ('interrupted', 'failed'):
        doc['can_retry'] = bool(job['retry_plan'] and job['expires'] > time.time() and
                                job['code'] not in ('changed', 'access', 'blocked_url', 'media', 'missing_output',
                                                    'unreadable'))
    return doc


class Store:
    def __init__(self, runtime):
        self.runtime = runtime
        self.path = check_local(runtime.home / 'agent.db')
        self.lock = check_local(runtime.home / 'executor.lock')
        # 两个新连接若同时从读锁升级以首次开启 WAL，SQLite 为避免死锁可能直接
        # 返回 BUSY。先关闭当前连接释放锁，再在原有等待上限内重做幂等建表。
        deadline = time.monotonic() + 6
        while True:
            try:
                with self.db(timeout=max(0, deadline - time.monotonic())) as db:
                    db.execute('PRAGMA journal_mode=WAL').fetchone()
                    db.executescript(SCHEMA)
                break
            except sqlite3.OperationalError as exc:
                if (getattr(exc, 'sqlite_errorcode', 0) & 0xff) != sqlite3.SQLITE_BUSY:
                    raise
                left = deadline - time.monotonic()
                if left <= 0:
                    raise Problem('busy', '本机任务数据库仍被占用，请稍后重新连接。') from None
                time.sleep(min(.05, left))
        self.prune()

    @contextlib.contextmanager
    def db(self, write=False, *, timeout=6):
        check_local(self.path)
        for suffix in ('-wal', '-shm', '-journal'):
            check_member(self.path.with_name(self.path.name + suffix))
        with contextlib.closing(sqlite3.connect(self.path, isolation_level=None, timeout=timeout)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA foreign_keys=ON')
            if write:
                db.execute('BEGIN IMMEDIATE')
            with db:
                yield db

    def prune(self):
        now = time.time()
        with self.db(True) as db:
            db.execute('DELETE FROM offers WHERE expires<=?', (now,))
            db.execute("UPDATE jobs SET plan=NULL WHERE plan IS NOT NULL AND expires<=? AND status IN "
                       "('failed','interrupted','canceled','completed')", (now,))
            db.execute("DELETE FROM jobs WHERE updated<? AND status IN ('completed','failed','interrupted','canceled')",
                       (now - HISTORY_TTL,))

    def remember(self, catalog):
        self.reconcile()
        now = time.time()
        key = 'p_' + secrets.token_hex(12)
        with self.db(True) as db:
            db.execute('DELETE FROM offers WHERE expires<=?', (now,))
            if db.execute('SELECT count(*) FROM offers').fetchone()[0] >= 100:
                raise Problem('busy', '短期解析记录已满，请稍后再试。')
            db.execute('INSERT INTO offers VALUES(?,?,?)', (key, now + OFFER_TTL, seal(catalog)))
            runner = db.execute('SELECT independent,stop FROM runner').fetchone()
        ready = bool(runner and runner['independent'] and runner['stop'] <= 0)
        result = dict(status='ready', inspection_id=key, expires_in_seconds=OFFER_TTL,
                      independent=ready, **public(catalog))
        if not ready:
            result['notice'] = '当前按需执行。若要关掉对话后继续长下载，建议先从程序目录双击“1-开始使用”。'
        return result

    def offer(self, key, db=None):
        if db is None:
            with self.db() as connection:
                return self.offer(key, connection)
        row = db.execute('SELECT data FROM offers WHERE id=? AND expires>?', (key, time.time())).fetchone()
        if not row:
            raise Problem('expired', EXPIRED)
        return unseal(row[0])

    def enqueue(self, inspection_id, item_id, option_id, images, save_cover):
        # 请求重试先查原回执，即使解析记录恰好过期也不会重复入队。
        identity = [inspection_id, item_id, option_id, sorted(images) if images is not None else None, save_cover]
        fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        with self.db(True) as db:
            old = db.execute('SELECT id FROM jobs WHERE selection=?', (fingerprint,)).fetchone()
            if old:
                return old[0], False
            check_local(self.runtime.output)
            plan = select(self.offer(inspection_id, db), item_id, option_id, images, save_cover)
            require_queue_slot(db)
            now = time.time()
            key = 'd_' + secrets.token_hex(12)
            db.execute("INSERT INTO jobs(id,selection,status,created,updated,expires,plan) VALUES(?,?,'queued',?,?,?,?)",
                       (key, fingerprint, now, now, now + JOB_TTL, seal(plan)))
            choice = plan['option']
            receipt = {k: choice[k] for k in ('kind', 'height', 'width', 'has_audio') if k in choice}
            receipt.update(cover=bool(plan['cover']), image_count=len(plan['images']))
            if plan['images']:
                receipt['images'] = [number for number, _ in plan['images']]
            db.execute('INSERT INTO receipts VALUES(?,?)', (key, seal(receipt)))
            return key, True

    def cancel(self, key):
        with self.db(True) as db:
            job = lookup(db, key)
            if job['status'] in ('queued', 'interrupted'):
                db.execute("UPDATE jobs SET status='canceled',plan=NULL,updated=?,message='',code='',phase='已取消' "
                           "WHERE id=?", (time.time(), key))
            elif job['status'] in ('running', 'processing'):
                db.execute("UPDATE jobs SET status='canceling',updated=?,phase='取消中' WHERE id=?", (time.time(), key))
            elif job['status'] in ('publishing', 'completed'):
                return dict(summary(job), notice='已进入保存阶段或已完成，取消不会删除文件。')
        return self.status(key)

    def retry(self, key, attempt):
        with self.db(True) as db:
            job = lookup(db, key)
            if job['attempt'] != attempt:
                return False
            if not summary(job).get('can_retry'):
                raise Problem('retry', '任务无法直接重试，请先查询状态。原选择失效时需要重新解析。')
            require_queue_slot(db)
            check_local(self.runtime.output)
            db.execute("UPDATE jobs SET status='queued',updated=?,attempt=attempt+1,code='',message='',"
                       "progress=NULL,phase='',bytes=0,total=0 WHERE id=?", (time.time(), key))
        return True

    @contextlib.contextmanager
    def execution_lock(self):
        # Windows 在进程消失时释放文件区域锁。无需按可能已被系统复用的进程号终止进程。
        with check_local(self.lock).open('a+b') as f:
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except PermissionError:
                yield False
                return
            try:
                yield True
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

    def recover_locked(self):
        from .output import recover_publish, recover_staging
        with self.db(True) as db:
            db.execute('DELETE FROM runner')
            db.execute("UPDATE jobs SET status='canceled',plan=NULL,updated=?,phase='已取消' WHERE status='canceling'",
                       (time.time(),))
            db.execute("UPDATE jobs SET status='interrupted',code='interrupted',message=?,updated=?,phase='已中断' "
                       "WHERE status IN ('running','processing') OR (status='queued' AND updated<?)",
                       (INTERRUPTED, time.time(), time.time()-12))
            for job in db.execute("SELECT id,pending FROM jobs WHERE status='publishing'").fetchall():
                recover_publish(self.runtime, db, job)
            recover_staging(self.runtime, db)

    def reconcile(self):
        """只有持锁者能恢复现场。返回本次是否拿到过锁，启动子进程后仍需另行确认。"""
        with self.execution_lock() as acquired:
            if acquired:
                self.recover_locked()
            return acquired

    def status(self, key):
        self.reconcile()
        with self.db() as db:
            doc = summary(lookup(db, key), db.execute('SELECT * FROM runner').fetchone(), runtime=self.runtime)
            return self.with_selection(db, doc)

    @staticmethod
    def with_selection(db, doc):
        if doc['status'] == 'queued':
            doc['jobs_ahead'] = db.execute(
                "SELECT count(*) FROM jobs AS a JOIN jobs AS b ON b.id=? WHERE "
                "a.status IN ('running','processing','publishing','canceling') OR "
                "(a.status='queued' AND (a.updated,a.rowid)<(b.updated,b.rowid))",
                (doc['job_id'],)).fetchone()[0]
        row = db.execute('SELECT data FROM receipts WHERE id=?', (doc['job_id'],)).fetchone()
        if row:
            with contextlib.suppress(Problem):
                doc['selection'] = unseal(row[0])
        return doc

    def recent(self):
        self.reconcile()
        self.prune()
        with self.db() as db:
            worker = db.execute('SELECT * FROM runner').fetchone()
            jobs = [self.with_selection(db, summary(job, worker))
                    for job in db.execute(f'SELECT {SUMMARY_FIELDS} FROM jobs ORDER BY created DESC,rowid DESC LIMIT 15')]
        return dict(status='ok', independent=bool(worker and worker['independent']), jobs=jobs)

    def update(self, key, **changes):
        changes['updated'] = time.time()
        with self.db(True) as db:
            stop = lookup(db, key, state_only=True)['status'] == 'canceling'
            if stop and changes.get('status') != 'canceled':
                raise InterruptedError()
            query = ', '.join(f'{name}=?' for name in changes)
            db.execute(f'UPDATE jobs SET {query} WHERE id=?', (*changes.values(), key))
