"""以隔离用户目录验收便携包。默认不联网，--public 使用 MDN 样本，--hls 使用 CC0 分片。"""
import argparse
import asyncio
import contextlib
import hashlib
import json
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import Client, StdioServerParameters

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from link_agent.launcher import ACTIONS, LOGIN_ACTIONS
from link_agent.runtime import STATE_DIR, check_local
from link_agent.workspace import PROJECT
from tools.agent_tests.clients import TOOLS, isolated_env, wait_for_exit
from tools.agent_tests.fixture import (HLS_SAMPLE, NO_WINDOW, PUBLIC_SAMPLE, ROOT, check_hls_media,
                                       hls_request, reported_path, streams)

PAGE = 'https://interactive-examples.mdn.mozilla.net/pages/tabbed/video.html'
MDN = 'https://developer.mozilla.org/shared-assets/'


def verify_package(folder, copy=None):
    """只复制清单所列的构建文件，排除接入后可能产生的配置、记录和用户文件。"""
    entries = (folder/'文件校验.sha256').read_text('utf-8').splitlines()
    if not entries:
        raise ValueError('没有构建文件。')
    for line in entries:
        digest, name = line.split('  ', 1)
        source = check_local(folder/name)
        if folder not in source.parents:
            raise ValueError('构建清单指向目录之外。')
        with source.open('rb') as f:
            assert hashlib.file_digest(f, 'sha256').hexdigest() == digest
        if copy:
            dest = check_local(copy/name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
    for name in {**ACTIONS, **LOGIN_ACTIONS}:
        with (folder/(name+'.exe')).open('rb') as f:
            f.seek(60)
            pe = struct.unpack('<I', f.read(4))[0]
            f.seek(pe)
            assert f.read(4) == b'PE\0\0'
            f.seek(pe + 24 + 68)
            assert struct.unpack('<H', f.read(2))[0] == 2
    print('文件哈希和无窗口子系统核对通过', len(entries))


def check_login_controls(package, root, env):
    """只测隔离用户目录和合成文件。程序不接收口令参数，标准输出和状态文件都不能带原值。"""
    from app import secure_store
    from link_agent.local_login import site_login, state_path
    from link_agent.runtime import Runtime
    from tools.agent_tests.test_local_login import BILI, TOKEN, X, YOUTUBE

    share, load, status, off = LOGIN_ACTIONS.keys()
    desktop = root / 'roaming' / 'VideoDownloader'
    desktop.mkdir(exist_ok=True)
    app = desktop / 'bilibili.bin'
    encrypted = secure_store.protect(BILI)
    app.write_bytes(encrypted)
    source = root / '独立文件.txt'
    source.write_bytes(YOUTUBE)
    other = root / '第二个网站.txt'
    other.write_bytes(X)
    rt = Runtime(root/'local'/STATE_DIR, root/'untouched', ())

    def run(name, *args, expect=0):
        result = subprocess.run([package/(name + '.exe'), *args], cwd=package, env=env, input=b'',
                                capture_output=True, creationflags=NO_WINDOW, timeout=24)
        assert result.returncode == expect, (name, result.returncode)
        msg = (package / '登录状态.txt').read_bytes()
        assert not result.stderr
        assert all(s not in result.stdout + msg for s in
                   (TOKEN.encode(), str(source).encode(), str(other).encode(), b'SAPISID', b'auth_token'))
        return json.loads(result.stdout)
    assert not site_login(rt, '哔哩哔哩')
    assert run(share)['status'] == 'login-share'
    assert site_login(rt, '哔哩哔哩')[0].value == TOKEN
    assert run(load, source, other)['status'] == 'login-import'
    assert site_login(rt, 'YouTube')[0].value == TOKEN
    assert site_login(rt, 'X')[0].value == TOKEN
    summary = run(status)['message']
    assert 'YouTube' in summary and 'X' in summary
    assert source.read_bytes() == YOUTUBE and TOKEN.encode() not in state_path(rt).read_bytes()
    bad = root/'错误格式.txt'
    bad.write_bytes(b'invalid')
    prior = state_path(rt).read_bytes()
    assert run(load, source, bad, expect=1)['status'] == 'error'
    assert state_path(rt).read_bytes() == prior
    assert site_login(rt, 'YouTube')[0].value == TOKEN
    assert run(off)['status'] == 'login-off'
    assert not state_path(rt).exists() and not site_login(rt, '哔哩哔哩')
    assert app.read_bytes() == encrypted and source.read_bytes() == YOUTUBE and other.read_bytes() == X
    assert not (package/PROJECT).exists()
    print('独立登录入口、加密、只读复用、错误文件保护和停用通过')


async def call(client, tool, **args):
    reply = await client.call_tool(tool, args)
    doc = reply.structured_content
    assert isinstance(doc, dict), '协议没有结构化结果'
    print(tool, doc.get('status'), doc.get('code', ''))
    return doc


async def complete(client, job, root):
    async with asyncio.timeout(75):
        while job['status'] in ('queued', 'running', 'processing', 'publishing', 'canceling'):
            job = await call(client, 'get_status', job_id=job['job_id'], wait_seconds=4)
    assert job['status'] == 'completed', job.get('message')
    info, = job['files']
    path = reported_path(root, info)
    actual = streams(path)
    print(path.name, path.stat().st_size, [track['codec_name'] for track in actual['streams']])
    return actual


async def public_sample(client, root):
    doc = await call(client, 'inspect_media', text='公开教学网页 ' + PAGE)
    assert doc['status'] == 'ready', doc.get('message')
    found = [(item, choice) for item in doc['items'] for choice in item['options']
             if choice['kind'] == 'video' and choice.get('video_codec') == 'h264']
    assert found, '公开示例网页没有返回预期视频'
    item, choice = found[0]
    assert (choice['width'], choice['height']) == (960, 540)
    selection = dict(inspection_id=doc['inspection_id'], item_id=item['item_id'],
                     option_id=choice['option_id'], confirmed=True)
    job = await call(client, 'start_download', **selection)
    assert job.get('execution') == 'independent' or job['status'] == 'completed'
    actual = await complete(client, job, root)
    assert [s['codec_name'] for s in actual['streams']] == ['h264', 'aac']
    assert actual['streams'][0]['height'] == 540
    assert 4.9 <= float(actual['format']['duration']) <= 5.2
    assert (await call(client, 'start_download', **selection))['job_id'] == job['job_id']
    doc = await call(client, 'inspect_media', text=PUBLIC_SAMPLE)
    item, = doc['items']
    choice = next(o for o in item['options'] if o['kind'] == 'mp3')
    audio = await call(client, 'start_download', inspection_id=doc['inspection_id'],
                       item_id=item['item_id'], option_id=choice['option_id'], confirmed=True)
    assert [s['codec_name'] for s in (await complete(client, audio, root))['streams']] == ['mp3']
    for name, kind in [('videos/flower.webm', 'video'), ('audio/t-rex-roar.mp3', 'audio'),
                       ('images/examples/flowers.jpg', 'gallery')]:
        doc = await call(client, 'inspect_media', text=MDN + name)
        assert doc['status'] == 'ready', doc.get('code')
        item, = doc['items']
        option, = [o for o in item['options'] if o['kind'] == kind]
        params = dict(inspection_id=doc['inspection_id'], item_id=item['item_id'],
                      option_id=option['option_id'], confirmed=True)
        if kind == 'gallery':
            assert item['image_count'] == 1
            params['images'] = [1]
        elif kind == 'audio':
            assert len(item['options']) == 1
            assert option['output_format'] == 'mp3' and option['audio_codec'] == 'mp3'
        else:
            assert option['width'] == 960 and option['height'] == 540
            assert option['output_format'] == 'mkv' and option['audio_codec'] == 'vorbis'
        download = await call(client, 'start_download', **params)
        result = await complete(client, download, root)
        codecs = [t['codec_name'] for t in result['streams']]
        if kind == 'gallery':
            assert codecs == ['mjpeg']
        if kind == 'audio':
            assert codecs == ['mp3'] and 1.9 < float(result['format']['duration']) < 2.2
        if kind == 'video':
            assert codecs == [option['video_codec'], 'vorbis'] and result['streams'][0]['height'] == 540
    return job['job_id']


async def hls_sample(client, root):
    request = hls_request(await call(client, 'inspect_media', text=HLS_SAMPLE))
    job = await call(client, 'start_download', **request)
    check_hls_media(await complete(client, job, root))
    return job['job_id']


async def check_simultaneous_start(package, root):
    """两个 SDK 模式同时第一次开库，不提交任何下载，也不触碰日常账户。"""
    with tempfile.TemporaryDirectory(prefix='双端-', dir=root) as directory:
        folder = Path(directory)
        params = StdioServerParameters(command=str(package/'1-开始使用.exe'), args=['serve'],
                                       cwd=folder, env=isolated_env(folder))
        ready = asyncio.Barrier(2)

        async def connect(mode):
            async with Client(params, mode=mode, read_timeout_seconds=20) as client:
                assert {t.name for t in (await client.list_tools()).tools} == TOOLS
                await ready.wait()
                for _ in range(3):
                    data = (await client.call_tool('recent_downloads', {})).structured_content
                    assert data['status'] == 'ok' and not data['jobs'] and not data['independent']

        async with asyncio.timeout(35), asyncio.TaskGroup() as group:
            for mode in ('auto', 'legacy'):
                group.create_task(connect(mode))
        db = folder/'local'/STATE_DIR/'agent.db'
        assert db.is_file()
        with contextlib.closing(sqlite3.connect(db)) as conn:
            assert conn.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
            assert conn.execute('SELECT count(*) FROM jobs').fetchone()[0] == 0


async def check_simultaneous_launcher(package, root):
    """让独立启动器和首次 MCP 会话同时接触全新的本地资料目录。"""
    with tempfile.TemporaryDirectory(prefix='双入口-', dir=root) as directory:
        folder = Path(directory)
        env = isolated_env(folder)
        exe = package/'1-开始使用.exe'
        params = StdioServerParameters(command=str(exe), args=['serve'], cwd=folder, env=env)
        opened = asyncio.Event()

        async def run(action):
            proc = await asyncio.to_thread(subprocess.run, [exe, action], env=env, cwd=package, input=b'',
                                           capture_output=True, timeout=35, creationflags=NO_WINDOW)
            reply = json.loads(proc.stdout or b'{}')
            assert not proc.returncode and not proc.stderr, reply.get('code')
            return reply['status']

        async def launch():
            assert await run('start') == 'independent'
            opened.set()

        async def discover():
            async with Client(params, read_timeout_seconds=20) as client:
                assert {t.name for t in (await client.list_tools()).tools} == TOOLS
                await opened.wait()
                doc = (await client.call_tool('recent_downloads', {})).structured_content
                assert doc['independent'] and not doc['jobs']

        try:
            async with asyncio.timeout(50), asyncio.TaskGroup() as group:
                group.create_task(launch())
                group.create_task(discover())
        finally:
            state = await run('stop')
            await wait_for_exit(folder/'local'/STATE_DIR/'agent.db')
            assert state == 'stopping'


async def test(folder, root, public, hls=False, pairs=0, launches=0):
    package = root / '中文 便携助手'
    verify_package(folder, package)
    for _ in range(pairs):
        await check_simultaneous_start(package, root)
    if pairs:
        print('并发首次连接', pairs, '对，空队列和数据库完整性通过')
    env = isolated_env(root)

    def run(name, *args, error=None):
        # 双击使用的入口不注入任何管道，只有 prepare 的自动化检查捕获标准流。
        pipes = dict(input=b'', capture_output=True) if args else {}
        result = subprocess.run([package/(name+'.exe'), *args], cwd=package, env=env, close_fds=True,
                                creationflags=NO_WINDOW, timeout=24, **pipes)
        print(name, args or '不重定向标准流', result.returncode)
        if error:
            assert result.returncode == 1 and json.loads(result.stdout)['code'] == error
            assert not result.stderr
        else:
            assert not result.returncode
        message = (package/'助手状态.txt').read_text('utf-8-sig')
        if not args:
            expected = {main: '独立后台正在运行', stop: '已通知独立后台', remove: '已撤下专用接入'}
            assert expected[name] in message

    main, stop, remove = ACTIONS.keys()
    workspace = package / PROJECT
    login_root = root / '临时登录用户'
    login_root.mkdir()
    check_login_controls(package, login_root, isolated_env(login_root))
    # 损坏测试仅针对清单复制出来的临时包。在执行受损组件之前必须能拒绝启动。
    component, = (package/'_internal/ffmpeg').glob('swscale-*.dll')
    backup = component.read_bytes()
    with component.open('r+b') as f:
        f.write(bytes([backup[0] ^ 1]))
    try:
        run(main, 'prepare', error='media_tools')
        assert '媒体组件' in (package/'助手状态.txt').read_text('utf-8-sig')
        assert not workspace.exists()
    finally:
        component.write_bytes(backup)
    script = package/'_internal/yt_dlp_ejs/yt/solver/core.min.js'
    backup = script.read_bytes()
    try:
        script.write_bytes(b'invalid')
        run(main, 'prepare', error='youtube_runtime')
        assert not workspace.exists()
    finally:
        script.write_bytes(backup)
    run(main, 'prepare')
    for _ in range(launches):
        await check_simultaneous_launcher(package, root)
    if launches:
        print('独立启动器与 MCP 同时启动、查询和停止', launches, '轮通过')
    server = json.loads((workspace/'.mcp.json').read_bytes())['mcpServers']['link_downloader']
    assert server['command'] == str(package/(main+'.exe'))
    assert server['args'] == ['serve']
    params = StdioServerParameters(command=server['command'], args=server['args'], cwd=workspace, env=env)
    db = root/'local'/STATE_DIR/'agent.db'
    key = None
    try:
        async with asyncio.timeout(45):
            async with Client(params, read_timeout_seconds=35) as client:
                assert {t.name for t in (await client.list_tools()).tools} == TOOLS
                connection = await call(client, 'get_status', job_id='connection')
                assert connection['status'] == 'connected' and connection['assistant_edition'] == 'Windows 登录版'
                assert connection['supports_local_login'] is True
                result = await call(client, 'recent_downloads')
                assert not result['independent'] and result['jobs'] == [] and db.exists()
                blocked = await call(client, 'inspect_media', text='http://127.0.0.1/test.mp4')
                assert blocked.get('code') == 'blocked_url', blocked.get('code')
        run(main)
        async with Client(params, read_timeout_seconds=62) as client:
            assert (await call(client, 'recent_downloads'))['independent']
            if public:
                key = await public_sample(client, root)
            if hls:
                key = await hls_sample(client, root)
        async with Client(params, read_timeout_seconds=35) as client:
            assert (await call(client, 'recent_downloads'))['independent']
            if key:
                assert (await call(client, 'get_status', job_id=key))['status'] == 'completed'
    finally:
        run(stop)
        if db.exists():
            await wait_for_exit(db)
        run(remove)
        assert not (workspace/'.mcp.json').exists()
    assert not (root/'roaming/VideoDownloader').exists()
    print('便携包隔离验收通过')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--public', action='store_true')
    parser.add_argument('--hls', action='store_true')
    parser.add_argument('--parallel-starts', type=int, default=0, help='并发首次创建数据库的轮数，每轮两端同时启动')
    parser.add_argument('--parallel-launch', type=int, default=0, help='启动器与 MCP 同时首次开库的轮数')
    args = parser.parse_args()
    if not (0 <= args.parallel_starts <= 30 and 0 <= args.parallel_launch <= 30):
        parser.error('并发冷启动轮数允许 0 到 30。')
    if not __debug__:
        parser.error('验收不能关闭断言。')
    with tempfile.TemporaryDirectory(prefix='ld portable ', dir=ROOT.parent) as directory:
        asyncio.run(test(args.package.resolve(strict=True), Path(directory), args.public, args.hls,
                         args.parallel_starts, args.parallel_launch))


if __name__ == '__main__':
    main()
