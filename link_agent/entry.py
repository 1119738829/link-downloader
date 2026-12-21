"""命令入口只接受固定模式。MCP 标准输出保留给协议，解析器输出由父进程检查。"""
import json
import logging
import re
import subprocess
import sys

from .runtime import Problem

MAX_RESULT = 8 * 1024 * 1024


def parse_timeout(text):
    # 多链接共用端到端上限。保留余量给客户端 180 秒的工具时限。
    if len(re.findall(r'https?://|(?<!\w)BV[\w]{10}\b', text, re.I)) > 1:
        return 135
    if re.search(r'\b(?:youtube(?:-nocookie)?\.com|youtu\.be)\b', text, re.I):
        return 90
    if re.search(r'\b(?:tiktokv?|(?:ies)?douyin)\.com\b', text, re.I):
        return 75
    return 42


def encode_result(answer, limit=MAX_RESULT):
    """在写入管道前限制展开的清单，避免父进程先缓存完整结果再拒绝。"""
    encoded = bytearray()
    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    for part in encoder.iterencode(answer):
        encoded.extend(part.encode())
        if len(encoded) > limit:
            raise Problem('too_large', '资源清单过大，请提供更具体的作品链接。')
    return encoded


def parse_child(runtime):
    from app import proc_job
    from .catalog import public
    from .inspect import Inspector
    from .store import Store

    proc_job.install()
    try:
        text = json.loads(sys.stdin.buffer.read(120000))
        inspector = Inspector(runtime)
        catalog = inspector.inspect(text)
        inspector.net.check_private(encode_result(catalog).decode('utf-8'), secrets_only=True)
        inspector.net.check_private(encode_result(public(catalog)).decode('utf-8'))
        # 签名媒体地址只在本机解析进程里写入加密的短期记录。进程间管道也仅传公开选项。
        raw = encode_result(Store(runtime).remember(catalog))
    except Problem as exc:
        raw = encode_result(exc.result())
    except (TimeoutError, ConnectionError):
        raw = encode_result(Problem('network', '网络请求未完成，请稍后再试。').result())
    except Exception:
        raw = encode_result(Problem('parse', '解析未完成，请检查链接和网站访问条件。').result())
    sys.stdout.buffer.write(raw)
    return 0


def inspect_remote(store, text):
    try:
        with store.runtime.child('inspect', stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL) as proc:
            try:
                raw, _ = proc.communicate(json.dumps(text, ensure_ascii=False).encode('utf-8'),
                                          timeout=parse_timeout(text))
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise Problem('timeout', '解析超过时限，已停止。请稍后重试或一次只提交一个作品链接。') from None
        if proc.returncode or len(raw) > MAX_RESULT:
            raise Problem('parser', '解析进程退出或资源清单过大。')
        doc = json.loads(raw)
        if doc.get('status') == 'error':
            raise Problem(doc['code'], doc['message'])
        if doc.get('status') != 'ready' or not isinstance(doc.get('items'), list):
            raise Problem('parser', '解析进程没有返回可用的选项。')
        return doc
    except (ValueError, OSError):
        raise Problem('parser', '无法启动解析器或保存短期选项，请检查本机程序目录。') from None


def dispatch(runtime, args, *, package=None):
    logging.disable(logging.CRITICAL)
    if args and args[0].startswith('login-'):
        from .launcher import LOGIN_ACTIONS, manage
        if args[0] not in LOGIN_ACTIONS.values() or args[0] != 'login-import' and len(args) != 1:
            return 2
        return manage(runtime, args[0], package, source=args[1:])
    if len(args) == 1 and args[0] in ('prepare', 'start', 'stop', 'disconnect'):
        from .launcher import manage
        return manage(runtime, args[0], package)
    runtime.prepare()
    if args == ['inspect']:
        return parse_child(runtime)
    if args in (['drain'], ['independent']):
        from .worker import run_queue
        return run_queue(runtime, independent=args[0] == 'independent')
    if not args or args == ['serve']:
        from .server import make_server
        from .store import Store
        make_server(Store(runtime)).run()
        return 0
    return 2
