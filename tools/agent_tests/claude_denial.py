"""非交互权限边界验收。真实 Claude Code，模型回复由回环测试站固定提供，无真实账号和云端调用。"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.agent_tests.clients import HOST, ROOT, NO_WINDOW, configure, isolated_env, sample_site

INSPECT = 'mcp__link_downloader__inspect_media'


def events(turn, model, url, ask):
    message = dict(id='msg_fixture_' + str(turn), type='message', role='assistant', model=model, content=[],
                   stop_reason=None, stop_sequence=None, usage=dict(input_tokens=32, output_tokens=2))
    yield dict(type='message_start', message=message)
    if ask:
        content = dict(type='tool_use', name=INSPECT, id='toolu_fixture', input={})
        delta = dict(type='input_json_delta', partial_json=json.dumps({'text': url}))
    else:
        content = dict(type='text', text='')
        delta = dict(type='text_delta', text='本地固定响应结束')
    yield dict(type='content_block_start', index=0, content_block=content)
    yield dict(type='content_block_delta', index=0, delta=delta)
    yield dict(type='content_block_stop', index=0)
    yield dict(type='message_delta', delta=dict(stop_reason='tool_use' if ask else 'end_turn', stop_sequence=None),
               usage=dict(output_tokens=12))
    yield dict(type='message_stop')


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.client_address[0] != '127.0.0.1' or urlsplit(self.path).path != '/v1/messages':
            return self.send_error(404)
        n = int(self.headers.get('Content-Length', '0'))
        if not 0 < n < 5_000_000:
            return self.send_error(400)
        request = json.loads(self.rfile.read(n))
        turn = self.server.turn
        self.server.turn += 1
        names = [tool.get('name') for tool in request.get('tools', [])]
        ask = turn == 0 and INSPECT in names
        response = events(turn, request['model'], self.server.sample, ask)
        data = ''.join(f'event: {e["type"]}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n' for e in response)
        payload = data.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def check(cli, root):
    project = root / '下载对话'
    with sample_site(root/'samples') as site, ThreadingHTTPServer(('127.0.0.1', 0), Fixture) as model:
        configure(project, (sys.executable, '-I', '-B', str(HOST), str(site.server_port), str(root/'test')))
        model.sample = site.origin + '/video'
        model.turn = 0
        listener = threading.Thread(target=model.serve_forever, daemon=True)
        listener.start()
        env = isolated_env(root)
        # --bare 不加载用户登录。该值仅供本次回环响应器满足 CLI 的必填参数，不是账号凭据。
        env.update(ANTHROPIC_BASE_URL=f'http://127.0.0.1:{model.server_port}',
                   ANTHROPIC_API_KEY='local-fixture-no-credential')
        cmd = [cli, '--bare', '--strict-mcp-config', '--mcp-config', str(project/'.mcp.json'),
               '--setting-sources', 'project', '--tools', '', '--permission-prompts', 'none',
               '--no-session-persistence', '--max-turns', '3', '--output-format', 'stream-json',
               '--verbose', '-p', '仅测试解析自制视频，不要下载 ' + model.sample]
        try:
            proc = subprocess.run(cmd, cwd=project, env=env, input=b'', capture_output=True,
                                  timeout=45, creationflags=NO_WINDOW)
        finally:
            model.shutdown()
            listener.join(2)
        reports = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        denied = [x for x in reports if x.get('subtype') == 'permission_denied']
        results = [x for x in reports if x.get('type') == 'result']
        assert proc.returncode == 0 and model.turn == 2
        assert len(denied) == 1 and len(results) == 1
        assert INSPECT in json.dumps(results[0].get('permission_denials'))
        assert not site.requests and not (root/'test/files').exists()
        print('真实 Claude Code 收到本地模拟调用，按权限策略拒绝，素材站零次请求，未生成文件。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--claude', required=True, type=Path, help='安装在本机的 Claude Code CLI')
    args = parser.parse_args()
    if not __debug__ or os.name != 'nt':
        parser.error('请启用断言并在 Windows 上执行。')
    with tempfile.TemporaryDirectory(prefix='ld fixture ', dir=ROOT.parent) as directory:
        check(args.claude.resolve(strict=True), Path(directory))


if __name__ == '__main__':
    main()
