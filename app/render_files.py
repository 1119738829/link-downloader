"""电脑版转码时的工作目录和成品。Windows 同盘改名会保留临时文件的权限。"""
import os
import shutil
import tempfile
import uuid


def work_dir(dst, prefix):
    folder = os.path.dirname(os.path.abspath(dst))
    path = os.path.join(folder, prefix + uuid.uuid4().hex)
    try:
        os.makedirs(path)  # 不用 0700，和下载目录里的普通文件夹一样继承权限
        return path
    except OSError:
        return tempfile.mkdtemp(prefix='vd_fallback_')


def publish(src, dst):
    folder = os.path.dirname(os.path.abspath(dst))
    if not os.path.basename(os.path.dirname(src)).startswith('vd_fallback_'):
        os.replace(src, dst)
        return
    # 退回系统临时目录时，先在目标目录新建文件，哪怕同盘也不能直接改名。
    tmp = os.path.join(folder, uuid.uuid4().hex + '.tmp')
    with open(src, 'rb') as incoming:
        output = open(tmp, 'xb')
        try:
            with output:
                shutil.copyfileobj(incoming, output)
            os.replace(tmp, dst)
        except BaseException:
            os.remove(tmp)
            raise
