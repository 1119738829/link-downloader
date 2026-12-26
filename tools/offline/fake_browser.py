"""假的浏览器程序，给 browser.Browser 的测试用：像 Edge 一样占住配置目录、给出调试端口，不联网、没有窗口。
--fake-relaunch：像被系统加了兼容性设置的 Edge，自己重开一次，最初那个马上退出；--fake-slow=秒：多久才给出端口；
--fake-linger=秒：叫它关了以后多久才退出；--fake-deaf：叫它关也不关。启动时收到的参数和环境变量记在配置目录的 seen.json"""
import ctypes
import json
import os
import subprocess
import sys
import time

args = dict((a[2:].split('=', 1) + [''])[:2] for a in sys.argv[1:] if a.startswith('--'))
folder = args['user-data-dir']
if 'fake-relaunch' in args:
    subprocess.Popen([sys.executable, __file__, *[a for a in sys.argv[1:] if a != '--fake-relaunch']], creationflags=0x08000000)
    sys.exit()
k32 = ctypes.WinDLL('kernel32')
k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
k32.CreateFileW.restype = ctypes.c_void_p
# 和真的浏览器一样：别人打不开、删不掉，退出时系统自己删
if k32.CreateFileW(os.path.join(folder, 'lockfile'), 0x40000000, 0, None, 2, 0x04000080, None) == ctypes.c_void_p(-1).value:
    sys.exit()                      # 已经有一个开着：把网址交给它就退出
with open(os.path.join(folder, 'seen.json'), 'w', encoding='utf-8') as f:
    json.dump({'args': sys.argv[1:], 'layer': os.environ.get('__COMPAT_LAYER'), 'pid': os.getpid()}, f)
time.sleep(float(args.get('fake-slow') or 0))

from websockets.sync.server import serve  # noqa: E402 - 先占住目录，再花时间装这个


def talk(ws):
    for raw in ws:
        m = json.loads(raw)
        out = {'processInfo': [{'type': 'GPU', 'id': 1}, {'type': 'browser', 'id': os.getpid()}]} if m['method'] == 'SystemInfo.getProcessInfo' else {}
        ws.send(json.dumps({'id': m['id'], 'result': out}))
        if m['method'] == 'Browser.close' and 'fake-deaf' not in args:
            time.sleep(float(args.get('fake-linger') or 0))
            os._exit(0)


with serve(talk, '127.0.0.1', 0) as server:
    with open(os.path.join(folder, 'DevToolsActivePort'), 'w', encoding='utf-8') as f:
        f.write(f'{server.socket.getsockname()[1]}\n/devtools/browser/x')
    server.serve_forever()
