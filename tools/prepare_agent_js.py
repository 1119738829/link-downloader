"""构建前手动准备 Windows x64 YouTube 依赖。普通用户的解析过程不调用本脚本。"""
import hashlib
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from link_agent.runtime import check_local  # noqa: E402
from link_agent.youtube_runtime import (DENO_ASSET, DENO_HASH, DENO_VERSION, LICENSE_HASH,  # noqa: E402
                                        ZIP_HASH, checked)


def verify(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise SystemExit('依赖文件校验失败，已停止。')
    return data


def fetch(url, size, digest):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=60) as reply:
        if not reply.geturl().startswith('https://'):
            raise SystemExit('需要 HTTPS。')
        return verify(reply.read(size + 1), digest)


def main():
    folder = check_local(ROOT / 'build' / 'agent-deno')
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in [('LICENSE.md', LICENSE_HASH), ('deno.exe', DENO_HASH)]:
        path = check_local(folder / name)
        if path.exists():
            checked(path, expected)
            continue
        if name == 'deno.exe':
            archive = fetch(f'https://github.com/denoland/deno/releases/download/{DENO_VERSION}/{DENO_ASSET}',
                            48_000_000, ZIP_HASH)
            with zipfile.ZipFile(io.BytesIO(archive)) as z:
                data = verify(z.read(name), expected)
        else:
            data = fetch(f'https://raw.githubusercontent.com/denoland/deno/{DENO_VERSION}/LICENSE.md',
                         8192, expected)
        with path.open('xb') as f:
            f.write(data)
        checked(path, expected)
    print('Deno', DENO_VERSION, '已核验')


if __name__ == '__main__':
    main()
