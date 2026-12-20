"""人工验收专用。只把固定自制素材送进同一解析、选择、队列和处理流程，不开放网络。"""
import argparse
import http.client
import io
import re
import shutil
import sys
import tempfile
from pathlib import Path

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from link_agent import workspace
from link_agent.entry import dispatch
from link_agent.network import Network
from link_agent.runtime import Problem, Runtime, check_local
from tools.agent_tests.fixture import MIME, PAGES, make_media

ORIGIN = 'https://sample.invalid'
PROJECT = '离线验收对话'
RULES = workspace.RULES + (
    '\n此目录只用于本地离线验收。https://sample.invalid/ 下的链接是本机自制样本，'
    '只交给配套 MCP，不允许上网、浏览网页、运行命令、编辑项目或上传任何文件。'
    '离线样本仅使用按需模式，不要建议为这些样本启动另一个程序目录的独立后台。\n')
PAGES_IN_LAB = {key: PAGES[key].replace('?sig=sample-secret', '')
                for key in ('/video', '/two', '/pictures', '/empty')}
MEDIA = ('high.mp4', 'low.mp4', 'silent.mp4', '1.png', '2.png', '3.png')
GUIDE = """链接解析下载器 AI · 仅供离线验收

在 Codex 或 Claude 桌面版的 Code 页面用本机目录“离线验收对话”新建会话。
权限由本人核对和决定。请勿粘贴真实网址或任何账号信息。测试项目只识别下列固定样本。
样本不经网络，客户端本身仍可能使用在线模型。

第一次只发下面这一行
https://sample.invalid/video

在 Claude 的“保存内容”下拉框中选“1080p + 另存封面”，再点“提交”。应得到 1920×1080 视频和一张 PNG。
表单最初留空。喜欢用文字也可以说“用文字列一下可选编号，先不下载”，再按本次列表选择。
选“0 · 暂不下载”并提交，或拒绝填写表单，都不应新增任务。权限审批请另外核对。

其他样本可以逐条发送
只要原音轨 https://sample.invalid/video
只要 MP3 https://sample.invalid/video
https://sample.invalid/two
应先区分两个作品，第二个是 360p 无声视频，不能提取 MP3。
https://sample.invalid/pictures
选第 1 和第 3 张。应只保存橙色和蓝色两张。
只总结网页用途，不下载 https://sample.invalid/empty
不应调用下载器。样本地址不能在浏览器打开。

重新打开同一测试目录的新会话，说“查看最近下载，核对最新任务的实际文件，先不要重试”。
文件只保存在“验收结果”，可能已有之前的测试文件，同名会另建文件夹。离线样本无需启动其他后台。
需要下载真实的公开媒体，请改用本地测试包内的“登录版下载对话”，不要移动这个离线验收目录。
"""


class SampleConnection:
    """向标准库 HTTPResponse 提供固定内存响应。没有 socket 和浏览器。"""
    def __init__(self, media, url):
        self.media = media
        self.path = url.path
        self.raw = b''

    def request(self, method, target, body, headers):
        if method != 'GET' or body:
            raise Problem('lab', '离线验收仅提供固定样本。')
        if self.path in PAGES_IN_LAB:
            payload = PAGES_IN_LAB[self.path].encode()
            mime = 'text/html; charset=utf-8'
        elif self.path in {'/' + name for name in MEDIA}:
            path = check_local(self.media / self.path[1:])
            if not path.is_file() or path.stat().st_size > 4 * 1024**2:
                raise Problem('lab', '验收素材缺失，请重新建立验收目录。')
            payload = path.read_bytes()
            mime = MIME[path.suffix]
        else:
            raise Problem('lab', '仅供离线验收，请使用验收步骤里的自制样本链接。')
        status, extra = '200 OK', ''
        if span := headers.get('Range'):
            match = re.fullmatch(r'bytes=(\d+)-(\d*)', span)
            if not match or int(match[1]) >= len(payload):
                raise Problem('lab', '样本区间不可用。')
            left, right = int(match[1]), min(len(payload) - 1, int(match[2] or len(payload)-1))
            extra = f'Content-Range: bytes {left}-{right}/{len(payload)}\r\n'
            status, payload = '206 Partial Content', payload[left:right+1]
        self.raw = (f'HTTP/1.1 {status}\r\nContent-Type: {mime}\r\n{extra}'
                    f'Content-Length: {len(payload)}\r\n\r\n').encode() + payload

    def makefile(self, mode):
        return io.BytesIO(self.raw)

    def getresponse(self):
        response = http.client.HTTPResponse(self)
        response.begin()
        return response

    def close(self):
        self.raw = b''


def enable_lab(root):
    def check(self, value):
        if not isinstance(value, str) or not value.startswith(ORIGIN + '/'):
            raise Problem('lab', '离线验收不访问外部网站，请使用自制样本。')
        return valid(self, value)

    def connection(self, url):
        if url.scheme != 'https' or url.netloc != 'sample.invalid' or url.query:
            raise Problem('lab', '仅支持固定验收地址。')
        return SampleConnection(root/'自制样本', url)

    valid = Network.valid
    Network.valid = check
    Network.connection = connection


def create(root):
    # 仅创建新目录。工作树和开发环境与对话隔离，不向测试对话复制源码、凭据或个人数据。
    check_local(root).mkdir()
    media = root/'自制样本'
    media.mkdir()
    with tempfile.TemporaryDirectory(dir=root, prefix='生成中-') as folder:
        samples = Path(folder)/'samples'
        make_media(samples)
        for name in MEDIA:
            shutil.copyfile(samples/name, media/name)
    workspace.configure(root/PROJECT, command(root), rules=RULES)
    (root/'验收步骤.txt').write_text(GUIDE, 'utf-8-sig')


def command(root):
    exe = check_local(Path(sys.executable).with_name('pythonw.exe'))
    if not exe.is_file():
        raise Problem('lab', '当前环境缺少无窗口 Python。')
    return str(exe), '-I', '-B', '-X', 'utf8', str(Path(__file__).resolve()), str(root)


def refresh(root):
    """仅刷新已接入本离线入口的受管文字和技能，保留本人设置、测试记录和素材。"""
    project = check_local(root/PROJECT)
    args = command(root)
    if not check_local(project/workspace.MANIFEST).is_file():
        raise Problem('lab', '请先核对离线验收目录。')
    expected = workspace.render(args, rules=RULES)
    for name in ('.mcp.json', '.codex/config.toml'):
        if workspace.current(project/name) != expected[name]:
            raise Problem('lab', '接入命令不同，不更新此目录。')
    workspace.configure(project, args, rules=RULES)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('mode', choices=['prepare', 'refresh', 'serve', 'inspect', 'drain', 'disconnect'])
    args = parser.parse_args()
    root = check_local(args.root.absolute())
    if args.mode == 'prepare':
        create(root)
        return 0
    if args.mode == 'refresh':
        refresh(root)
        return 0
    if args.mode == 'disconnect':
        workspace.configure(root/PROJECT, command(root), disconnect=True)
        return 0
    enable_lab(root)
    runtime = Runtime(root/'验收记录', root/'验收结果', command(root))
    return dispatch(runtime, [args.mode])


if __name__ == '__main__':
    raise SystemExit(main())
