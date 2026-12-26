"""抖音作品的完整清晰度，两端共用。

分享页只给一个播放入口，多数最高 1080p。再高的（2K、4K）只写在作品网页自己请求到的详情里，不登录也给：
在后台打开作品的网页（电脑上是浏览器，手机上是系统的网页组件），看它请求到的那一份，挑出更高的。不拼请求、不算签名。
作品在合集里时，网页还会自己去要从这一集起的几集，也带着完整的各档：一起记下来，一口气解析很多集时隔几集才开一次网页（X-193）。
作者主页的列表也一样（douyin_posts.py）。碰到人机验证，半小时里不再打开；连着没拿到的歇一会儿，越歇越久。
没查成的照旧只列分享页给的，但要说得出原因：不能让人以为就这么多。"""
import json
import logging
import random
import threading
import time
from urllib.parse import parse_qs, urlparse

from . import douyin_comments, douyin_posts

log = logging.getLogger(__name__)
_DETAIL = '/aweme/v1/web/aweme/detail/'
_LISTS = '/aweme/v1/web/series/aweme/', '/aweme/v1/web/mix/aweme/'
_REST, _KEEP = 1800, 9000
_lock = threading.Lock()        # 一次只开一个网页
_seen = {}                      # {作品编号: (什么时候记下的, 长几秒, 各档)}：合集后面几集、重试、刷新下载地址时不用再打开
_fails, _again, _why = 0, 0.0, ''       # 连着几次没拿到；到什么时候才再打开；为什么歇着


def _gears(video):
    """详情里的各档 → [{…}]，从低到高。只要能直接用的：dash 那一份没有声音，H.266 还没有播放器能放。
    同样大小、帧率、编码的有好几档，留码率最高的"""
    best = {}
    for g in video.get('bit_rate') or []:
        addr = g.get('play_addr') or {}
        w, h, size, fps, rate = (int(x or 0) for x in (addr.get('width'), addr.get('height'), addr.get('data_size'), g.get('FPS'), g.get('bit_rate')))
        codec = {0: 'h264', 1: 'h265'}.get(g.get('is_bytevc1') or g.get('is_h265') or 0)
        # 带签名的播放入口每次转到新的地址，放前面；直接的地址三个多小时就过期
        urls = sorted((u for u in addr.get('url_list') or [] if urlparse(u).scheme == 'https'), key=lambda u: '/aweme/v1/play/' not in u)
        urls = urls[:2]                     # 第三个很少用得上。合集、主页一次记下很多个，不留
        if g.get('format') != 'mp4' or not (codec and w and h and size and urls):
            continue
        side, high, hdr = min(w, h), fps > 32, bool(g.get('HDR_type') or g.get('HDR_bit'))
        key = side, high, codec == 'h265', hdr
        if rate > best.get(key, {'rate': 0})['rate']:
            best[key] = {'format_id': f'{side}p{fps if high else ""}-{codec}{"-hdr" if hdr else ""}', 'width': w, 'height': h, 'vcodec': codec,
                         'fps': fps or None, 'filesize': size, 'rate': rate, 'dynamic_range': 'HDR10' if hdr else 'SDR', 'urls': urls}
    return [best[k] for k in sorted(best)]


def keep(item, own=False):
    """记下网页给的一个作品的各档。own：这是它自己的详情，写着没有就是没有；列表里的没写各档，不能说明什么"""
    video = item.get('video') or {}
    locked = any(video.get(k) for k in ('is_drm_source', 'is_drm', 'is_encrypted', 'drm_type'))
    gears = [] if locked else _gears(video)
    if gears or own:
        aid = str(item.get('aweme_id'))
        _seen.pop(aid, None)
        while len(_seen) >= 1000:
            _seen.pop(next(iter(_seen)))
        _seen[aid] = time.time(), (video.get('duration') or 0) / 1000, gears


def known(aweme_id):
    """这个作品的各档，记着的 → (什么时候记下的, 长几秒, 各档)，没有是 None"""
    row = _seen.get(aweme_id)
    return row if row and time.time() - row[0] <= _KEEP else None


def forget(aweme_id):
    """早先记下的地址都打不开了（会过期）：忘掉，让 higher 再打开一次网页。刚记下的不算，返回 False"""
    row = _seen.get(aweme_id)
    return bool(row and time.time() - row[0] > 600 and _seen.pop(aweme_id, None))


def _look(aweme_id, more):
    """打开作品的网页，等它请求到这个作品的详情，记下来。网页不给，返回 False。
    more：后面还有别的要解析。作品在合集里的话多等几秒，后面几集的也记下来"""
    tab = douyin_comments.open_tab('https://www.douyin.com/video/' + aweme_id, (), (_DETAIL, *_LISTS))
    found = False
    try:
        left = 15 if douyin_posts.phone is None else 20
        while left > 0:
            start = time.monotonic()
            got = tab.next(0.5)
            if got and got[2] is not None:
                url = urlparse(got[0])
                try:
                    data = json.loads(got[2])
                except ValueError:
                    data = None
                data = data if isinstance(data, dict) else {}
                if url.path.endswith(_LISTS):
                    rows = [a for a in data.get('aweme_list') or [] if isinstance(a, dict)]
                    for a in rows:
                        keep(a)
                    if any(str(a.get('aweme_id')) == aweme_id for a in rows) and known(aweme_id):
                        return True
                elif not found and parse_qs(url.query).get('aweme_id', [aweme_id]) == [aweme_id]:
                    item = data.get('aweme_detail')
                    if not item:                    # 空白、只有一句报错：再等也没有。说了这个作品为什么不给看的，不是网页不给了
                        if data.get('filter_detail'):
                            keep({'aweme_id': aweme_id}, own=True)
                        return bool(data.get('filter_detail'))
                    if str(item.get('aweme_id')) == aweme_id:
                        keep(item, own=True)
                        if not (more and (item.get('mix_info') or item.get('series_info'))):
                            return True
                        found, left = True, 4       # 网页拿到详情以后，约两秒才去要后面几集
                        continue
            elif not got and tab.readPosts('', douyin_comments.CAPTCHA):
                if found:
                    rest()
                    return True
                raise douyin_comments.Blocked('verify')
            left -= min(time.monotonic() - start, 4)    # 手机切到后台，网页和这里会一起停住：停住的那段不算
        return found
    finally:
        tab.closePosts('')


def rest(why='verify', seconds=_REST):
    """这么久里不再打开网页。默认是要人机验证了"""
    global _again, _why
    _again, _why = time.monotonic() + seconds, why


def wake():
    """用户自己要再查一次（换了网络、过了一阵子）：不接着歇"""
    global _fails, _again
    _fails, _again = 0, 0.0


def resting():
    """因为一时没拿到而歇着的，还要歇几秒"""
    return max(0.0, _again - time.monotonic()) if _why != 'verify' else 0.0


def shut():
    """要人机验证了，这阵子不会再打开网页"""
    return _why == 'verify' and time.monotonic() < _again


def _open(aweme_id, more):
    """打开一次网页。返回没拿到的原因，拿到了是空的"""
    global _fails
    from .extractors import _douyin_pace
    if time.monotonic() < _again:
        return _why
    try:
        _douyin_pace.wait()
        if _look(aweme_id, more):
            _fails = 0
            return ''
    except douyin_comments.Blocked:
        _fails = 0
        rest()
        return 'verify'
    except Exception as e:  # noqa: BLE001 - 浏览器用不了、打开不了：照旧列分享页给的
        log.info('后台打开抖音作品的网页失败：%s', type(e).__name__)
    _fails += 1
    if _fails > 1:
        rest('timeout', min(_REST, 30 * 2 ** (_fails - 1)))
    return 'timeout'


def higher(aweme_id, seconds, above, want=(), more=False):
    """比短边 above 更清楚的各档，还有 want 里的那几档，从低到高；以及没查成的原因：verify 要人机验证，timeout 一时没拿到，空的 = 查到了。
    more：一口气解析很多个，一时没拿到的隔几秒再试一次"""
    with _lock:
        row, why = known(aweme_id), ''
        if not row:
            why = _open(aweme_id, more)
            if why == 'timeout' and more and time.monotonic() >= _again:
                time.sleep(random.uniform(4, 8))
                why = _open(aweme_id, more)
            row = known(aweme_id)
        if why or not row:
            return [], why or 'timeout'
    _at, length, gears = row
    return [g for g in gears if min(g['width'], g['height']) > above or g['format_id'] in want] if abs(length - seconds) <= 1 else [], ''
