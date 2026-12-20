"""只供自动化测试。例外仅限本轮自制站点，正式入口和构建不带这个参数。"""
import sys
from pathlib import Path

if __name__ == '__main__':
    script = Path(__file__).resolve()
    sys.path.insert(0, str(script.parents[2]))
    from link_agent.entry import dispatch
    from link_agent.runtime import Runtime
    from tools.agent_tests.mock_sites import install

    port, sandbox = sys.argv[1:3]
    base = Path(sandbox).resolve()
    runtime = Runtime(base / 'db', base / 'files',
                      (sys.executable, '-I', '-B', str(script), port, str(base)),
                      sample_origin=f'http://127.0.0.1:{int(port)}')
    install(runtime.sample_origin)
    if sys.argv[3:] in (['drain'], ['independent']):
        from tools.agent_tests import faults
        faults.install(base)
    if sys.argv[3:] == ['serve'] and (base/'disconnect-once').is_file():
        from tools.agent_tests import faults
        faults.disconnect_server(base)
    raise SystemExit(dispatch(runtime, sys.argv[3:], package=base / '程序'))
