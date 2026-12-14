"""要公开的东西里有没有不该带出去的：密钥、登录信息、私人的分享链接、本机用户名、手机型号、邮箱、测试用的假地址。

用法：.venv\\Scripts\\python.exe -X utf8 tools\\no_leak.py
      查要进仓库的全部文件（git 管的 + 没有忽略的新文件），查到就列出来、返回 1。打好的安装包用 pkg_check.py 查，规则也是这一份。

私人的字样不能写在这里（这个文件是公开的），从「开发交接」里读，那个文件夹不进仓库：
- 私人字样.txt：一行一条「名字 = 正则」；
- 测试链接汇总.md、测试素材/*.txt、根目录的 test*.txt：里面的分享编号。
读不到就报错停下，不会当成「没有问题」。"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOTES = os.path.join(ROOT, '开发交接')
RULES = {               # 谁的东西里都不该有的，写在这里没关系
    '密钥': r'\b\d{8,10}:[A-Za-z0-9_-]{35}\b|\bgh[pousr]_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|AIza[0-9A-Za-z_-]{35}|\bsk-[A-Za-z0-9-]{20,}',
    '登录信息': r'\b(?:SESSDATA|auth_token|sessionid|BDUSS|STOKEN|ct0)=[A-Za-z0-9%_-]{16,}',
    '测试用的地址': r'127\.0\.0\.1:18080',
}
SHARE = r'(?:/s/|/sph/|/123pan/|/file/|v\.douyin\.com/)([A-Za-z0-9_-]{8,})'


class NoList(Exception):
    """私人字样的清单读不到，没法查"""


def read(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return f.read()


def rules():
    """全部规则：{名字: 正则}"""
    path = os.path.join(NOTES, '私人字样.txt')
    if not os.path.isfile(path):
        raise NoList(f'没有 {path}，不知道哪些是私人的字样（要写什么见 tools/no_leak.py 开头）')
    mine = {}
    for line in read(path).splitlines():
        if line.strip() and not line.startswith('#'):
            name, _, pattern = line.partition('=')
            mine[name.strip()] = pattern.strip()
    if not mine or '' in mine.values():
        raise NoList(f'{path} 是空的，或者有一行没写全（一行一条「名字 = 正则」）')
    return {**RULES, **mine}


def private_links():
    """用户自己的测试链接里的分享编号：代码、安装包、文档里都不能出现"""
    whole = os.path.join(NOTES, '测试链接汇总.md')
    if not os.path.isfile(whole):
        raise NoList(f'没有 {whole}，不知道哪些是私人的分享链接')
    files = [whole] + [os.path.join(ROOT, f) for f in os.listdir(ROOT) if re.fullmatch(r'test.*\.txt', f)]
    for d, _s, fs in os.walk(os.path.join(NOTES, '测试素材')):
        files += [os.path.join(d, f) for f in fs if f.endswith('.txt')]
    return {k for f in files for k in re.findall(SHARE, read(f))}


def published():
    """要进仓库的文件：git 管的 + 没有忽略的新文件（相对路径）"""
    out = subprocess.run(['git', '-C', ROOT, '-c', 'core.quotepath=false', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                         capture_output=True, check=True).stdout.decode('utf-8')
    return [f for f in sorted(set(out.split('\0'))) if f and os.path.isfile(os.path.join(ROOT, f))]


def check(names):
    """查项目里的这些文件（图片、字体这类不是文字的跳过），返回 ['文件:行号  什么', …]"""
    pats, links, bad = {k: re.compile(v) for k, v in rules().items()}, private_links(), []
    for f in names:
        with open(os.path.join(ROOT, f), 'rb') as g:
            b = g.read()
        if b'\0' in b[:8000]:
            continue
        s = b.decode('utf-8', 'replace')
        for what, p in pats.items():
            bad += [f'{f}:{s.count(chr(10), 0, m.start()) + 1}  {what}' for m in p.finditer(s)]
        bad += [f'{f}  私人的分享链接 …{k[-4:]}' for k in links if k in s]
    return bad


def main():
    names = published()
    try:
        bad = check(names)
    except NoList as e:
        sys.exit(f'没法查：{e}')
    if bad:
        sys.exit(f'有 {len(bad)} 处不该公开的东西：\n  ' + '\n  '.join(bad))
    print(f'{len(names)} 个文件，没有不该公开的东西')


if __name__ == '__main__':
    main()
