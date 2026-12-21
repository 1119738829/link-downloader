"""自愿运行的本机客户端检查。不启动模型轮次，不代批客户端权限，不接入用户账号。"""
import argparse
import asyncio
import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from link_agent.runtime import STATE_DIR
from link_agent.workspace import PROJECT, configure
from tools.agent_tests.fixture import (HLS_SAMPLE, NO_WINDOW, PUBLIC_SAMPLE, ROOT, check_hls_media,
                                       hls_request, reported_path, sample_site, streams)

HOST = Path(__file__).with_name('host.py')
COMMONS = 'https://commons.wikimedia.org/wiki/File:Video_Codec_Test_sunflower_1080p25.y4m.webm'
SERVER = 'link_downloader'
TOOLS = {'inspect_media', 'choose_download', 'start_download', 'get_status',
         'cancel_download', 'recent_downloads', 'retry_download'}


def isolated_env(root):
    keep = ('SystemRoot', 'WINDIR', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData',
            'SystemDrive', 'PATHEXT', 'COMSPEC', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE')
    env = {k: os.environ[k] for k in keep if k in os.environ}
    dirs = dict(HOME='user', USERPROFILE='user', LOCALAPPDATA='local', APPDATA='roaming',
                CODEX_HOME='codex', CLAUDE_CONFIG_DIR='claude', TEMP='tmp', TMP='tmp')
    for key, directory in dirs.items():
        path = root / directory
        path.mkdir(exist_ok=True)
        env[key] = str(path)
    # Windows 按 USERPROFILE 查询标准目录。缺少它们时 Chromium 无法区分临时与默认资料目录。
    for child in ('Local', 'Roaming'):
        (root/'user/AppData'/child).mkdir(parents=True, exist_ok=True)
    env.update(PATH=os.path.join(os.environ['SystemRoot'], 'System32'), PYTHONUTF8='1',
               PYTHONDONTWRITEBYTECODE='1', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               DISABLE_AUTOUPDATER='1', CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',
               DISABLE_TELEMETRY='1', NO_COLOR='1')
    return env


@contextlib.asynccontextmanager
async def process(env, cwd, *cmd):
    proc = await asyncio.create_subprocess_exec(*cmd, cwd=cwd, env=env, stdin=-1, stdout=-1, stderr=-1,
                                                creationflags=NO_WINDOW, limit=4_000_000)
    errors = asyncio.create_task(proc.stderr.read())
    try:
        yield proc
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 9)
        except TimeoutError:
            proc.kill()
            await proc.wait()
        await asyncio.wait_for(errors, 5)


class Codex:
    def __init__(self, proc):
        self.proc = proc
        self.rid = 0
        self.tid = None
        self.actions = []
        self.commons_title = ''

    def send(self, message):
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b'\n')

    def product_form(self, request, method, params):
        """只对本轮自制素材或指定公开示例给出固定测试选择。拒绝其他请求，包括授权。"""
        form = request['params']
        expected = self.actions[0] if self.actions else ''
        title = {'540p': '直链媒体', 'public-cancel': '直链媒体', 'gallery': '颜色', 'commons': self.commons_title,
                 '1080p': '自制风景', 'mp3': '自制风景', 'cancel': '自制风景'}.get(expected)
        if not (request['method'] == 'mcpServer/elicitation/request' and method == 'mcpServer/tool/call'
                and params.get('tool') == 'choose_download' and form.get('serverName') == SERVER
                and form.get('threadId') == self.tid and form.get('mode') == 'form'
                and title and form['message'].startswith(f'作品《{title}》')):
            self.send(dict(id=request['id'], error=dict(code=-32601, message='unsupported')))
            raise RuntimeError('客户端出现不属于本轮测试的请求，已停止。')
        field = form['requestedSchema']['properties']['choice']
        multi = field['type'] == 'array'
        choices = field['items']['enum'] if multi else field['enum']
        assert '不下载' in choices[0]
        action = self.actions.pop(0)
        result = {'action': 'cancel'}
        if multi and action == 'gallery':
            assert choices[1:4] == ['第 1 张', '第 2 张', '第 3 张']
            result = dict(action='accept', content={'choice': [choices[1], choices[3]]})
            print('Codex 图集使用多选枚举')
        elif action not in ('cancel', 'public-cancel'):
            key = {'1080p': '1080p', 'commons': '1080p', '540p': '540p', 'mp3': 'MP3', 'gallery': '图片'}[action]
            label = next(c for c in choices if key in c and (key != '1080p' or '另存封面' in c))
            content = {'choice': label}
            if action == 'gallery':
                content['numbers'] = '1,3'
                print('Codex 图集使用序号输入')
            result = dict(action='accept', content=content)
        self.send(dict(id=request['id'], result=result))

    async def rpc(self, method, **params):
        self.rid += 1
        self.send(dict(method=method, id=self.rid, params=params))
        async with asyncio.timeout(65):
            while line := await self.proc.stdout.readline():
                msg = json.loads(line)
                if 'method' in msg:
                    if 'id' in msg:
                        self.product_form(msg, method, params)
                    continue
                if msg.get('id') == self.rid:
                    if 'error' in msg:
                        raise RuntimeError(f'客户端调用失败 {method} ({msg["error"].get("code")})')
                    return msg['result']
        raise RuntimeError('客户端连接提前结束。')

    async def discover(self, folder):
        await self.rpc('initialize', clientInfo={'name': 'link_downloader_qa', 'title': 'Local test', 'version': '1.0'},
                       capabilities={'experimentalApi': True})
        self.send({'method': 'initialized'})
        result = await self.rpc('skills/list', cwds=[str(folder)], forceReload=True)
        assert any(s.get('name') == 'link-downloader' for ws in result['data'] for s in ws['skills'])
        start = await self.rpc('thread/start', cwd=str(folder), ephemeral=True, sandbox='read-only')
        self.tid = start['thread']['id']
        status = await self.rpc('mcpServerStatus/list', threadId=self.tid)
        return next((set(s.get('tools', {})) for s in status['data'] if s['name'] == SERVER), set())

    async def call(self, tool, **arguments):
        out = await self.rpc('mcpServer/tool/call', server=SERVER, threadId=self.tid, tool=tool, arguments=arguments)
        assert 'sample-secret' not in json.dumps(out)
        return out.get('structuredContent') or json.loads(out['content'][0]['text'])

    async def choose(self, doc, action):
        self.actions.append(action)
        job = await self.call('choose_download', inspection_id=doc['inspection_id'], item_id=doc['items'][0]['item_id'])
        assert not self.actions, (action, job.get('status'), job.get('code'))
        return job

    async def exercise_public(self, root):
        """仅向打包的服务传入固定公开直链。没有 turn/start 或模型生成步骤。"""
        doc = await self.call('inspect_media', text=PUBLIC_SAMPLE)
        assert doc['status'] == 'ready', doc.get('code')
        item, = doc['items']
        assert item['platform'] == '直链' and item['title'] == '直链媒体'
        choice, = (o for o in item['options'] if o['kind'] == 'video')
        assert (choice['width'], choice['height'], choice['video_codec']) == (960, 540, 'h264')
        assert choice['has_audio'] and 4.9 <= item['duration_seconds'] <= 5.2
        dest = root / 'user/Downloads/链接解析下载器 AI'
        assert (await self.choose(doc, 'public-cancel'))['status'] == 'not_submitted'
        assert not dest.exists() and not (await self.call('recent_downloads'))['jobs']
        job = await self.choose(doc, '540p')
        async with asyncio.timeout(75):
            while job['status'] in ('queued', 'running', 'processing', 'publishing'):
                job = await self.call('get_status', job_id=job['job_id'], wait_seconds=3)
        assert job['status'] == 'completed' and job['attempt'] == 1, job.get('code')
        receipt, = job['files']
        path = reported_path(root, receipt)
        actual = streams(path)
        assert [s['codec_name'] for s in actual['streams']] == ['h264', 'aac']
        assert (actual['streams'][0]['width'], actual['streams'][0]['height']) == (960, 540)
        assert 4.9 <= float(actual['format']['duration']) <= 5.2
        same = await self.call('start_download', inspection_id=doc['inspection_id'], item_id=item['item_id'],
                               option_id=choice['option_id'], confirmed=True)
        assert same['duplicate'] and same['job_id'] == job['job_id']
        assert list(dest.rglob('*.mp4')) == [path]
        print('Codex 对接便携包的取消、540p 选择、视频与音轨、重复提交通过', receipt['bytes'])
        return job['job_id'], doc

    async def submit_hls(self):
        request = hls_request(await self.call('inspect_media', text=HLS_SAMPLE))
        job = await self.call('start_download', **request)
        assert job.get('execution') == 'independent', job.get('code')
        async with asyncio.timeout(60):
            while job['status'] in ('queued', 'running') and not job['bytes_received']:
                await asyncio.sleep(.12)
                job = await self.call('get_status', job_id=job['job_id'])
        print('Codex 退出前', job['status'], '已收字节', job['bytes_received'])
        assert job['status'] == 'running' and job['bytes_received'] > 0, '未能在实际传输期间退出'
        return job['job_id'], request

    async def verify_hls(self, root, job, request, file):
        assert job['status'] == 'completed' and job['attempt'] == 1, job.get('code')
        receipt, = job['files']
        assert reported_path(root, receipt) == file
        actual = streams(file)
        check_hls_media(actual)
        same = await self.call('start_download', **request)
        assert same['duplicate'] and same['job_id'] == job['job_id'] and same['attempt'] == 1
        assert len((await self.call('recent_downloads'))['jobs']) == 1
        assert list(file.parent.parent.rglob('*.mp4')) == [file]
        print('Codex 重连和重放通过，1280×720 H.264 + AAC', actual['format']['duration'], '秒', receipt['bytes'], '字节')

    async def exercise_commons(self):
        """仅使用固定 CC0 编码测试片，在独立后台接单后关闭 app-server。"""
        doc = await self.call('inspect_media', text='请列出这段公开样片的选项 ' + COMMONS)
        assert doc['status'] == 'ready' and doc['independent'], doc.get('code')
        item, = doc['items']
        assert 'sunflower' in item['title'].lower() and item['cover_available']
        assert 19 <= item['duration_seconds'] <= 22
        self.commons_title = item['title']
        videos = [o for o in item['options'] if o['kind'] == 'video']
        choice, = (o for o in videos if o['height'] == 1080)
        assert choice['width'] == 1920 and choice['has_audio']
        assert 0 < choice['source_bytes'] < 14 * 1024**2
        print('已核实的 CC0 视频高度', [o['height'] for o in videos], '包含提示', bool(doc.get('warnings')))
        job = await self.choose(doc, 'commons')
        assert job['status'] in ('queued', 'running', 'processing', 'publishing', 'completed'), job.get('code')
        assert job['status'] == 'completed' or job['execution'] == 'independent'
        print('Codex 选择 1080p 加封面后断开，接单时的状态', job['status'])
        return job['job_id'], choice

    async def verify_commons(self, root, job, choice):
        async with asyncio.timeout(125):
            while job['status'] in ('queued', 'running', 'processing', 'publishing'):
                job = await self.call('get_status', job_id=job['job_id'], wait_seconds=3)
        assert job['status'] == 'completed' and job['attempt'] == 1, job.get('code')
        video, cover = (reported_path(root, r) for r in job['files'])
        actual = streams(video)
        assert 19 <= float(actual['format']['duration']) <= 22
        assert video.suffix == '.' + choice['output_format']
        assert [s['codec_name'] for s in actual['streams']] == [choice['video_codec'], choice['audio_codec']]
        assert (actual['streams'][0]['width'], actual['streams'][0]['height']) == (1920, 1080)
        image, = streams(cover)['streams']
        assert image['codec_name'] in ('mjpeg', 'png', 'webp', 'av1')
        assert image['width'] > 0 and image['height'] > 0 and cover.parent == video.parent
        print('Codex 重连核对 CC0 样片', video.name, video.stat().st_size, choice['video_codec'],
              choice['audio_codec'], cover.name, cover.stat().st_size, image['width'], image['height'])

    async def exercise(self, output, origin, media):
        doc = await self.call('inspect_media', text=origin + '/video')
        assert doc['status'] == 'ready' and len(doc['items']) == 1, doc.get('code')
        assert (await self.choose(doc, 'cancel'))['status'] == 'not_submitted'
        assert not output.exists()
        for name in ('1080p', 'mp3', 'gallery'):
            if name == 'gallery':
                doc = await self.call('inspect_media', text=origin + '/pictures')
            job = await self.choose(doc, name)
            async with asyncio.timeout(30):
                while job['status'] in ('queued', 'running', 'processing', 'publishing'):
                    job = await self.call('get_status', job_id=job['job_id'], wait_seconds=2)
            assert job['status'] == 'completed', job.get('code')
            paths = [Path(f['path']) for f in job['files']]
            assert all(output in path.resolve().parents for path in paths)
            if name == '1080p':
                assert streams(paths[0])['streams'][0]['height'] == 1080
                assert paths[1].read_bytes() == media['/1.png']
            if name == 'mp3':
                assert [t['codec_name'] for t in streams(paths[0])['streams']] == ['mp3']
            if name == 'gallery':
                assert [a.read_bytes() for a in paths] == [media[f'/{i}.png'] for i in (1, 3)]
            print('Codex 表单及成品核对通过', name)
        return job['job_id']


async def wait_offline_hls(env, root, project, key):
    """确认 app-server 退出时尚无成品，只在最终目录改名交付后才再次启动 MCP。"""
    from mcp import Client, StdioServerParameters

    target = root / 'user/Downloads/链接解析下载器 AI'
    assert not list(target.glob('下载 - */*.mp4')), '文件已经交付，未能覆盖客户端退出后的保存'
    print('Codex 已退出，尚无成品。等待独立后台保存。')
    async with asyncio.timeout(90):
        while not (files := list(target.glob('下载 - */*.mp4'))):
            await asyncio.sleep(.25)
    file, = files
    params = StdioServerParameters(command=str(project.parent/'1-开始使用.exe'), args=['serve'], env=env, cwd=project)
    async with Client(params, mode='legacy', read_timeout_seconds=30) as client:
        recent = (await client.call_tool('recent_downloads', {})).structured_content
        job, = recent['jobs']
        assert recent['independent'] and job['job_id'] == key and job['selection']['height'] == 720
        # 目录改名和账本写入是相邻两步，允许查询正好落在二者之间。
        if job['status'] == 'publishing':
            job = (await client.call_tool('get_status', dict(job_id=key, wait_seconds=5))).structured_content
        assert job['status'] == 'completed' and job['attempt'] == 1
        print('文件落盘后，官方 Python MCP 客户端找回唯一任务，首次尝试完成')
    return file


async def check_codex(args, env, root, project, site):
    exe = args.codex
    # 将可能的模型连接预热限定在本机自制站点，不发送 turn/start 或真实模型消息。
    config = ('model_provider="test-local"\n[model_providers.test-local]\nname="Local only"\n'
              f'base_url="{site.origin}/v1"\nwire_api="responses"\nsupports_websockets=false\n')
    config_path = root/'codex/config.toml'
    config_path.write_text(config, 'utf-8')
    async with process(env, project, exe, 'app-server', '--stdio') as proc:
        tools = await Codex(proc).discover(project)
        print('Codex 在新目录发现 Skill，项目 MCP 工具数', len(tools))
    config_path.write_text(config + (project/'.codex/config.toml').read_text('utf-8'), 'utf-8')
    async with process(env, project, exe, 'app-server', '--stdio') as proc:
        client = Codex(proc)
        assert await client.discover(project) == TOOLS
        print('Codex 临时配置发现全部工具')
        if args.exe:
            connection = await client.call('get_status', job_id='connection')
            assert connection['status'] == 'connected' and connection['assistant_edition'] == 'Windows 登录版'
            assert connection['supports_local_login'] is True and 'jobs' not in connection
            print('Codex 连接检查确认 Windows 登录版')
            assert (await client.call('recent_downloads'))['jobs'] == []
            if args.commons:
                key, choice = await client.exercise_commons()
            elif args.hls:
                key, request = await client.submit_hls()
            elif args.public:
                key, offer = await client.exercise_public(root)
            else:
                return
        elif args.lab:
            from tools.agent_tests.lab import ORIGIN
            samples = project.parent/'自制样本'
            media = {'/'+p.name: p.read_bytes() for p in samples.glob('*.png')}
            key = await client.exercise(project.parent/'验收结果', ORIGIN, media)
        else:
            key = await client.exercise(root/'test/files', site.origin, site.media)
    if args.hls:
        saved = await wait_offline_hls(env, root, project, key)
    async with process(env, project, exe, 'app-server', '--stdio') as proc:
        client = Codex(proc)
        assert await client.discover(project) == TOOLS
        status = await client.call('get_status', job_id=key)
        if args.commons:
            await client.verify_commons(root, status, choice)
        elif args.hls:
            await client.verify_hls(root, status, request, saved)
        else:
            assert status['status'] == 'completed'
        print('Codex 断开并重连后核对通过')
    if not args.exe and not args.lab:
        await codex_disconnect(exe, env, root, project, site, args.sustain)
    if args.repeat_cancel:
        for _ in range(args.repeat_cancel):
            async with process(env, project, exe, 'app-server', '--stdio') as proc:
                client = Codex(proc)
                assert await client.discover(project) == TOOLS
                for _ in range(3):
                    assert (await client.choose(offer, 'public-cancel'))['status'] == 'not_submitted'
                prior, = (await client.call('recent_downloads'))['jobs']
                assert prior['job_id'] == key and prior['status'] == 'completed'
        print('重复冷启动次数', args.repeat_cancel, '表单取消次数', 3 * args.repeat_cancel, '新增任务 0')


async def delayed_reconnect(env, project, command, earlier, sustain, offer):
    """无客户端期间保持自制站点低速发送，换用另一个 SDK 进程重连核对。"""
    from mcp import Client, StdioServerParameters

    expires = offer['expires_in_seconds']
    check_expiry = sustain > expires + 120
    elapsed = expires + 30 if check_expiry else sustain * .65
    print('Codex 已退出，保持没有 MCP 客户端的传输秒数', elapsed, flush=True)
    await asyncio.sleep(elapsed)
    params = StdioServerParameters(command=command['command'], args=command['args'], env=env, cwd=project)
    async with Client(params, mode='legacy', read_timeout_seconds=25) as client:
        jobs = (await client.call_tool('recent_downloads', {})).structured_content
        assert jobs['independent']
        current = next(job for job in jobs['jobs'] if job['job_id'] == earlier['job_id'])
        assert current['status'] == 'running' and current['attempt'] == 1
        assert current['percent'] > earlier['percent']
        assert current['total_bytes'] > current['bytes_received'] > earlier['bytes_received']
        print('官方 Python MCP 客户端核对独立执行期间的进度',
              earlier['bytes_received'], current['bytes_received'], current['total_bytes'], flush=True)
        if check_expiry:
            media, = offer['items']
            for kind in ('video', 'mp3'):
                option = next(o for o in media['options'] if o['kind'] == kind)
                args = dict(inspection_id=offer['inspection_id'], item_id=media['item_id'],
                            option_id=option['option_id'], confirmed=True)
                reply = (await client.call_tool('start_download', args)).structured_content
                if kind == 'video':
                    assert reply['duplicate'] and reply['job_id'] == current['job_id']
                else:
                    assert reply.get('code') == 'expired'
            print('选项真实过期后，同一提交找回原任务，另一选择被拒绝', flush=True)


async def codex_disconnect(exe, env, root, project, site, sustain):
    """直接退出 app-server，分别记录按需和独立执行器在真实客户端关闭后的状态。"""
    command = json.loads((project/'.mcp.json').read_bytes())['mcpServers'][SERVER]
    assert str(HOST) in command['args']

    async def control(action):
        args = [command['command'], *command['args'][:-1], action]
        result = await asyncio.to_thread(subprocess.run, args, cwd=project, env=env, input=b'',
                                         capture_output=True, creationflags=NO_WINDOW, timeout=25, check=True)
        return json.loads(result.stdout)['status']

    @contextlib.asynccontextmanager
    async def connection():
        async with process(env, project, exe, 'app-server', '--stdio') as proc:
            client = Codex(proc)
            assert await client.discover(project) == TOOLS
            yield client

    for mode in ('on_demand', 'independent'):
        before = site.requests['/slow.mp4', False]
        seconds = sustain if mode == 'independent' else 0
        site.packet = 2048 if seconds > 600 else 8192
        site.delay = seconds * site.packet / len(site.media['/slow.mp4']) if seconds else .07
        try:
            if mode == 'independent':
                async with asyncio.timeout(10):
                    while await control('start') == 'busy':
                        await asyncio.sleep(.5)
            async with connection() as client:
                offer = await client.call('inspect_media', text=site.origin + '/delay')
                media, = offer['items']
                option = next(o for o in media['options'] if o['kind'] == 'video')
                job = await client.call('start_download', inspection_id=offer['inspection_id'],
                                        item_id=media['item_id'], option_id=option['option_id'], confirmed=True)
                key = job['job_id']
                async with asyncio.timeout(10):
                    while job['status'] in ('queued', 'running') and not job['bytes_received']:
                        await asyncio.sleep(.2)
                        job = await client.call('get_status', job_id=key)
                assert job['status'] == 'running' and job['bytes_received'] > 0 and job['execution'] == mode
            if seconds:
                await delayed_reconnect(env, project, command, job, seconds, offer)
            async with connection() as client:
                job = await client.call('get_status', job_id=key)
                interrupted = job['status'] == 'interrupted'
                print('Codex 传输中退出后查询', mode, job['status'], '第一次提交开始时已接收数据')
                if interrupted:
                    assert mode == 'on_demand' and job['can_retry']
                    site.delay = .01
                    job = await client.call('retry_download', job_id=key, attempt=job['attempt'], confirmed=True)
                async with asyncio.timeout(40 + seconds):
                    while job['status'] in ('queued', 'running', 'processing', 'publishing'):
                        job = await client.call('get_status', job_id=key, wait_seconds=3)
                assert job['status'] == 'completed' and job['attempt'] == 1 + int(interrupted)
                path = Path(job['files'][0]['path'])
                assert (root/'test/files') in path.resolve().parents
                assert streams(path)['streams'][0]['height'] == 1080
                assert site.requests['/slow.mp4', False] - before == 1 + int(interrupted)
                print('Codex 跨进程文件核对通过', mode, '尝试次数', job['attempt'])
        finally:
            if mode == 'independent':
                await control('stop')
                async with connection() as client:
                    async with asyncio.timeout(12):
                        while (await client.call('recent_downloads'))['independent']:
                            await asyncio.sleep(.25)


def verify_claude_tools(server):
    assert server.get('status') == 'connected'
    tools = {t['name']: t.get('annotations', {}) for t in server.get('tools', [])}
    assert set(tools) == TOOLS
    assert {k for k, v in tools.items() if v.get('readOnly')} == {'inspect_media', 'get_status', 'recent_downloads'}
    assert {k for k, v in tools.items() if v.get('destructive')} == {'cancel_download'}
    assert {k for k, v in tools.items() if v.get('openWorld')} == {
        'inspect_media', 'choose_download', 'start_download', 'retry_download'}


async def check_claude(exe, env, project, site, fixture=None):
    from claude_agent_sdk import ClaudeSDKClient, ClaudeAgentOptions

    env = dict(env, ANTHROPIC_BASE_URL=site.origin)
    result = subprocess.run([exe, 'mcp', 'list'], env=env, cwd=project, capture_output=True,
                            timeout=20, creationflags=NO_WINDOW, check=True)
    assert SERVER.encode() in result.stdout
    print('Claude Code 项目 MCP 检测到待审批' if b'Pending approval' in result.stdout
          else 'Claude Code 已发现项目 MCP，请核对客户端权限')
    if fixture:
        fixture.mkdir(exist_ok=True)
        (fixture/'disconnect-once').touch(exist_ok=False)
    options = ClaudeAgentOptions(cwd=str(project), cli_path=exe, tools=['Skill'], mcp_servers=project/'.mcp.json',
                                 strict_mcp_config=True, setting_sources=['project'],
                                 extra_args={'no-session-persistence': None, 'permission-prompts': 'none'})
    with patch.dict(os.environ, env, clear=True):
        async with asyncio.timeout(50):
            async with ClaudeSDKClient(options) as client:
                async def state():
                    report = await client.get_mcp_status()
                    return next((s for s in report['mcpServers'] if s['name'] == SERVER), {})

                init = await client.get_server_info()
                assert any(s.get('name') == 'link-downloader' for s in init.get('commands', []))
                for _ in range(32):
                    server = await state()
                    if server.get('status') in ('connected', 'failed'):
                        break
                    await asyncio.sleep(.25)
                verify_claude_tools(server)
                print('Claude Code', init.get('claude_code_version'), '临时配置发现 Skill 和全部工具，注解核对通过')
                if fixture:
                    (fixture/'exit-service').touch(exist_ok=False)
                    reconnected = False
                    seen = []
                    for index in range(72):
                        await asyncio.sleep(.25)
                        server = await state()
                        status = server.get('status')
                        if not seen or seen[-1] != status:
                            seen.append(status)
                        if status == 'connected' and (fixture/'service-restarted').exists():
                            break
                        # 当前 CLI 可能缓存着已退出服务的 connected。只在收到本轮退出凭证后
                        # 发送一次 SDK 重连请求，不改任何权限和信任状态。
                        if (not reconnected and (fixture/'service-exited').is_file()
                                and not (fixture/'service-restarted').exists() and
                                (status in ('failed', 'disconnected') or (index >= 11 and status == 'connected'))):
                            print('已确认本轮服务退出，重连前客户端报告', status)
                            await client.reconnect_mcp_server(SERVER)
                            reconnected = True
                    assert (fixture/'service-exited').is_file(), '本轮服务没有记录退出'
                    assert (fixture/'service-restarted').is_file(), seen
                    verify_claude_tools(server)
                    print('Claude Code 独立测试服务中断后重新发现全部工具', seen,
                          'SDK 请求重连' if reconnected else '客户端自动重连')


async def wait_for_exit(db, timeout=15):
    """只等待本轮临时配置的执行器。释放账本后 Windows 仍可能短暂占用进程工作目录。"""
    async with asyncio.timeout(timeout):
        while db.is_file():
            with contextlib.closing(sqlite3.connect(db)) as conn:
                if not conn.execute('SELECT 1 FROM runner').fetchone():
                    break
            await asyncio.sleep(.2)
    await asyncio.sleep(1)


async def packaged_background(args, env, root, site):
    """只在临时副本操作启动器，不写实际程序目录和用户的下载记录。"""
    from tools.agent_tests.portable import verify_package

    package = root / '临时包'
    exe = args.exe.resolve(strict=True)
    assert exe.name == '1-开始使用.exe'
    verify_package(exe.parent, package)

    def control(name):
        subprocess.run([package/name], cwd=package, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=30, check=True, creationflags=NO_WINDOW)

    try:
        control(exe.name)
        await check_codex(args, env, root, package/PROJECT, site)
    finally:
        control('2-停止后台.exe')
        await wait_for_exit(root / 'local' / STATE_DIR / 'agent.db', 145)


async def run(args):
    with tempfile.TemporaryDirectory(prefix='ld client ', dir=ROOT.parent) as folder:
        root = Path(folder)
        project = root / PROJECT
        env = isolated_env(root)
        with sample_site(root/'samples') as site:
            if args.commons or args.hls:
                await packaged_background(args, env, root, site)
                assert not site.has_credentials
                return
            if args.lab:
                from tools.agent_tests import lab
                project = root/'验收'/lab.PROJECT
                subprocess.run([args.runtime.resolve(strict=True), '-I', '-B', '-X', 'utf8',
                                lab.__file__, project.parent, 'prepare'], cwd=root, env=env, timeout=35,
                               stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, check=True)
            else:
                command = ((str(args.exe.resolve(strict=True)),) if args.exe else
                           (str(args.runtime.resolve(strict=True)), '-I', '-B', str(HOST), str(site.server_port),
                            str(root/'test')))
                configure(project, command)
            if args.codex:
                await check_codex(args, env, root, project, site)
            if args.claude:
                await check_claude(args.claude, env, project, site, None if args.exe or args.lab else root/'test')
            assert not site.has_credentials
            if args.exe:
                assert (root/'local'/STATE_DIR/'agent.db').is_file()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--codex', help='本机 codex.exe 的路径')
    parser.add_argument('--claude', help='本机 Claude Code 的 claude.exe 路径，需独立安装 claude-agent-sdk')
    parser.add_argument('--runtime', type=Path, default=Path(sys.executable), help='已安装智能体依赖的 python.exe')
    parser.add_argument('--exe', type=Path, help='验证正式入口的本地测试构建，默认只查发现和连接')
    parser.add_argument('--lab', action='store_true', help='建立临时离线验收目录并检查同一套自制素材')
    parser.add_argument('--public', action='store_true', help='用 Codex 经本地测试构建验收固定的 MDN 教学样本')
    parser.add_argument('--commons', action='store_true', help='Codex 和独立后台验收 Wikimedia Commons CC0 样片')
    parser.add_argument('--hls', action='store_true', help='Codex 在 CC0 点播传输期间退出，落盘后再连接')
    parser.add_argument('--repeat-cancel', type=int, default=0, help='对同一条公开样本重复冷启动，每次取消三次')
    parser.add_argument('--sustain', type=int, default=0, help='低速传输 60 至 2400 秒，超过 1920 秒核对真实过期')
    args = parser.parse_args()
    if not (args.codex or args.claude) or not __debug__:
        parser.error('请指定要测试的客户端，且不要禁用断言。')
    if args.public and not (args.codex and args.exe):
        parser.error('--public 需要同时指定 --codex 和 --exe。')
    if args.commons or args.hls:
        if (args.commons and args.hls) or not args.codex or not args.exe or args.claude or args.public:
            parser.error('--commons 和 --hls 二选一，仅与 --codex 和 --exe 使用。')
    if args.repeat_cancel and not (args.public and 1 <= args.repeat_cancel <= 30):
        parser.error('--repeat-cancel 只用于 --public，设为 1 到 30。')
    if args.lab and (args.exe or args.sustain):
        parser.error('--lab 不能同时用于便携包或低速传输验收。')
    if args.sustain and (not args.codex or args.exe or not 60 <= args.sustain <= 2400):
        parser.error('--sustain 只用于 Codex 自制样本，时长从 60 到 2400 秒。')
    asyncio.run(run(args))


if __name__ == '__main__':
    main()
