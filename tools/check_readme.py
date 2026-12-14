"""查 README.md 和 使用文档/*.md：链接、图片、锚点都有效，三节条款和线上一字不差，README 不超过 150 行。
用法：.venv\\Scripts\\python.exe -X utf8 tools\\check_readme.py [--net]     （--net 连外面的网址也真的打开看）
退出码：有问题 1，没问题 0"""
import glob
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.help_guide import anchor  # noqa: E402

SAME = ('使用条款与免责声明', '权利人联系', '许可证')      # 用户说过一字不改
ROBOT = {'https://claude.ai'}          # 不让脚本打开（403），浏览器里是好的
OLD = r'\d\.\d(?:\.\d)? 起[）)，。、：]|（\d\.\d 起|别用 Edge|不要用 Edge|赞助'      # 不该再有的说法
bad = []


def read(p):
    return open(p, encoding='utf-8').read().replace('\r\n', '\n')


def plain(text):
    """去掉代码块，免得把里面的 # 当标题、把示例当链接"""
    return re.sub(r'^```.*?^```', '', text, flags=re.S | re.M)


def anchors(text):
    seen, out = {}, set()
    for t in re.findall(r'^#{1,6} (.+?)\s*$', plain(text), re.M):
        a = anchor(re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', t).replace('`', '').replace('*', ''))
        n = seen.get(a, 0)
        seen[a] = n + 1
        out.add(a if n == 0 else f'{a}-{n}')
    return out


def section(text, title):
    m = re.search(rf'^## {re.escape(title)}\n(.*?)(?=^## |\Z)', text, re.S | re.M)
    return m.group(1).strip('\n') if m else None


files = [os.path.join(ROOT, 'README.md')] + sorted(glob.glob(os.path.join(ROOT, '使用文档', '*.md')))
text = {f: read(f) for f in files}
outside, count = {}, 0
for f in files:
    name = os.path.relpath(f, ROOT)
    for m in re.finditer(r'(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(([^)\s]+)\)', re.sub(r'`[^`\n]*`', '', plain(text[f]))):
        img, label, url = m.groups()
        count += 1
        if url.startswith(('http://', 'https://')):
            outside.setdefault(url, name)
            continue
        if url.startswith('mailto:'):
            continue
        path, _, frag = urllib.parse.unquote(url).partition('#')
        target = os.path.normpath(os.path.join(os.path.dirname(f), path)) if path else f
        if not os.path.exists(target):
            bad.append(f'{name}：[{label}] 指向的文件不存在：{path}')
            continue
        if subprocess.run(['git', '-C', ROOT, 'check-ignore', '-q', target]).returncode == 0:
            bad.append(f'{name}：[{label}] 指向的文件被 .gitignore 忽略，网上看不到：{path}')
        if frag and frag not in anchors(text.get(target) or read(target)):
            bad.append(f'{name}：[{label}] 的锚点没有对应的标题：#{frag}')
    for i, line in enumerate(text[f].split('\n'), 1):
        if name != os.path.join('使用文档', '新手帮助.md') and re.search(OLD, line):
            bad.append(f'{name}:{i} 有过时的说法：{line.strip()[:80]}')

lines = text[files[0]].count('\n')
if lines > 150:
    bad.append(f'README 有 {lines} 行，超过 150')
online = subprocess.run(['git', '-C', ROOT, 'show', 'origin/main:README.md'], capture_output=True, check=True).stdout.decode('utf-8').replace('\r\n', '\n')
for t in SAME:
    if section(online, t) != section(text[files[0]], t) or not section(online, t):
        bad.append(f'「{t}」和线上的不一样')
whole = '\n'.join(text.values())
for t in ('平台支持说明', '希望支持其他平台？'):
    s = section(online, t)
    if s and s not in whole:
        bad.append(f'「{t}」的原文没有整段留在使用文档里')

if '--net' in sys.argv:
    for url, where in outside.items():
        if '127.0.0.1' in url:
            continue
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=25) as r:
                code = r.status
        except Exception as e:  # noqa: BLE001
            code = getattr(e, 'code', None) or f'{type(e).__name__}: {e}'
        print('  ', code, url)
        if code != 200 and not (url in ROBOT and code == 403):
            bad.append(f'{where}：打不开 {url}（{code}）')
print(f'README {lines} 行；一共 {count} 个链接和图片，外面的网址 {len(outside)} 个')
print('\n'.join(bad) if bad else '没有问题')
sys.exit(bool(bad))
