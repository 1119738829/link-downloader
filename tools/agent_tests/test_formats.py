"""在独立的 FFprobe 进程核对实际轨道、编码包、尺寸、图片魔数和后缀。"""
import asyncio
import contextlib
import json
import re
import struct
import subprocess
from types import SimpleNamespace
from unittest import mock

from link_agent import media

from .fixture import BIN, NO_WINDOW, ffmpeg, streams
from .test_mcp import Harness


def audio_packets(path):
    out = subprocess.check_output([BIN / 'ffprobe.exe', '-v', 'error', '-select_streams', 'a:0',
                                   '-show_packets', '-show_data_hash', 'sha256', '-show_entries', 'packet=data_hash',
                                   '-of', 'json', path], creationflags=NO_WINDOW, timeout=12)
    return [pkt['data_hash'] for pkt in json.loads(out)['packets']]


def fat_moov(data, extra, first):
    """把 MP4 的目录（moov）撑大，像很长的视频那样：里面塞一块没用的。first：目录挪到最前面，每一块画面、声音写着的位置跟着改"""
    parts, pos = {}, 0
    while pos < len(data):
        size = int.from_bytes(data[pos:pos+4])
        parts[data[pos+4:pos+8]] = data[pos:pos+size]
        pos += size
    moov = bytearray(struct.pack('>I4sI4s', len(parts[b'moov']) + extra, b'moov', extra, b'free') + bytes(extra-8) + parts.pop(b'moov')[8:])
    if first:
        for m in re.finditer(b'stco', bytes(moov)):
            count, = struct.unpack_from('>I', moov, m.end()+4)
            for at in range(m.end()+8, m.end()+8+4*count, 4):
                struct.pack_into('>I', moov, at, struct.unpack_from('>I', moov, at)[0] + len(moov))
    head = parts.pop(b'ftyp')
    return head + (bytes(moov) if first else b'') + b''.join(parts.values()) + (b'' if first else bytes(moov))


class Formats(Harness):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        folder = cls.base/'samples'
        for ext, codec in [('flac', 'flac'), ('wav', 'pcm_s16le'), ('opus', 'libopus'), ('mp3', 'libmp3lame')]:
            ffmpeg(folder, '-i', 'sound.m4a', '-c:a', codec, f'tone.{ext}')
        ffmpeg(folder, '-i', 'low.mp4', '-vf', 'scale=320:180', '-threads', '2', '-c:v', 'libvpx',
               '-deadline', 'realtime', '-c:a', 'libvorbis', 'motion.webm')
        ffmpeg(folder, '-i', 'low.mp4', '-vf', 'scale=360:640,setsar=1', '-threads', '2', '-c:v', 'libx264',
               '-c:a', 'copy', '-movflags', '+faststart', 'vertical.mp4')
        # 声音比画面短一截的视频，网上不少见
        for name, how in [('brief.mp4', ('libx264', 'aac')), ('brief.webm', ('libvpx', 'libvorbis'))]:
            ffmpeg(folder, '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=12:duration=6', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=4',
                   '-c:v', how[0], '-pix_fmt', 'yuv420p', '-deadline', 'realtime', '-c:a', how[1], '-threads', '2', name)
        # 加了密的 MP4：编码、长宽、有几秒照样写在开头，画面和声音没有密钥解不开
        for name, flags in [('locked.mp4', '+faststart'), ('locked-end.mp4', '0')]:
            ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-encryption_scheme', 'cenc-aes-ctr', '-encryption_key', '1' * 32, '-encryption_kid', '2' * 32, '-movflags', flags, name)
        # 没有加密，只是标题里碰巧有这几个字
        ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-metadata', 'title=stsd' + '.' * 12 + 'encv', '-movflags', '+faststart', 'named.mp4')
        # 半个钟头的视频，目录（moov）有两兆，写在最前面、最后面的都有。这里只把目录撑大，不真的做那么长
        ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-movflags', '0', 'plain.mp4')
        for name, size, first in [('long.mp4', 2, True), ('long-end.mp4', 2, False), ('film.mp4', 5, True), ('film-end.mp4', 5, False)]:
            cls.site.media['/' + name] = fat_moov((folder/'plain.mp4').read_bytes(), size << 20, first)
        # 一个多小时的，有八档，一档的目录就有五兆
        for name in ('film', 'film-end'):
            cls.site.pages['/' + name] = ('<title>长片</title><video poster="/1.png">' + ''.join(f'<source src="/{name}.mp4?{i}">' for i in range(8)) + '</video>')
        for ext in ('jpg', 'webp', 'gif', 'avif'):
            ffmpeg(folder, '-i', '1.png', '-frames:v', '1', '-threads', '2', 'still.' + ext)
            cls.site.media['/file-' + ext + '.png'] = (folder/('still.' + ext)).read_bytes()
        ffmpeg(folder, '-f', 'lavfi', '-i', 'testsrc2=size=320x180', '-frames:v', '1', '-threads', '1', 'photo.jpg')
        payload = (folder/'photo.jpg').read_bytes()
        cls.site.media['/cut.jpg'] = payload[:len(payload)//2]
        for path in folder.iterdir():
            if path.name.startswith(('tone.', 'motion.', 'vertical.', 'brief.', 'locked', 'named.')):
                cls.site.media['/' + path.name] = path.read_bytes()

    async def test_copy_original_audio_packets(self):
        async with self.client() as client:
            for source, ext, codec in [
                    ('low.mp4', '.m4a', 'aac'), ('motion.webm', '.ogg', 'vorbis'),
                    ('tone.flac', '.flac', 'flac'), ('tone.opus', '.opus', 'opus'),
                    ('tone.mp3', '.mp3', 'mp3'), ('tone.wav', '.wav', 'pcm_s16le')]:
                with self.subTest(source=source):
                    doc = await self.inspect(client, '/' + source)
                    option = next(o for o in doc['items'][0]['options'] if o['kind'] == 'audio')
                    self.assertEqual(option.get('output_format'), ext[1:])
                    self.assertEqual(option.get('audio_codec'), codec)
                    if codec == 'mp3':
                        self.assertEqual(len(doc['items'][0]['options']), 1)
                        self.assertIn('不重新编码', option['label'])
                    else:
                        mp3 = next(o for o in doc['items'][0]['options'] if o['kind'] == 'mp3')
                        self.assertEqual(mp3['output_format'], 'mp3')
                    self.assertFalse(any('暂不支持提取' in o['label'] for o in doc['items'][0]['options']))
                    job = await self.call(client, 'start_download', **self.choice(doc, 'audio'))
                    path, = await self.finished(client, job)
                    self.assertEqual(path.suffix, ext)
                    self.assertEqual([t['codec_name'] for t in streams(path)['streams']], [codec])
                    original = await asyncio.to_thread(audio_packets, self.base/'samples'/source)
                    self.assertTrue(original)
                    self.assertEqual(await asyncio.to_thread(audio_packets, path), original)

    async def test_sound_shorter_than_the_picture(self):
        """只要声音的时候和声音自己比长短，不和画面比：原来这种视频的「原音轨」「MP3」每次都失败"""
        async with self.client() as client:
            for source in ('brief.mp4', 'brief.webm'):
                doc = await self.inspect(client, '/' + source)
                for kind in ('audio', 'mp3', 'video'):
                    with self.subTest(source=source, kind=kind):
                        path, = await self.finished(client, await self.call(client, 'start_download', **self.choice(doc, kind)))
                        self.assertAlmostEqual(float(streams(path)['format']['duration']), 6 if kind == 'video' else 4, delta=.3)

    def test_cut_short_is_still_noticed(self):
        """处理到一半断了的成品不能交出去"""
        folder = self.base / 'samples'
        for source in ('brief.mp4', 'brief.webm', 'low.mp4'):
            meta = media.probe(self.runtime, folder / source)
            for kind in ('audio', 'mp3', 'video'):
                ready = self.root / f'{source}-{kind}'
                ready.mkdir()
                stage = SimpleNamespace(ready=ready, create=lambda path: contextlib.nullcontext())
                option = dict(kind=kind, has_audio=True, width=meta['width'], height=meta['height'])

                def run(cmd, *, render_path, **_):
                    subprocess.run([*cmd, '-t', '1', render_path], check=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
                with self.subTest(source=source, kind=kind), mock.patch.object(media.ffmpeg_runner, 'run_ffmpeg', run), \
                        self.assertRaises(media.Problem) as caught:
                    media.render(self.runtime, [folder / source], stage, option, None, None)
                self.assertEqual(caught.exception.code, 'incomplete')

    async def test_webm_and_vertical(self):
        async with self.client() as client:
            for name, ext, codecs, dims in [
                    ('motion.webm', '.mkv', ['vp8', 'vorbis'], (320, 180)),
                    ('vertical.mp4', '.mp4', ['h264', 'aac'], (360, 640))]:
                with self.subTest(source=name):
                    doc = await self.inspect(client, '/' + name)
                    option, = [o for o in doc['items'][0]['options'] if o['kind'] == 'video']
                    self.assertEqual(option['quality'], min(dims))
                    self.assertEqual(option.get('output_format'), ext[1:])
                    self.assertIn(f'{dims[0]}×{dims[1]}', option['label'])
                    job = await self.call(client, 'start_download', **self.choice(doc))
                    path, = await self.finished(client, job)
                    actual = streams(path)['streams']
                    self.assertEqual((actual[0]['width'], actual[0]['height']), dims)
                    self.assertEqual([t['codec_name'] for t in actual], codecs)
                    self.assertEqual(path.suffix, ext)

    async def test_original_image_bytes(self):
        async with self.client() as client:
            for ext in ('jpg', 'webp', 'gif', 'avif'):
                with self.subTest(ext=ext):
                    route = '/file-' + ext + '.png'
                    doc = await self.inspect(client, route)
                    job = await self.call(client, 'start_download', **self.choice(doc, 'gallery'), images=[1])
                    job = await self.wait_job(client, job)
                    self.assertNotIn('fps', job['files'][0])
                    if ext != 'gif':
                        self.assertNotIn('duration', job['files'][0])
                    image, = await self.finished(client, job)
                    self.assertEqual(image.suffix, '.' + ext)
                    self.assertEqual(image.read_bytes(), self.site.media[route])

    async def test_long_video_with_a_long_directory(self):
        async with self.client() as client:
            for name in ('/long.mp4', '/long-end.mp4'):
                with self.subTest(name=name):
                    doc = await self.inspect(client, name)
                    self.assertEqual({o['kind'] for o in doc['items'][0]['options']}, {'video', 'audio', 'mp3'})
                    path, = await self.finished(client, await self.call(client, 'start_download', **self.choice(doc)))
                    self.assertEqual([t['codec_name'] for t in streams(path)['streams']], ['h264', 'aac'])

    async def test_long_video_leaves_room_for_the_rest(self):
        """一次给好几条链接，前面有一条特别长：它自己的封面还在，后面的也照样列得出来"""
        async with self.client() as client:
            for name in ('/film', '/film-end'):
                with self.subTest(name=name):
                    doc = await self.call(client, 'inspect_media', text='\n'.join(self.site.origin + route for route in (name, '/low.mp4', name + '?2', '/video')))
                    self.assertEqual((doc['status'], doc.get('link_errors')), ('ready', None), doc)
                    self.assertEqual([item['link_index'] for item in doc['items']], [1, 2, 3, 4])
                    for item in doc['items']:
                        self.assertLessEqual({'video', 'audio', 'mp3'}, {o['kind'] for o in item['options']})
                    self.assertEqual([item['cover_available'] for item in doc['items']], [True, False, True, True])

    async def test_encrypted_video(self):
        """画面、声音加了密的 MP4，ffprobe 照样认得出编码和长宽：不能列出来，下下来放不了"""
        codecs = subprocess.check_output([BIN / 'ffprobe.exe', '-v', 'quiet', '-show_entries', 'stream=codec_name', '-of', 'csv=p=0',
                                          self.base/'samples/locked.mp4'], creationflags=NO_WINDOW, timeout=12, text=True)
        self.assertEqual(codecs.split(), ['h264', 'aac'])
        async with self.client() as client:
            for name in ('locked.mp4', 'locked-end.mp4'):
                doc = await self.call(client, 'inspect_media', text=self.site.origin + '/' + name)
                self.assertEqual((doc['status'], doc.get('code')), ('error', 'protected'), doc)
            self.assertIn(b'stsd............encv', self.site.media['/named.mp4'])
            self.assertEqual(len((await self.inspect(client, '/named.mp4'))['items'][0]['options']), 3)

    async def test_corrupt_image_with_plausible_header(self):
        async with self.client() as client:
            # 服务器对截断的 JPEG 给出了与实际传输相符的 Content-Length，FFprobe 也能读到宽高。
            doc = await self.inspect(client, '/cut.jpg')
            job = await self.call(client, 'start_download', **self.choice(doc, 'gallery'), images=[1])
            outcome = await self.wait_job(client, job)
            self.assertEqual(outcome['status'], 'failed')
            self.assertEqual(outcome['code'], 'image')
            self.assertFalse(list((self.root/'files').glob('**/*')))
