"""一次解析很多个链接：同一个网站的排成一队，一个一个来，隔的时间有长有短，隔十几个再多停一会儿（X-194）。

一口气解析几十上百个，网站会当成机器：抖音要人机验证，小说、图片站会把这个网络挡住一阵子。只有一个链接的不排、不等。
两端共用同一套间隔和停止信号。队列本身电脑上在 core/parser.py，手机上在 ParseLines.kt。"""
import random
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from urllib.parse import urlsplit

from . import fastdl, human_check
from .login_check import QISHUI, host_key

DOUYIN = 'douyin.com'
_lines = {}         # {网站: [下一个最早什么时候能开始, 再过几个多停一会儿]}

stopping = ContextVar('parse_stop', default=None)
_reads = threading.BoundedSemaphore(8)       # 常规解析 4 个、慢队 2 个，留两个余量。取消后慢请求实际结束才还名额


@contextmanager
def parsing(stopped):
    """只管这一张卡片的这一次解析，暂停、移除或换了一轮就停。嵌套的合集探测、提取器里的等待也要知道。"""
    token = stopping.set(stopped)
    try:
        check()
        yield
    finally:
        stopping.reset(token)


def check():
    stop = stopping.get()
    if stop and stop():
        raise fastdl.Cancelled()


def request(read):
    """慢请求不等超时就让出解析位置。只在这里读数据，回到调用方才写缓存、历史和登记卡片。"""
    stop = stopping.get()
    if not stop:
        return read()
    check()
    context, started = copy_context(), False
    while not _reads.acquire(timeout=.1):
        check()

    def run():
        nonlocal started
        started = True
        try:
            if stop():
                raise fastdl.Cancelled()
            return context.run(read)
        finally:
            _reads.release()
    try:
        return fastdl.cancellable(run, stop)
    except RuntimeError:
        if not started:             # 线程都没建起来
            _reads.release()
        raise
    finally:
        check()                     # 可能恰好在点暂停时回来了


def wait(seconds, sleep=None):
    """解析内部的重试、限速等待也能随时停；下载等其他调用照旧。"""
    sleep = sleep or time.sleep
    if not stopping.get():
        return sleep(seconds)
    check()
    while seconds > 0:
        step = min(seconds, .1)
        sleep(step)
        seconds -= step
        check()


def site(url):
    """这个链接是哪个网站的：排一队、一起停住的都看它。抖音、快手的几个域名算一个"""
    try:
        host = (urlsplit(url).hostname or '').lower()
    except ValueError:
        return ''
    if host in QISHUI:                  # 汽水音乐在抖音的域名下面，可是不是一回事
        return host
    return human_check.key_of(url) or host_key(host)


def gap(where, many, seconds):
    """平均隔几秒开始一个。many：这个网站一起加进来几个；seconds：设置里写的，0 = 自动（只有抖音要慢，越多越慢）"""
    if many < 2:
        return 0
    return seconds or (min(10, 2 + many / 10) if where == DOUYIN and many > 5 else 0)


def plan(urls, seconds):
    """一起加进来的这些链接，各自排在哪个网站的队里、那一队有几个：[(网站, 几个)]，不用排的是 ('', 0)"""
    sites = [site(u) for u in urls]
    count = Counter(sites)
    return [(s, count[s]) if s and gap(s, count[s], seconds) else ('', 0) for s in sites]


def restart(sites=None):
    """换网后重新计算各队第一次发请求的时间。点继续只重算已经全停下的那几个网站。"""
    if sites is None:
        _lines.clear()
    else:
        for where in sites:
            _lines.pop(where, None)


def loaded_extractors():
    # 预加载时模块先出现在 sys.modules，执行完才挂到 app 包上。别调用还没定义的函数，也别让界面等它。
    ex = sys.modules.get(__package__ + '.extractors')
    return ex if ex is getattr(sys.modules.get(__package__), 'extractors', None) else None


def turn(url, where, many, seconds, busy=0):
    """队里轮到这个链接了：还要等几秒。0 = 现在就开始（再下一个最早什么时候开始，这时候就定好了）。
    busy：这一队里正在解析的有几个，有一个完了会马上再来问"""
    ex = loaded_extractors()
    if ex and where == DOUYIN and not busy:
        ex._look_around()              # 先看用的是哪条线路，别让第一张等旧网络的倒计时
    shut = ex and ex.shut(url)          # 正要人机验证，去问也是失败：不用再等，马上让一个去问出原因来，后面的就都停住了（X-200）
    ex = ex if where == DOUYIN else None
    paid = ex and ex.paid(url)          # 知道是付费内容的：不用问就能说下不了，设了隔几秒的也不用等，也不占后面的
    light = paid or ex and not shut and not seconds and not ex.needs_queue(url)         # 要用的都有了（合集里前一集带来的），不用打开抖音的网页
    if busy >= (3 if light else 1):     # 要打开网页的等前一个完了再开始：前一个带回来的，它就不用再去问了
        return 1
    if shut or paid:
        return 0
    if ex:                              # 几十个一起来的，一开始也不能问得太密：播放入口三分钟里最多六十次左右。十来个的一共也没多少次，不用等
        ex._entry_pace.burst = 12 if many > 20 else 24
    now, line = time.monotonic(), _lines.setdefault(where, [0.0, random.randint(12, 20)])
    every = gap(where, many, seconds)
    left = max(min(line[0] - now, every * 5.4), ex.resting(url) if ex else 0)       # 排着时把间隔改短了：早先定好的不能再算数
    if left > .01:
        return left
    wait = every * random.uniform(.6, 1.4)
    if light:                           # 下一个可以早一点
        wait *= .3
    line[1] -= 1
    if line[1] <= 0:
        wait += every * random.uniform(2, 4)
        line[1] = random.randint(12, 20)
    line[0] = now + wait
    return 0
