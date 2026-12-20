"""本地智能体独立构建。输出到新的目录，不接触正式版构建、签名、上传和更新流程。"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import distributions
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from link_agent.launcher import ACTIONS, LOGIN_ACTIONS  # noqa: E402
from link_agent.runtime import check_local  # noqa: E402
from link_agent.youtube_runtime import LICENSE_HASH, checked, verify_js  # noqa: E402


def file_hash(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def check_dependencies():
    if sys.platform != 'win32' or sys.version_info[:2] != (3, 13) or sys.base_prefix == sys.prefix:
        raise SystemExit('请在 Windows 独立的 Python 3.13 虚拟环境构建。')
    installed = {canonicalize_name(d.name): d for d in distributions() if d.name}
    required = {}
    for line in (ROOT/'constraints-agent.txt').read_text('utf-8').splitlines():
        if line and not line.startswith('#'):
            req = Requirement(line)
            name = canonicalize_name(req.name)
            if name not in installed or not req.specifier.contains(installed[name].version):
                raise SystemExit(f'构建依赖不匹配，请核对 {req.name}。')
            required[name] = installed[name]
    if set(installed) - set(required) - {'pip'}:
        raise SystemExit('构建环境带有额外的软件包，请用全新的专用虚拟环境。')
    return required


def media_tools(target=None):
    manifest = json.loads((ROOT / 'tools/ffmpeg.json').read_bytes())
    for name, digest in manifest['sha256'].items():
        if Path(name).name != name:
            raise SystemExit('媒体组件文件名异常。')
        source = check_local(ROOT/'ffmpeg'/name)
        if file_hash(source) != digest:
            raise SystemExit(f'媒体组件校验失败 {name}')
        if target:
            target.mkdir(exist_ok=True)
            dest = target / name
            shutil.copyfile(source, dest)
            if file_hash(dest) != digest:
                raise SystemExit(f'构建后的媒体组件校验失败 {name}')


def notices(folder, packages):
    out = folder / '许可'
    out.mkdir()
    shutil.copyfile(ROOT / 'LICENSE', out / 'LinkDownloader.txt')
    shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', out / 'Python.txt')
    shutil.copyfile(ROOT / 'constraints-agent.txt', out / '构建依赖.txt')
    for name, package in packages.items():
        dest = out / name
        dest.mkdir()
        for path in package.files or []:
            if '.dist-info/' in str(path) and any(k in path.name.lower() for k in ('licen', 'copy', 'notice')):
                src = package.locate_file(path)
                shutil.copyfile(src, dest / path.name)
        if not any(dest.iterdir()):
            raise SystemExit(f'请核对 {name} 的许可证。')


def main():
    packages = check_dependencies()
    media_tools()
    import yt_dlp_ejs.yt.solver as solver
    deno = ROOT/'build/agent-deno'
    runtime = verify_js(deno, Path(solver.__file__).parent)
    license_file = checked(deno/'LICENSE.md', LICENSE_HASH)
    tmp = check_local(ROOT/'build/agent-pack')
    tmp.mkdir(exist_ok=True, parents=True)
    work = Path(tempfile.mkdtemp(prefix='stage-', dir=tmp))
    parent = check_local(ROOT / 'dist')
    parent.mkdir(exist_ok=True)
    output = parent / ('智能体本地测试-' + work.name[6:])
    if output.exists():
        raise SystemExit('输出位置已经存在。')
    print('工作目录', work, flush=True)
    env = dict(os.environ, YTDLP_NO_PLUGINS='1', PYINSTALLER_CONFIG_DIR=str(work / 'cache'))
    subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', '-m', 'PyInstaller', '--log-level', 'WARN',
                    '--workpath', work/'work', '--distpath', work/'dist', ROOT/'agent.spec'],
                   check=True, cwd=ROOT, env=env)
    folder = work/'dist/LinkDownloaderAgent'
    media_tools(folder/'_internal/ffmpeg')
    notices(folder, packages)
    target = folder/'_internal/runtime'
    target.mkdir()
    shutil.copyfile(runtime, target/'deno.exe')
    shutil.copyfile(license_file, folder/'许可/Deno.txt')
    verify_js(target, folder/'_internal/yt_dlp_ejs/yt/solver')
    guide = (ROOT / '使用文档/智能体快速开始.md').read_text('utf-8').splitlines()
    plain = '\n'.join(line.lstrip('# ') for line in guide if not line.startswith('> '))
    (folder / '先读我.txt').write_text(plain.replace('\n\n\n', '\n\n').strip() + '\n', encoding='utf-8-sig')
    exe = folder / 'LinkDownloaderAgent.exe'
    for name in {**ACTIONS, **LOGIN_ACTIONS}:
        shutil.copyfile(exe, folder / f'{name}.exe')
    exe.unlink()
    records = []
    for path in sorted(folder.rglob('*')):
        if not path.is_file():
            continue
        if (path.suffix.lower() in ('.key', '.pfx', '.p12', '.db', '.log', '.sqlite')
                or path.name.lower().startswith(('pyside', 'qt6', 'pan-engine', 'linkdownloader.exe'))
                or path.name in ('cookies.txt', 'config.json', '.mcp.json', 'host.py', 'mock_sites.py')):
            raise SystemExit('测试包出现不应收录的文件。')
        records.append(file_hash(path) + '  ' + path.relative_to(folder).as_posix())
    (folder/'文件校验.sha256').write_text('\n'.join(records) + '\n', encoding='utf-8')
    os.rename(folder, output)
    print('已生成未签名的本地测试包', output)
    print('仅供本机验收。未设置任何客户端权限，未启动下载进程。')


if __name__ == '__main__':
    main()
