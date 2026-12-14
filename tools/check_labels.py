"""帮助、README、使用文档、最新的发布说明里用「」写的按钮名、菜单名、帮助标题，源码里真的有吗。

对不上、check_labels_ok.txt 里也没写的，列出来并返回 1：
- 名字写错了、按钮改了名：改文档；
- 本来就不是我们的按钮（别的软件的按钮、系统的提示、文件夹、举的例子）：在 check_labels_ok.txt 里加一行，写清楚是什么。
用法：.venv\\Scripts\\python.exe -X utf8 tools\\check_labels.py"""
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWN = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'check_labels_ok.txt')
sys.path.insert(0, ROOT)
from app import help_guide as hg  # noqa: E402


def read(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return f.read()


def norm(s):
    return re.sub(r'[\s「」『』“”"\'…（）()·：:，,、。？?！!\\]+', '', s)


def src(*pats):
    files = [f for p in pats for f in glob.glob(os.path.join(ROOT, p), recursive=True) if not f.endswith('help_guide.py')]
    whole = '\n'.join(read(f) for f in files)
    return norm(whole) + '\n' + norm(re.sub(r'\$\{[^}]*\}|\{[^{}]*\}', '', whole))      # 原文，再加一份去掉了 {变量} 的


ENTRIES = [e for group in (hg.TOUR, hg.USAGE, hg.FAQ) for e in group]
TITLES = '\n'.join(norm(e['t']) for e in ENTRIES)           # 「见『视频下载很慢』」：帮助里别的条目的标题
PC = src('app/*.py', 'pan/**/*.go') + TITLES
PHONE = src('android/app/src/main/java/com/videodl/app/*.kt', 'android/app/src/main/res/**/*.xml', 'android/app/src/main/AndroidManifest.xml',
            'android/app/src/main/python/*.py', 'app/explain.py', 'app/core.py', 'app/extractors.py', 'app/login_check.py', 'pan/**/*.go') + TITLES


def missing(text, *sides):
    """text 里「」中的字，在给的几端（界面文字）里都找不到的"""
    for label in re.findall(r'「((?:[^「」]|「[^「」]*」)*)」', text):
        for part in re.split(r' ?→ ?', label):              # 「A → B」拆开；带 N、xxx 这类占位的只比前后
            bits = [norm(x) for x in re.split(r'\bN\b|\d+|xxx|x\.y\.z|\*\*', part) if norm(x)]
            if not any(all(b in side for b in bits) for side in sides):
                yield part


def main():
    seen = {}                                               # 对不上的 → 在哪
    for e in ENTRIES:
        for key, sides in (('both', (PC, PHONE)), ('pc', (PC,)), ('phone', (PHONE,))):
            for part in missing(e.get(key) or '', *sides):
                seen.setdefault(part, set()).add(f'帮助「{e["t"]}」' + {'both': '', 'pc': '（电脑）', 'phone': '（手机）'}[key])
    notes = max(glob.glob(os.path.join(ROOT, '发布说明', '*.md')), key=lambda p: [int(x) for x in re.findall(r'\d+', os.path.basename(p))])
    for f in (os.path.join(ROOT, 'README.md'), os.path.join(ROOT, '使用文档', '功能说明.md'), notes):
        for part in missing(read(f), PC, PHONE):
            seen.setdefault(part, set()).add(os.path.basename(f))
    known = {line.split(' = ')[0] for line in read(KNOWN).splitlines() if line.strip() and not line.startswith('#')}
    bad = [x for x in seen if x not in known]
    for part in bad:
        print(f'「{part}」  ← ' + '；'.join(sorted(seen[part])))
    if known - set(seen):
        print('check_labels_ok.txt 里这几条用不着了，可以删掉：' + '、'.join(sorted(known - set(seen))))
    print(f'{len(bad)} 个对不上' if bad else f'都对得上（{len(seen)} 个不是软件里的按钮，写在 check_labels_ok.txt 里）')
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
