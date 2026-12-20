"""同卷暂存，Windows 不覆盖的目录改名一次交付作品和附件。"""
import contextlib
import os
import tempfile
import time
from pathlib import Path

from .runtime import Problem, check_local
from .store import INTERRUPTED, seal, unseal


def identity(path):
    st = check_local(path).stat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def matches(folder, records):
    try:
        if not check_local(folder).is_dir():
            return False
        if set(p.name for p in folder.iterdir()) != {row['name'] for row in records}:
            return False
        return all(identity(folder / row['name']) == row['stamp'] for row in records)
    except (Problem, OSError):
        return False


def files(folder, records):
    return [dict(path=str(folder / r['name']), bytes=r['stamp'][2], **r['info']) for r in records]


def recover_publish(runtime, db, job):
    """移动已成功但事务还未回写时，用文件身份确认，不能凭同名冒认。"""
    pending = unseal(job['pending'])
    folder = runtime.output / pending['folder']
    records = pending['records']
    if matches(folder, records):
        db.execute("UPDATE jobs SET status='completed',result=?,pending=NULL,plan=NULL,updated=?,phase='完成' WHERE id=?",
                   (seal(files(folder, records)), time.time(), job['id']))
    else:
        # 不能确认是否交付时保留现场，并避免重试生成第二套文件。
        missing = folder.exists()
        code, message = ('missing_output', '保存时发生中断，同名文件已改变，请手动核对输出目录。') if missing else (
            'interrupted', INTERRUPTED)
        db.execute("UPDATE jobs SET status='interrupted',code=?,message=?,updated=?,phase='已中断' WHERE id=?",
                   (code, message, time.time(), job['id']))


class Stage:
    def __init__(self, store, job_id):
        self.store = store
        self.job_id = job_id
        self.owned = {}
        self.records = []
        self.output = check_local(store.runtime.output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.work = Path(tempfile.mkdtemp(prefix='.work-' + job_id[2:10] + '-', dir=self.output))
        self.ready = self.work / 'ready'
        self.ready.mkdir()

    @contextlib.contextmanager
    def create(self, path):
        with check_local(path).open('xb') as f:
            st = os.fstat(f.fileno())
            self.owned[path] = (st.st_dev, st.st_ino)
            yield f
            f.flush()
            os.fsync(f.fileno())
        if tuple(identity(path)[:2]) != self.owned[path]:
            raise Problem('changed', '暂存文件被替换，已停止。')

    def add(self, path, info):
        stamp = identity(path)
        if path.parent != self.ready or not stamp[2]:
            raise Problem('output', '没有生成完整的文件。')
        self.owned[path] = tuple(stamp[:2])
        self.records.append(dict(name=path.name, stamp=stamp, info=info))

    def publish(self, title):
        if not self.records or not matches(self.ready, self.records):
            raise Problem('changed', '暂存目录有变化，已停止保存。')
        for n in range(1, 1001):
            # 固定前缀防止 Windows 保留设备名。标题由 catalog 清理，不参与临时路径或命令。
            name = '下载 - ' + title[:52].strip(' .') + (f' ({n})' if n > 1 else '')
            folder = check_local(self.output / name)
            if folder.exists():
                continue
            pending = seal(dict(folder=name, records=self.records))
            self.store.update(self.job_id, status='publishing', phase='保存中', pending=pending)
            try:
                # Windows 下 rename 对已存在的文件和文件夹均失败。不要使用 replace。
                os.rename(self.ready, folder)
            except FileExistsError:
                continue
            self.store.update(self.job_id, status='completed', phase='完成', progress=100, plan=None,
                              result=seal(files(folder, self.records)), pending=None)
            return
        raise Problem('conflict', '同名作品过多，请整理下载目录。')

    def close(self):
        # 只清理当前任务亲手创建、且身份未变的文件。外部放入的文件、链接和未知目录一律保留。
        for path, expected in self.owned.items():
            with contextlib.suppress(OSError, Problem):
                if tuple(identity(path)[:2]) == expected:
                    path.unlink()
        for path in (self.ready, self.work):
            with contextlib.suppress(OSError, Problem):
                check_local(path).rmdir()
