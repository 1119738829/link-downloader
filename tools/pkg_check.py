"""发布前拆开三个安装包查一遍：里面的代码是不是现在这份、有没有不该带出去的东西。

用法：.venv\\Scripts\\python.exe -X utf8 tools\\pkg_check.py [版本号，默认是 app/__init__.py 里的] [--dir 安装位置]
退出码：有问题 1，没问题 0

- 安卓包：解开里面的 Python（Chaquopy 的 .imy 也是 zip），和项目里的源码编译出来的比；
- 电脑免安装版：和 dist\\链接解析下载器 一个字节一个字节比；exe 里打包的 Python 模块也和源码比；
- 全部内容里找：密钥、用户名、邮箱、手机编号和型号、私人分享链接、测试用的假地址（规则见 no_leak.py）、测试代码。
安装版（setup.exe）拆不开：装到电脑上以后，用 --dir 安装位置 和 dist 里的比。"""
import io
import marshal
import os
import re
import sys
import types
import zipfile

import no_leak
from no_leak import ROOT

NOW = re.search(r"APP_VERSION = '([\d.]+)'", open(os.path.join(ROOT, 'app', '__init__.py'), encoding='utf-8').read()).group(1)
VER = next((a for a in sys.argv[1:] if re.fullmatch(r'\d+\.\d+\.\d+', a)), NOW)
DIST = os.path.join(ROOT, 'dist')
FOLDER = os.path.join(DIST, '链接解析下载器')
# 别人的东西里本来就有的：yt-dlp 各网站公开的网页 key、OpenSSL 里的「BEGIN PRIVATE KEY」字样
OTHERS = re.compile(r'yt_dlp[./]extractor|ffmpeg/av|Qt6Network|Cryptodome|/libcrypto|/libssl')
try:
    rules, links = no_leak.rules(), {k.encode() for k in no_leak.private_links()}
except no_leak.NoList as e:
    sys.exit(f'没法查：{e}')
for name in ('op.serial', 'mi.serial'):         # 测真机时记下来的手机编号，在的话也查
    p = os.path.join(no_leak.NOTES, '测试脚本', '真机', name)
    if os.path.exists(p):
        links.add(no_leak.read(p).strip().encode())
pats = {k: re.compile(v.encode()) for k, v in {**rules, '测试代码': r'PhoneOfflineTest|fake_captcha|class FragFixTest'}.items()}
found, notes = [], []


def look(where, data):
    for what, p in pats.items():
        m = p.search(data)
        if m and not (what == '密钥' and OTHERS.search(where)):
            found.append(f'{where}  {what}  {"" if what in ("密钥", "登录信息") else m.group(0)[:60]}')
    for k in links:
        if len(k) >= 8 and k in data:
            found.append(f'{where}  私人的东西 …{k[-3:].decode("utf-8", "replace")}')


def flat(code):
    """把编译好的代码摊平成能比较的样子（去掉文件名、行号；集合常量的顺序每次都不一样，排好再比）"""
    def one(c):
        if isinstance(c, types.CodeType):
            return flat(c)
        return repr(sorted(c, key=repr)) if isinstance(c, frozenset) else repr(c)
    return code.co_name, code.co_code, tuple(one(c) for c in code.co_consts), code.co_names


def texts(code, out):
    out.append(code.co_filename)
    for c in code.co_consts:
        if isinstance(c, types.CodeType):
            texts(c, out)
        else:
            out.append(repr(c) if not isinstance(c, str) else c)
    return out


def walk_zip(where, data, seen):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if n.endswith('/'):
                continue
            b = z.read(n)
            path = f'{where}!{n}'
            if n.endswith(('.imy', '.zip', '.jar')) and b[:2] == b'PK':
                walk_zip(path, b, seen)
                continue
            look(path, b)
            seen[path] = b


def same_source(tag, got, src):
    """got：包里那个模块的代码；src：项目里的源码文件"""
    with open(src, encoding='utf-8') as f:
        want = compile(f.read(), got.co_filename, 'exec', dont_inherit=True, optimize=0)
    ok = flat(want) == flat(got)
    if not ok:
        found.append(f'{tag}  和源码不一样：{os.path.relpath(src, ROOT)}')
    return ok


def check_apk(path):
    seen = {}
    walk_zip(os.path.basename(path), open(path, 'rb').read(), seen)
    py = [k for k in seen if 'app.imy!' in k]
    same = 0
    for k in py:
        rel = k.split('app.imy!', 1)[1]
        src = None
        stem = rel[:-4] + '.py' if rel.endswith('.pyc') else rel
        for base in (os.path.join(ROOT, 'android', 'app', 'src', 'main', 'python'), ROOT):
            if os.path.exists(os.path.join(base, stem)):
                src = os.path.join(base, stem)
                break
        if not src:
            notes.append(f'安卓包里的 {rel} 在源码里没有')
            continue
        if rel.endswith('.pyc'):
            try:
                code = marshal.loads(seen[k][16:])
                same += same_source('安卓包', code, src)
            except (ValueError, EOFError, TypeError) as e:
                notes.append(f'安卓包里的 {rel} 读不出来：{e}')
        else:
            a, b = seen[k].replace(b'\r\n', b'\n'), open(src, 'rb').read().replace(b'\r\n', b'\n')
            same += a == b
            if a != b:
                found.append(f'安卓包  和源码不一样：{rel}')
    print(f'安卓包：{len(seen)} 个文件；自己的 Python {len(py)} 个，{same} 个和源码一致')


def check_exe(folder):
    from PyInstaller.archive.readers import CArchiveReader
    exe = os.path.join(folder, 'LinkDownloader.exe')
    arch = CArchiveReader(exe)
    n = same = 0
    for name, entry in arch.toc.items():
        if entry[-1] in ('s', 'm', 'M'):
            data = arch.extract(name)
            look(f'exe!{name}', data if isinstance(data, bytes) else repr(data).encode())
    pyz = arch.open_embedded_archive(next(k for k in arch.toc if k.endswith('.pyz')))
    for name in pyz.toc:
        code = pyz.extract(name)
        if not isinstance(code, types.CodeType):
            continue
        n += 1
        look(f'exe!{name}', '\0'.join(texts(code, [])).encode('utf-8', 'replace'))
        src = os.path.join(ROOT, *name.split('.'))
        src = src + '.py' if os.path.exists(src + '.py') else os.path.join(src, '__init__.py')
        if name.split('.')[0] == 'app':
            if os.path.exists(src):
                same += same_source('电脑版', code, src)
            else:
                found.append(f'电脑版  源码里没有 {name}')
    mine = {f[:-3] for f in os.listdir(os.path.join(ROOT, 'app')) if f.endswith('.py') and f != '__init__.py'}
    miss = sorted(mine - {k.split('.')[1] for k in pyz.toc if k.startswith('app.')})
    print(f'电脑版 exe：{n} 个 Python 模块；app 里 {len(mine) + 1} 个源文件，{same} 个和源码一致；没打包的：{miss}')


def tree(folder):
    out = {}
    for d, _s, fs in os.walk(folder):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, folder).replace('\\', '/')] = p
    return out


def check_zip(path):
    want, n = tree(FOLDER), 0
    with zipfile.ZipFile(path) as z:
        names = [x for x in z.namelist() if not x.endswith('/')]
        top = names[0].split('/')[0] + '/'
        for x in names:
            rel = x[len(top):] if x.startswith(top) else x
            b = z.read(x)
            look(f'zip!{rel}', b)
            if rel not in want or open(want[rel], 'rb').read() != b:
                found.append(f'免安装版  和 dist 文件夹不一样：{rel}')
            n += 1
        miss = set(want) - {x[len(top):] for x in names}
        if miss:
            found.append(f'免安装版  少了：{sorted(miss)[:5]}')
    print(f'免安装版：{n} 个文件，和 dist 文件夹比过')


def check_dir(folder):
    """装好的那份和 dist 里的一样不一样"""
    want, got = tree(FOLDER), tree(folder)
    diff = [k for k in want if k not in got or open(want[k], 'rb').read() != open(got[k], 'rb').read()]
    print(f'{folder}：应有 {len(want)} 个文件，{len(want) - len(diff)} 个一样；多出来的 {sorted(set(got) - set(want))[:8]}')
    if diff:
        found.append(f'{folder} 不一样：{diff[:5]}')


if '--dir' in sys.argv:
    check_dir(sys.argv[sys.argv.index('--dir') + 1])
else:
    check_apk(os.path.join(DIST, 'installer', f'LinkDownloader-{VER}-android.apk'))
    check_zip(os.path.join(DIST, 'installer', f'LinkDownloader-{VER}-windows.zip'))
    check_exe(FOLDER)
for x in notes:
    print('·', x)
print('有问题：' if found else '没有问题')
for x in found[:60]:
    print('  ', x)
sys.exit(bool(found))
