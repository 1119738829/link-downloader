"""从用户选择的实况照片拆出原始视频。只读源文件，输出由两端在临时位置创建。"""
import os
import struct
import tempfile
import zipfile
import zlib
from contextlib import contextmanager

_MAX_SOURCE = 512 << 20
_MAX_VIDEO = 256 << 20
_NO_VIDEO = '没有找到实况视频，请选择保留了动态内容的原始照片'
_INVALID = '实况视频不完整或格式不支持'


def _at(f, offset, length):
    f.seek(offset)
    return f.read(length)


def _boxes(f, start, stop):
    """只读每层的盒子头，跳过视频数据。所有偏移都限制在当前容器内。"""
    for _ in range(8192):
        if start + 8 > stop:
            return
        size, kind = struct.unpack('>I4s', _at(f, start, 8))
        header = 8
        if size == 1:
            if start + 16 > stop:
                return
            header, size = 16, int.from_bytes(f.read(8), 'big')
        elif not size:
            size = stop - start
        if size < header or size > stop - start:
            return
        yield kind, start + header, start + size
        start += size


def _has_picture_track(f, start, stop):
    for kind, a, b in _boxes(f, start, stop):
        if kind != b'trak':
            continue
        for part, c, d in _boxes(f, a, b):
            if part == b'mdia' and any(key == b'hdlr' and end - pos >= 12 and _at(f, pos + 8, 4) == b'vide'
                                       for key, pos, end in _boxes(f, c, d)):
                return True
    return False


def _clip(f, start, stop):
    """排除 JPEG 预览、纯音轨和截断的片段。不要把三星、华为等在视频后加的尾标写入成品。"""
    video = data = False
    ext, end = '', start
    for kind, a, b in _boxes(f, start, stop):
        if end == start:
            if kind != b'ftyp' or b - a < 8:
                return None
            ext = 'mov' if _at(f, a, 4) == b'qt  ' else 'mp4'
        elif kind == b'moov':
            video = _has_picture_track(f, a, b)
        elif kind == b'mdat':
            data = data or b > a
        elif kind not in (b'wide', b'free', b'skip', b'uuid', b'meta', b'moof', b'sidx', b'mfra', b'styp',
                          b'pdin', b'emsg', b'prft', b'lpex'):
            break
        end = b
    if video and data:
        return start, end, ext
    return None


def has_video_track(file, size):
    """MP4 / MOV 实况片段必须同时有视频轨与媒体数据，不能只靠后缀或 ftyp 判断。"""
    return _clip(file, 0, size) is not None


def _photo(f, size):
    head = _at(f, 0, 16)
    if head.startswith(b'\xff\xd8\xff'):
        # JPEG 可能包含缩略图、增益图和厂商标记。找照片结束之后真正的 MP4，不依赖文件名或 XMP 版本。
        offset, tail, attempts = 0, b'', 0
        seen_end = False
        while offset < size:
            chunk = _at(f, offset, min(1 << 20, size - offset))
            if not chunk:
                break
            block = tail + chunk
            first = 0 if seen_end else block.find(b'\xff\xd9')
            if first >= 0:
                seen_end = True
                where = block.find(b'ftyp', max(4, first))
                while where >= 0:
                    attempts += 1
                    if attempts > 32:
                        raise ValueError(_INVALID)
                    video = _clip(f, offset - len(tail) + where - 4, size)
                    if video:
                        return video
                    where = block.find(b'ftyp', where + 4)
            offset += len(chunk)
            tail = block[-7:]
    elif head[4:8] == b'ftyp' and head[8:12] in (b'heic', b'heix', b'hevc', b'mif1', b'msf1', b'avif'):
        # HEIC / AVIF 实况照片用 mpvd 包裹一段自包含的视频。
        for kind, a, b in _boxes(f, 0, size):
            if kind == b'mpvd':
                clip = _clip(f, a, b)
                if clip:
                    return clip
    raise ValueError(_NO_VIDEO)


def _copy(f, dest, count):
    while count:
        chunk = f.read(min(count, 512 * 1024))
        if not chunk:
            raise ValueError(_INVALID)
        if dest.write(chunk) != len(chunk):
            raise OSError('实况视频没有完整写入')
        count -= len(chunk)


def _check_directory(file, size):
    # ZipFile 在打开时会一次读入整个目录。实况小包无需分卷和 ZIP64，先限制大小和记录数。
    tail = _at(file, max(0, size - 65577), min(size, 65577))
    pos = tail.rfind(b'PK\x05\x06')
    if pos < 0 or pos + 22 > len(tail) or (pos >= 20 and tail[pos - 20:pos - 16] == b'PK\x06\x07'):
        raise ValueError(_INVALID)
    disk, start, entries, total, length, offset, comment = struct.unpack_from('<4H2IH', tail, pos + 4)
    if (disk or start or not 1 <= entries == total <= 32 or length > 512 * 1024
            or pos + 22 + comment != len(tail) or offset + length != size - comment - 22):
        raise ValueError(_INVALID)


@contextmanager
def _source(file, size):
    if _at(file, 0, 4) != b'PK\x03\x04':
        yield file, _photo(file, size)
        return
    # LIVP 只读取一段 MOV / MP4，不展开压缩包中的路径，也不按内部文件名写入。
    _check_directory(file, size)
    try:
        with zipfile.ZipFile(file) as bundle, tempfile.TemporaryFile() as movie:
            clips = [entry for entry in bundle.infolist() if entry.filename.lower().endswith(('.mp4', '.mov'))]
            if len(clips) != 1 or len(bundle.infolist()) > 32:
                raise ValueError('请选择只包含一段视频的实况照片')
            entry = clips[0]
            if entry.file_size > _MAX_VIDEO or entry.flag_bits & 1:
                raise ValueError('实况视频超过 256 MB 或压缩包已加密')
            if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError(_INVALID)
            with bundle.open(entry) as src:
                _copy(src, movie, entry.file_size)
            clip = _clip(movie, 0, entry.file_size)
            if not clip:
                raise ValueError(_INVALID)
            yield movie, clip
    except (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error, struct.error) as e:
        raise ValueError('打不开这份实况照片，请重新选择原文件') from e


def extract(source, destination):
    """从本地文件向空的二进制输出流写入视频，返回实际扩展名，不转码。"""
    with open(source, 'rb') as file:
        size = os.fstat(file.fileno()).st_size
        if size > _MAX_SOURCE:
            raise ValueError('单张实况照片不能超过 512 MB')
        with _source(file, size) as (movie, (start, end, ext)):
            if end - start > _MAX_VIDEO:
                raise ValueError('单段实况视频不能超过 256 MB')
            movie.seek(start)
            _copy(movie, destination, end - start)
            return ext
