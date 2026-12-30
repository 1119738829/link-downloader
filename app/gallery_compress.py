"""Windows 图集：平台没给压缩图时，在临时目录中尝试缩小原图。"""
import os
import tempfile
import threading

from . import core, fastdl
from .core.gallery import _put, sniff_ext


# 多张图片可以并行下载，解码大图则一次一张，避免几个图集一起占满内存。
_encode = threading.Lock()
_LONG_SIDE = 1600


def _static_format(source, size):
    """Qt 不一定识别 APNG、动态 WebP 等容器的动画，不能只凭读出来的第一帧判断。"""
    if not 0 < size <= 32 << 20:
        return ''
    with open(source, 'rb') as stream:
        head = stream.read(32)
        fmt = sniff_ext(head)
        if fmt == 'jpg':
            stream.seek(-2, os.SEEK_END)
            return fmt if stream.read() == b'\xff\xd9' else ''  # 末尾另有实况视频等数据，保留原文件
        if fmt == 'webp' and int.from_bytes(head[4:8], 'little') + 8 == size:
            if head[12:16] == b'VP8X' and (len(head) < 21 or head[20] & 0x0a):
                return ''  # 动画、方向不明的 EXIF
            return fmt
        if fmt == 'png':
            stream.seek(8)
            pixels = False
            # eXIf 也可以在最后一段像素之后。读到文件末尾再判定能否安全转码。
            for _ in range(4096):
                chunk = stream.read(8)
                if len(chunk) != 8 or chunk[4:] in (b'acTL', b'eXIf'):
                    return ''
                length = int.from_bytes(chunk[:4], 'big')
                end = stream.tell() + length + 4
                if end > size:
                    return ''
                if chunk[4:] == b'IDAT':
                    pixels = True
                if chunk[4:] == b'IEND':
                    return fmt if pixels and not length and end == size else ''
                stream.seek(end)
    return ''


def _smaller(source, size, dest):
    from PySide6.QtCore import Qt, QSize
    from PySide6.QtGui import QImageReader, QImageWriter

    fmt = _static_format(source, size)
    if not fmt:
        return False
    reader = QImageReader(source, fmt.encode())
    reader.setAutoTransform(True)  # 先按 EXIF 摆正，再去掉元数据
    dims = reader.size()
    if dims.isEmpty() or dims.width() * dims.height() > 24_000_000 or reader.imageCount() > 1:
        return False
    if max(dims.width(), dims.height()) > _LONG_SIDE:
        scaled = dims.scaled(QSize(_LONG_SIDE, _LONG_SIDE), Qt.KeepAspectRatio)
        if scaled.isEmpty():
            return False
        reader.setScaledSize(scaled)
    image = reader.read()
    if image.isNull() or image.depth() > 32:
        return False
    writer = QImageWriter(dest, b'webp')
    writer.setQuality(82)
    return writer.write(image) and 0 < os.path.getsize(dest) < size


def join_photo(image, video, dest, folder, stopped):
    """Windows 用标准 JPEG 动态照片。只转换合成用的副本，原图始终保留原始字节。"""
    from . import motion_photo
    if stopped():
        raise core._Stopped()
    fmt = _static_format(image, os.path.getsize(image))
    if not fmt:
        raise ValueError('需要静态图片')
    if fmt != 'jpg':
        from PySide6.QtGui import QImageReader, QImageWriter
        with _encode:
            reader = QImageReader(image)
            try:
                reader.setAutoTransform(True)
                size = reader.size()
                if size.isEmpty() or size.width() * size.height() > 24_000_000 or reader.imageCount() > 1:
                    raise ValueError('不能转换为 JPEG')
                frame = reader.read()
            finally:
                del reader
            image = os.path.join(folder, 'cover.jpg')
            writer = QImageWriter(image, b'jpeg')
            try:
                writer.setQuality(95)
                if frame.isNull() or not writer.write(frame):
                    raise ValueError('无法写入 JPEG')
            finally:
                del writer

    def remux(src, out):
        from .config import ffmpeg_executable
        from .ffmpeg_runner import run_ffmpeg
        run_ffmpeg([ffmpeg_executable(), '-nostdin', '-v', 'error', '-n', '-xerror', '-abort_on', 'empty_output_stream',
                    '-protocol_whitelist', 'file', '-f', 'mov', '-i', src, '-map', '0:v:0', '-map', '0:a:0?',
                    '-c', 'copy', '-movflags', '+faststart', out], should_stop=stopped)
        return True

    with motion_photo.mp4_source(video, remux) as mp4:
        motion_photo.join(image, mp4, dest, stopped=stopped)


def fetch_smaller(ydl, job, original, path, on_bytes, stopped, retry_expired):
    """平台压缩图过期时先刷新，实在拿不到再本机压缩。返回下载字节数、实际路径、是否保留了原图。"""
    if job[1][0] != original[1][0]:
        try:
            size, final = core.fetch_file(ydl, job[1], job[2], path, on_bytes, stopped)
            return size, final, False
        except (core._Stopped, fastdl.Cancelled, PermissionError):
            raise
        except Exception as exc:
            if retry_expired and retry_expired.search(str(exc)):
                raise
            if stopped():
                raise core._Stopped() from None
    # 原图和压缩图都不直接写进续传能认到的位置。只发布较小的一个，返回传输字节数和实际路径。
    _index, urls, headers, ext, _live = original
    with tempfile.TemporaryDirectory(dir=os.path.dirname(path), prefix='.vd-picture-', ignore_cleanup_errors=True) as tmp:
        incoming = os.path.join(tmp, 'source.' + (ext if ext in core.IMAGE_EXTS else 'jpg'))
        size, source = core.fetch_file(ydl, urls, headers, incoming, on_bytes, stopped)
        small = os.path.join(tmp, 'smaller.webp')
        with _encode:
            if stopped():
                raise core._Stopped()
            try:
                if _smaller(source, size, small):
                    source = small
            except (ImportError, MemoryError, OSError, RuntimeError, ValueError):
                pass  # 无可用编码器、图片格式不支持或存不下另一份：保留已下载好的原图
        if stopped():
            raise core._Stopped()
        dest = os.path.splitext(path)[0] + os.path.splitext(source)[1]
        _put(source, dest, stopped)
        return size, dest, source != small
