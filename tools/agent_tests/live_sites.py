"""手动验收已知来源的本地构建。只从标准输入读公开作品链接，访客模式，不继承日常账号。"""
import argparse
import asyncio
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from mcp import Client, StdioServerParameters

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from link_agent.runtime import STATE_DIR, check_local
from link_agent.site_session import direct_site
from link_agent.sites import site_name
from tools.agent_tests.clients import isolated_env, wait_for_exit
from tools.agent_tests.fixture import ROOT, reported_path, streams
from tools.agent_tests.portable import verify_package


def sample(link):
    site, u = site_name(link), urlsplit(link)
    if (not site or not direct_site(site, link) or u.username is not None or u.port or u.fragment
            or not re.fullmatch(r'/[\w./@-]+', u.path, re.ASCII)
            or u.query and not (site == 'YouTube' and u.path == '/watch'
                                and re.fullmatch(r'v=[\w-]{11}', u.query, re.ASCII))):
        raise ValueError
    return site


def select(item, pick):
    fields = {}
    if match := re.fullmatch(r'(\d{2,4})x(\d{2,4})(\+cover)?', pick):
        width, height = map(int, match.groups()[:2])
        options = [o for o in item['options'] if o['kind'] == 'video'
                   and (o.get('width'), o.get('height')) == (width, height)]
        if match[3]:
            assert item['cover_available']
            fields['save_cover'] = True
    elif match := re.fullmatch(r'images=(\d{1,3}(?:,\d{1,3}){0,2})', pick):
        fields['images'] = list(map(int, match[1].split(',')))
        options = [o for o in item['options'] if o['kind'] == 'gallery']
    else:
        assert pick in ('mp3', 'audio')
        options = [o for o in item['options'] if o['kind'] == pick]
    option, = options  # 多个同尺寸档位时不能擅自替测试者决定。
    if option['kind'] != 'gallery':
        assert 0 < option.get('source_bytes', 0) <= 32 * 1024**2
    return option, fields


def files(root, receipts, option, fields):
    assert len(receipts) == (len(fields.get('images', [])) or 1 + int(bool(fields.get('save_cover'))))
    for index, receipt in enumerate(receipts):
        path = reported_path(root, receipt)
        tracks = streams(path)['streams']
        video = [t for t in tracks if t['codec_type'] == 'video']
        audio = [t for t in tracks if t['codec_type'] == 'audio']
        kind = option['kind']
        if kind == 'gallery' or index:
            assert len(video) == 1 and not audio and 'fps' not in receipt
            if kind == 'gallery':
                assert path.stem == f'图片_{sorted(fields["images"])[index]:02d}'
        elif kind == 'video':
            assert bool(audio) == option['has_audio'] and len(video) == 1
            assert all(video[0][key] == option[key] for key in ('width', 'height'))
        else:
            assert not video and len(audio) == 1 and audio[0]['codec_name'] == option['audio_codec']
        print('核实成品', receipt['bytes'], [t['codec_name'] for t in tracks],
              [(t['width'], t['height']) for t in video], flush=True)


async def check(package, root, links, picks):
    sites = [sample(link) for link in links]
    assert 1 <= len(links) <= 5 and len(picks) == len(links) and len(set(links)) == len(links)
    verify_package(check_local(package))
    params = StdioServerParameters(command=str(package/'1-开始使用.exe'), args=['serve'], cwd=root,
                                   env=isolated_env(root))
    async with Client(params, read_timeout_seconds=158) as client:
        async def call(tool, **args):
            result = await client.call_tool(tool, args)
            assert not any(s in result.model_dump_json() for s in
                           ('https://', 'http://', 'Authorization:', 'Set-Cookie', 'Cookie:', 'Traceback'))
            return result.structured_content

        assert not (await call('recent_downloads'))['jobs']
        doc = await call('inspect_media', text='\n'.join(links))
        print('作品数', len(doc.get('items', [])), '警告数', len(doc.get('warnings', [])))
        for issue in doc.get('link_errors', []) or ([doc] if doc['status'] == 'error' else []):
            print('未核实', issue.get('link_index'), issue['code'],
                  re.findall(r'HTTP (\d{3})', issue.get('message', '')))
        assert not (await call('recent_downloads'))['jobs']
        assert [item['link_index'] for item in doc['items']] == list(range(1, len(links)+1))
        saved = 0
        for site, item, pick in zip(sites, doc['items'], picks):
            assert item['platform'] == site
            print(site, [(o['kind'], o.get('width'), o.get('height')) for o in item['options']],
                  '图片数', item['image_count'], flush=True)
            if pick == 'list':
                continue
            option, fields = select(item, pick)
            job = await call('start_download', inspection_id=doc['inspection_id'], item_id=item['item_id'],
                             option_id=option['option_id'], confirmed=True, **fields)
            async with asyncio.timeout(160):
                while job['status'] in ('queued', 'running', 'processing', 'publishing', 'canceling'):
                    job = await call('get_status', job_id=job['job_id'], wait_seconds=3)
            await wait_for_exit(root/'local'/STATE_DIR/'agent.db')
            assert job['status'] == 'completed' and job['attempt'] == 1
            files(root, job['files'], option, fields)
            saved += 1
        assert len((await call('recent_downloads'))['jobs']) == saved
        assert not (root/'roaming/VideoDownloader').exists() and not list(root.rglob('login.bin'))
        print('核对完成，任务数', saved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--pick', nargs='+', help='按链接顺序指定 list、1280x720+cover、mp3、audio 或 images=1,3')
    args = parser.parse_args()
    if not __debug__ or sys.stdin.isatty():
        parser.error('请开启断言并从标准输入传入一至五个公开作品链接，每行一个。')
    try:
        text = sys.stdin.buffer.read(16001)
        assert len(text) <= 16000
        links = [line.strip() for line in text.decode('utf-8-sig').splitlines() if line.strip()]
        with tempfile.TemporaryDirectory(dir=ROOT/'build', prefix='public-sites-') as folder:
            asyncio.run(check(args.package.absolute(), Path(folder), links, args.pick or ['list']*len(links)))
    except Exception as exc:
        print('验收未完成。最后一步未通过，已省略原地址和原错误。', type(exc).__name__)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
