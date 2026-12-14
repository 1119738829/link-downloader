"""发布前检查：不联网就能查的，一条命令全跑一遍，有一项不过就返回 1。

用法：.venv\\Scripts\\python.exe -X utf8 tools\\release_check.py [名字…] [--list] [--race] [--net]
  不写名字 = 全部；只跑几项就写名字里的几个字（「go」= 名字里带 Go 的）。--list 看有哪些
  --race   Go 的测试加上竞争检查（PATH 里要有 gcc，慢几倍）
  --net    README 和使用文档里外面的网址也真的打开看

每一项的完整输出在 %TEMP%\\vd_check\\ 里。缺了要用的东西（Go、Java、安卓 SDK、pyflakes……）算不过，不会悄悄跳过。
以后加了新的检查，接进下面的 checks()。安装包打好以后，用 pkg_check.py 查安装包。"""
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS = os.path.join(tempfile.gettempdir(), 'vd_check')
TAGS = ['-tags', 'nowebtorrent,purego_utp']             # 和正式编译一样的标签
LIMIT = 30 * 60                                         # 一项最多跑几秒
EARLY = re.compile(r'e: |.+ > .+ FAILED$|\s+(java\.lang\.AssertionError|org\.junit\.\w+): ')        # Gradle 把真正的错写在很前面


def checks(race=False, net=False):
    """名字 → (命令, 在哪个文件夹里跑, 多加的环境变量)"""
    def py(*a, **env):
        return [sys.executable, '-X', 'utf8', *a], '.', env or {'VD_FULL': '1'}           # 少装了东西的测试不许跳过

    def go(*a, **env):
        return ['go', a[0], *TAGS, *a[1:], './...'], 'pan', env

    def gradle(*a):         # --no-daemon：用完就退，不去碰别处正在用的；--continue：一样不过，后面的照样跑完
        name = 'gradlew.bat' if os.name == 'nt' else 'gradlew'
        return ([os.path.join(ROOT, 'android', name), *a, '--continue', '--no-daemon', '--console=plain'], 'android',
                {'GRADLE_OPTS': '-Dstdout.encoding=UTF-8 -Dstderr.encoding=UTF-8', **java()})
    return {
        '两端一致性': py('tools/test_consistency.py'),
        '没用到的变量和拼错的名字': py('-m', 'pyflakes', 'app', 'tools', 'android/app/src/main/python', 'main.py'),
        '不该公开的东西': py('tools/no_leak.py'),
        'README 和使用文档': py('tools/check_readme.py', *['--net'] * net),
        '按钮名': py('tools/check_labels.py'),
        '核心离线测试': py('tools/test_core_offline.py'),
        '核心离线测试（像 GitHub 那样少装东西）': py('tools/test_core_offline.py', VD_BARE='1'),
        '软件更新测试': py('tools/test_app_update.py'),
        '审计用例': py('tools/test_audit_281.py'),
        '主窗口冒烟测试': py('tools/test_gui_smoke.py'),
        'Go 格式': py('tools/check_gofmt.py'),
        'Go vet': go('vet'),
        'Go vet（安卓）': go('vet', GOOS='android', GOARCH='arm64'),
        'Go 测试': go('test', *['-race'] * race, **({'CGO_ENABLED': '1', 'CC': 'gcc'} if race else {})),
        '安卓编译、代码检查、单元测试': gradle(':app:compileDebugKotlin', ':app:lintDebug', ':app:testDebugUnitTest', '--rerun'),
    }


def java():
    """编译安卓要的 Java：自己设了 JAVA_HOME、PATH 里有 java 就用那个，不然用 Android Studio 自带的"""
    if not os.environ.get('JAVA_HOME') and not shutil.which('java') and os.name == 'nt':
        import winreg
        with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Android Studio') as k:
            return {'JAVA_HOME': os.path.join(winreg.QueryValueEx(k, 'Path')[0], 'jbr')}
    return {}


def environment(more):
    """代理去掉：测试用的是本机的假服务器，走代理就连不上了"""
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith('_PROXY')}
    return {**env, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8', **more}


def summary(text):
    """从输出里挑一句话"""
    broken = re.findall(r"^Execution failed for task '([^']+)'", text, re.M)                 # Gradle 的
    if broken:
        return '没过的：' + '、'.join(dict.fromkeys(broken))
    tests = re.findall(r'^Ran (\d+) tests? in', text, re.M)
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    if tests:
        end = next((x for x in reversed(lines) if re.match(r'(OK|FAILED)\b', x)), '没有跑完')
        return f'{tests[-1]} 个测试，{end}'
    packages = re.findall(r'^ok\s', text, re.M)
    return f'{len(packages)} 个包' if packages else lines[-1][:90] if lines else ''


def run(name, cmd, folder, env):
    """返回 (过没过, 一句话, 日志)"""
    log = os.path.join(LOGS, re.sub(r'\W+', '_', name) + '.log')
    with open(log, 'wb') as f:                              # 写进文件，不接管道：有的工具会留下后台进程占着管道，永远读不完
        try:
            code = subprocess.run(cmd, cwd=os.path.join(ROOT, folder), env=environment(env), stdin=subprocess.DEVNULL,
                                  stdout=f, stderr=subprocess.STDOUT, timeout=LIMIT).returncode
        except FileNotFoundError:
            code, why = -1, f'没有找到 {cmd[0]}：装好，把它的文件夹加到 PATH'
        except subprocess.TimeoutExpired:
            code, why = -1, f'{LIMIT // 60} 分钟还没跑完，不等了'
        if code == -1:
            f.seek(0, os.SEEK_END)
            f.write(f'\n{why}\n'.encode())
    with open(log, encoding='utf-8', errors='replace') as f:
        text = f.read()
    return code == 0, summary(text), log


def main():
    args = sys.argv[1:]
    todo = checks('--race' in args, '--net' in args)
    if '--list' in args:
        return print('\n'.join(todo))
    words = [a.lower() for a in args if not a.startswith('--')]
    unknown = [a for a in args if a.startswith('--') and a not in ('--race', '--net')] + [w for w in words if not any(w in n.lower() for n in todo)]
    if unknown:
        sys.exit(f'不认识：{"、".join(unknown)}。有这些：{"、".join(todo)}')
    todo = {n: c for n, c in todo.items() if not words or any(w in n.lower() for w in words)}
    os.makedirs(LOGS, exist_ok=True)
    failed, start = [], time.monotonic()
    for name, (cmd, folder, env) in todo.items():
        print(f'{name} …', end=' ', flush=True)
        t = time.monotonic()
        ok, said, log = run(name, cmd, folder, env)
        print(f'{"过" if ok else "不过！！"}  {said}（{time.monotonic() - t:.0f} 秒）', flush=True)
        if not ok:
            failed.append(name)
            with open(log, encoding='utf-8', errors='replace') as f:
                lines = f.readlines()
            show = [x for x in lines[:-25] if EARLY.match(x)][:30] + lines[-25:]
            print(''.join('    ' + x for x in show).rstrip() + f'\n    完整的输出：{log}', flush=True)
    print(f'\n{len(todo)} 项，{len(todo) - len(failed)} 项过，用了 {(time.monotonic() - start) / 60:.1f} 分钟。日志在 {LOGS}')
    if failed:
        sys.exit('没过的：' + '、'.join(failed))


if __name__ == '__main__':
    main()
