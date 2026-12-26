"""一次解析很多个链接：同一个网站的排成一队，一个一个来，隔的时间有长有短，隔十几个再多停一会儿（X-194）。

一口气解析几十上百个，网站会当成机器：抖音要人机验证，小说、图片站会把这个网络挡住一阵子。只有一个链接的不排、不等。
两端都用。这里只算哪些要排、还要等几秒；排队本身电脑上在 core/parser.py，手机上在 ParseLines.kt。"""
import random
import sys
import time
from collections import Counter
from urllib.parse import urlsplit

from .login_check import QISHUI, host_key

DOUYIN = 'douyin.com'
_lines = {}         # {网站: [下一个最早什么时候能开始, 再过几个多停一会儿]}


def _site(url):
    try:
        host = (urlsplit(url).hostname or '').lower()
    except ValueError:
        return ''
    if host in QISHUI:                  # 汽水音乐在抖音的域名下面，可是不是一回事
        return host
    key = host_key(host)
    return DOUYIN if key == 'iesdouyin.com' else key


def gap(site, many, seconds):
    """平均隔几秒开始一个。many：这个网站一起加进来几个；seconds：设置里写的，0 = 自动（只有抖音要慢，越多越慢）"""
    if many < 2:
        return 0
    return seconds or (min(10, 2 + many / 10) if site == DOUYIN and many > 5 else 0)


def plan(urls, seconds):
    """一起加进来的这些链接，各自排在哪个网站的队里、那一队有几个：[(网站, 几个)]，不用排的是 ('', 0)"""
    sites = [_site(u) for u in urls]
    count = Counter(sites)
    return [(s, count[s]) if s and gap(s, count[s], seconds) else ('', 0) for s in sites]


def turn(url, site, many, seconds, busy=0):
    """队里轮到这个链接了：还要等几秒。0 = 现在就开始（再下一个最早什么时候开始，这时候就定好了）。
    busy：这一队里正在解析的有几个，有一个完了会马上再来问"""
    ex = sys.modules.get(__package__ + '.extractors')
    shut = ex and ex.shut(url)          # 正要人机验证，去问也是失败：马上说原因，不让用户看着它们隔几秒失败一个
    ex = ex if site == DOUYIN else None
    light = ex and not seconds and not ex.needs_queue(url)      # 要用的都有了（合集里前一集带来的），不用打开抖音的网页
    if busy >= (3 if shut or light else 1):                     # 要打开网页的等前一个完了再开始：前一个带回来的，它就不用再去问了
        return 1
    if shut:
        return 0
    now, line = time.monotonic(), _lines.setdefault(site, [0.0, random.randint(12, 20)])
    every = gap(site, many, seconds)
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
