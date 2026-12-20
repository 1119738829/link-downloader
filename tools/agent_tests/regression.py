"""在临时用户目录运行桌面版随附的离线回归套件。请在 Windows 的完整独立开发环境使用。"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from link_agent.runtime import check_local
from tools.agent_tests.clients import isolated_env
from tools.agent_tests.fixture import NO_WINDOW, ROOT

SUITES = ('consistency', 'core_offline', 'app_update', 'kernel', 'audit_281', 'gui_smoke')


def run_suite(suite, report, paths):
    script = check_local(ROOT / 'tools' / f'test_{suite}.py')
    log = report / f'{suite}.log'
    with tempfile.TemporaryDirectory(dir=report, prefix='隔离环境-') as directory:
        env = isolated_env(Path(directory))
        env['PATH'] = os.pathsep.join([str(Path(sys.executable).parent), env['PATH'], *paths])
        env.update(QT_QPA_PLATFORM='offscreen', PYTHONIOENCODING='utf-8')
        with log.open('xb') as output:
            proc = subprocess.run([sys.executable, '-B', '-X', 'utf8', script], cwd=ROOT, env=env,
                                  stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                  creationflags=NO_WINDOW, timeout=1500)
    text = log.read_text('utf-8', errors='replace')
    count = re.search(r'(?m)^Ran ([0-9]+) tests? in ', text)
    status = re.search(r'(?m)^OK(\s*\(.*\))?$', text)
    if proc.returncode or not count or not status:
        raise RuntimeError('需要检查套件记录')
    print(suite, count[1], status[0].strip(), flush=True)
    return int(count[1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--only', choices=SUITES, nargs='+', help='只运行列出的套件，省略时运行全部六套')
    args = parser.parse_args()
    if not __debug__ or sys.platform != 'win32' or sys.prefix == sys.base_prefix:
        parser.error('请在独立的 Windows 开发虚拟环境中启用断言运行。')
    paths = []
    for name in ('git.exe', 'node.exe', 'go.exe'):
        executable = shutil.which(name)
        if executable:
            paths.append(str(Path(executable).parent))
        else:
            print('未找到', name, '，依赖该工具的检查可能失败。')
    parent = check_local(ROOT/'build')
    parent.mkdir(exist_ok=True)
    report = Path(tempfile.mkdtemp(prefix='regression-', dir=parent))
    print('本轮独立记录', report.relative_to(ROOT), flush=True)
    total, failed = 0, []
    for suite in dict.fromkeys(args.only or SUITES):
        try:
            total += run_suite(suite, report, paths)
        except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
            print(suite, '未通过', type(exc).__name__, '请查看本轮同名日志。', flush=True)
            failed.append(suite)
    print('通过的套件共运行', total, '项。未通过的套件', len(failed))
    return int(bool(failed))


if __name__ == '__main__':
    sys.exit(main())
