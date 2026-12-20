"""只绑定随机回环端口，不读日常软件资料。所有响应均来自内存中的自制素材。"""
import collections
import contextlib
import json
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / 'ffmpeg'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
PUBLIC_SAMPLE = 'https://developer.mozilla.org/shared-assets/videos/flower.mp4'
# 来源及许可见 https://loremfile.dev/hls/ ，只用其 10 秒双档 CC0 样片。
HLS_SAMPLE = 'https://loremfile.dev/hls/multi-bitrate/master.m3u8'


def hls_request(doc):
    assert doc['status'] == 'ready' and doc['independent'], doc.get('code')
    item, = doc['items']
    videos = {o['height']: o for o in item['options'] if o['kind'] == 'video'}
    assert set(videos) == {360, 720} and 9.8 <= item['duration_seconds'] <= 10.3
    assert all(o['has_audio'] for o in videos.values()) and videos[720]['width'] == 1280
    print('真实点播档位', sorted(videos), '秒', item['duration_seconds'])
    return dict(inspection_id=doc['inspection_id'], item_id=item['item_id'],
                option_id=videos[720]['option_id'], confirmed=True)


def check_hls_media(actual):
    assert [s['codec_name'] for s in actual['streams']] == ['h264', 'aac']
    assert (actual['streams'][0]['width'], actual['streams'][0]['height']) == (1280, 720)
    assert 9.8 <= float(actual['format']['duration']) <= 10.3


def reported_path(root, receipt):
    """隔离账户的回执只返回资源管理器可识别的路径变量。"""
    name = Path(receipt['path'])
    assert name.parts[0] == '%USERPROFILE%' and '..' not in name.parts
    path = root / 'user' / name.relative_to('%USERPROFILE%')
    assert root/'user/Downloads/链接解析下载器 AI' in path.resolve(strict=True).parents
    assert receipt['availability'] == 'available' and path.stat().st_size == receipt['bytes']
    return path


def ffmpeg(folder, *args):
    subprocess.run([BIN / 'ffmpeg.exe', '-nostdin', '-hide_banner', '-loglevel', 'error',
                    '-threads', '2', *args], cwd=folder, check=True, stdin=subprocess.DEVNULL,
                   timeout=45, creationflags=NO_WINDOW)


def streams(path):
    data = subprocess.check_output([BIN / 'ffprobe.exe', '-v', 'error', '-show_entries',
                                    'stream=codec_type,codec_name,width,height:format=duration',
                                    '-of', 'json', path], timeout=15, creationflags=NO_WINDOW)
    return json.loads(data)


def make_media(folder):
    folder.mkdir(exist_ok=True)
    for height, name, audio in [(1080, 'high', True), (720, 'low', True), (360, 'silent', False)]:
        sound = ['-f', 'lavfi', '-i', 'sine=frequency=440:duration=2', '-c:a', 'aac'] if audio else []
        ffmpeg(folder, '-f', 'lavfi', '-i', f'testsrc2=size={height*16//9}x{height}:rate=12:duration=2',
               *sound, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-threads', '2',
               '-g', '12', '-movflags', '+faststart', f'{name}.mp4')
    for number, color in enumerate(('orange', 'olive', 'blue'), 1):
        ffmpeg(folder, '-f', 'lavfi', '-i', f'color={color}:size=320x180',
               '-frames:v', '1', '-threads', '1', f'{number}.png')
    ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-f', 'hls', '-hls_time', '1',
           '-hls_playlist_type', 'vod', 'stream.m3u8')
    ffmpeg(folder, '-i', 'low.mp4', '-vn', '-c:a', 'copy', 'sound.m4a')
    ffmpeg(folder, '-i', 'low.mp4', '-an', '-c:v', 'copy', 'picture.mp4')
    ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', 'end.mp4')
    ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-f', 'dash', '-seg_duration', '1', 'video.mpd')
    ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-f', 'hls', '-hls_time', '1',
           '-hls_flags', 'single_file', '-hls_playlist_type', 'vod', 'ranged.m3u8')
    for source, stem in [('sound.m4a', 'sound'), ('picture.mp4', 'picture')]:
        ffmpeg(folder, '-i', source, '-c', 'copy', '-f', 'hls', '-hls_time', '1',
               '-hls_segment_type', 'fmp4', '-hls_fmp4_init_filename', f'init-{stem}.mp4',
               '-hls_playlist_type', 'vod', f'{stem}.m3u8')
    return {'/' + f.name: f.read_bytes() for f in folder.iterdir() if f.is_file()}


VIDEO = ('<video poster="/1.png"><source src="/low.mp4?sig=sample-secret" type="video/mp4">'
         '<source src="/high.mp4" type="video/mp4"></video>')
IMAGES = '<article>' + ''.join(f'<figure><img src="/{i}.png"></figure>' for i in (1, 2, 3)) + '</article>'
PAGES = {
    '/video': '<title>自制风景</title>' + VIDEO,
    '/two': '<title>节目</title>' + VIDEO + '<video title="无声练习" src="/silent.mp4"></video>',
    '/pictures': '<title>颜色</title>' + IMAGES,
    '/player': '<script>const p = {"file":"/low.mp4", "type":"video/mp4"}</script>',
    '/empty': '<title>普通文章</title><p>文字正文</p>',
    '/broken': '<video src="/fake.mp4"></video>',
    '/private': '<video src="http://127.0.0.1:1/secret.mp4"></video>',
    '/unsafe': '<title>../CON:执行命令 https://bad.invalid/a?token=sample-secret</title>' + VIDEO,
    '/locked': '<title>请先登录</title>',
    '/delay': '<video src="/slow.mp4"></video>',
    '/mix': '<video src="/stream.m3u8" poster="/3.png"></video>',
}
MIME = {'.mp4': 'video/mp4', '.m4a': 'audio/mp4', '.png': 'image/png', '.ts': 'video/mp2t',
        '.m3u8': 'application/vnd.apple.mpegurl', '.mpd': 'application/dash+xml'}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        route = urlsplit(self.path).path
        source = self.server
        requested = self.headers.get('Range', '')
        source.requests[(route, bool(requested))] += 1
        if self.headers.get('Cookie') or self.headers.get('Authorization'):
            source.has_credentials = True
        headers = {}
        status = 200
        if not requested and route in source.reject_full:
            status = source.reject_full[route]
            body = b'access denied with sample-secret'
        elif route in source.redirects:
            status = 302
            headers['Location'] = source.redirects[route]
            body = b''
        elif route in source.pages:
            if route == '/locked':
                status = 401
            body = source.pages[route].encode()
        elif route in source.media:
            body = source.media[route]
        else:
            status, body = 404, b''
        if route in source.encodings:
            headers['Content-Encoding'] = source.encodings[route]
        if requested and status == 200:
            match = re.fullmatch(r'bytes=(\d+)-(\d*)', requested)
            if not match or int(match[1]) >= len(body):
                status, body = 416, b''
            else:
                first, last = int(match[1]), min(len(body) - 1, int(match[2] or len(body) - 1))
                headers['Content-Range'] = f'bytes {first}-{last}/{len(body)}'
                if route in source.wrong_range:
                    headers['Content-Range'] = f'bytes {first+1}-{last+1}/{len(body)}'
                body = body[first:last+1]
                status = 206
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Type', MIME.get(Path(route).suffix, 'text/html; charset=utf-8'))
        self.send_header('Content-Length', str(len(body)))
        self.send_header('ETag', f'"{source.version}"')
        self.end_headers()
        if self.command == 'HEAD':
            return
        if route in source.short and not requested:
            body = body[:len(body) // 2]
        try:
            if route == '/slow.mp4' and not requested:
                for i in range(0, len(body), source.packet):
                    self.wfile.write(body[i:i + source.packet])
                    if not i and (pause := source.pause):
                        pause.wait(15)
                    time.sleep(source.delay)
            else:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionError):
            pass


@contextlib.contextmanager
def sample_site(folder):
    media = make_media(folder)
    media['/slow.mp4'] = media['/high.mp4']
    media['/fake.mp4'] = b'<html>Not a movie</html>'
    media['/master.m3u8'] = (b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\nstream.m3u8\n')
    media['/separate.m3u8'] = (b'#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="original",'
                                b'DEFAULT=YES,URI="sound.m3u8"\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,'
                                b'RESOLUTION=1280x720,AUDIO="a"\npicture.m3u8\n')
    media['/unknown-group.m3u8'] = media['/separate.m3u8'].replace(b'AUDIO="a"', b'AUDIO="other"')
    media['/encrypted.m3u8'] = (b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="unused.key"\n#EXTINF:2,\n'
                                 b'stream0.ts\n#EXT-X-ENDLIST\n')
    media['/live.m3u8'] = b'#EXTM3U\n#EXTINF:10,\nstream0.ts\n'
    media['/internal.m3u8'] = (b'#EXTM3U\n#EXTINF:1,\nstream0.ts\n#EXTINF:1,\n'
                                b'http://127.0.0.1:1/internal.ts\n#EXT-X-ENDLIST\n')
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as site:
        site.origin = f'http://127.0.0.1:{site.server_port}'
        site.requests = collections.Counter()
        site.media = media
        site.pages = dict(PAGES)
        site.redirects = {'/share': '/video', '/bad': 'http://127.0.0.1:1/internal'}
        site.has_credentials = False
        site.encodings = {}
        site.wrong_range = set()
        site.short = set()
        site.reject_full = {}
        site.delay = 0.09
        site.packet = 8192
        site.pause = None
        site.version = 1
        thread = threading.Thread(target=site.serve_forever, daemon=True)
        thread.start()
        try:
            yield site
        finally:
            site.shutdown()
            thread.join(3)
