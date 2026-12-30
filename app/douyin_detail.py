"""抖音作品的完整清晰度，两端共用。

分享页只给一个播放入口，多数最高 1080p。再高的（2K、4K）只写在作品网页自己请求到的详情里，不登录也给：
在后台打开作品的网页（电脑上是浏览器，手机上是系统的网页组件），看它请求到的那一份，挑出更高的。不拼请求、不算签名。
作品在合集里时，网页还会自己去要从这一集起的几集，也带着完整的各档：一起记下来，一口气解析很多集时隔几集才开一次网页（X-193）。
作者主页的列表也一样（douyin_posts.py）。碰到人机验证，半小时里不再打开；连着没拿到的歇一会儿，越歇越久。
排着队的只陪着等第一次，再久就先给分享页的。没查成的要说得出原因：不能让人以为就这么多。"""
import json
import logging
import random
import re
import threading
import time
from urllib.parse import parse_qs, urlparse

from . import douyin_comments, douyin_posts, douyin_source, fastdl, human_check, pacing

log = logging.getLogger(__name__)
_DETAIL = '/aweme/v1/web/aweme/detail/'
_LISTS = '/aweme/v1/web/series/aweme/', '/aweme/v1/web/mix/aweme/'
_REST, _KEEP = 1800, 9000
_lock = threading.Lock()        # 一次只开一个网页
_seen = {}                      # {作品编号: (用得着的几份，最早的是什么时候记下的, 长几秒, 各档, 它自己的网页说过没有)}：合集后面几集、重试、刷新下载地址时不用再打开。
#                                 最后一个：0 只有列表写过，1 它自己的网页看过了、一档也没写，2 写了
_told = {}                      # {作品编号: {哪一份文件: (几帧, 是不是 HDR)}}，网页写过的。地址过期了、忘掉了的，这个还作数
_fails, _again, _why = 0, 0.0, ''       # 连着几次没拿到；到什么时候才再打开；为什么歇着
_none = False                   # 打不开网页：没有浏览器，或者手机的网页组件太旧。查不了，不算没查到
_asked = 0.0                    # 用户上一次点「再查一次」是什么时候


def rank(g):
    """各档从低到高怎么排：短边、60 帧、编码、HDR"""
    return min(g['width'], g['height']), (g['fps'] or 0) > 32, g['vcodec'] == 'h265', g['dynamic_range'] != 'SDR'


def _order(g):
    """同一个编号有好几份文件的，大的排后面：留下的是它"""
    return rank(g), g['filesize']


def grade(g):
    """多清楚：短边，是不是 60 帧、HDR 的（一样清楚也是另外一行）"""
    side, high, _, hdr = rank(g)
    return side, high or hdr


def which(g):
    """是哪一份文件。大小、长宽、编码都一样的就是同一份"""
    return g['filesize'], g['width'], g['height'], g['vcodec']


def covered(g, got):
    """got 里有没有顶得上 g 的：更清楚；或者一样大，g 是 60 帧的它也是。同一档的两份文件，小的顶不了大的。
    HDR 的顶不了普通的（设置里关掉了 HDR 就看不到它），普通的要更清楚才顶得了 HDR 的"""
    side, high, _, hdr = rank(g)
    return any(h <= hdr and (s, h, f) >= (side, hdr, high) and (rank(o) != rank(g) or o['filesize'] >= g['filesize']) for o in got for s, f, _, h in [rank(o)])


def _gears(video):
    """详情里写着的每一份 → [{…}]。只要能直接用的：dash 那一份没有声音，H.266 还没有播放器能放"""
    out = []
    for g in video.get('bit_rate') or []:
        addr = g.get('play_addr') or {}
        w, h, size, fps = (int(x or 0) for x in (addr.get('width'), addr.get('height'), addr.get('data_size'), g.get('FPS')))
        codec = {0: 'h264', 1: 'h265'}.get(g.get('is_bytevc1') or g.get('is_h265') or 0)
        # 带签名的播放入口每次转到新的地址，放前面；直接的地址三个多小时就过期。各留一个：第三个很少用得上，合集、主页一次又记下很多个
        urls = [u for u in addr.get('url_list') or [] if urlparse(u).scheme == 'https']
        urls = douyin_source.unmarked(urls) or urls
        entry, plain = ([u for u in urls if ('/aweme/v1/play/' in u) is x] for x in (True, False))
        urls = [*entry[:1], *plain[:1]] if entry and plain else urls[:2]
        if g.get('format') != 'mp4' or not (codec and w and h and size and urls):
            continue
        out.append({'width': w, 'height': h, 'vcodec': codec, 'fps': fps or None, 'filesize': size,
                    'dynamic_range': 'HDR10' if g.get('HDR_type') or g.get('HDR_bit') else 'SDR', 'urls': urls})
    return out


def plain(fid):
    """编号里去掉几帧、是不是 HDR：这两样网页有时候不写，同一份文件前后两次就不是一个叫法"""
    return re.sub(r'(?<=p)\d+(?=-)|-hdr$', '', fid)


def chosen(g, want):
    """g 是不是原来选的那一份。知道是哪一份文件的照文件认；只知道叫什么的，这次写明了是 60 帧、HDR 的也算，最后还要照文件核对"""
    return which(g) in want or plain(g['format_id']) in {plain(w) for w in want if isinstance(w, str)}


def named(aweme_id, g):
    """记下 g 写着是几帧、是不是 HDR。同一份文件写过好几次的，哪一次写了都算：列表里、它自己的详情里写的不一定一样全。编号是照这两样叫的"""
    told = _told.get(aweme_id, {})
    fps, hdr = told.get(which(g), (None, False))
    fps, hdr = g['fps'] or fps, hdr or g['dynamic_range'] != 'SDR'
    _told[aweme_id] = {**told, which(g): (fps, hdr)}            # 换一份新的，不在原来那份里改：一起解析的别的线程也许正在看（frames）
    return {**g, 'fps': fps, 'dynamic_range': 'HDR10' if hdr else 'SDR',
            'format_id': f'{min(g["width"], g["height"])}p{fps if (fps or 0) > 32 else ""}-{g["vcodec"]}{"-hdr" * hdr}'}


def _top(gears):
    return min(gears[-1]['width'], gears[-1]['height']) if gears else 0


def keep(item, own=False):
    """记下网页给的一个作品的各档，和记着的合在一起：同一份文件换成新给的地址，这次没写的（包括它是几帧）留着（列表里常常不全，哪一份先来也说不准）。打不打得开，用的时候会核实。
    同一档常常有两份文件，都记着：用的是大的那份（higher），小的那份播放入口也会给，要知道它是几帧。
    own：这是它自己的详情。一档也没写的（没给全、不给看）说明不了什么，原来的照样留着；加密的才不要了。
    长短对不上，不是同一个片子：听它自己的详情的，列表里的不算"""
    video = item.get('video') or {}
    locked = any(video.get(k) for k in ('is_drm_source', 'is_drm', 'is_encrypted', 'drm_type'))
    aid, seconds, now = str(item.get('aweme_id')), (video.get('duration') or 0) / 1000, time.time()
    gears = [] if locked else [named(aid, g) for g in _gears(video)]
    _, length, old, said = known(aid) or (0, 0, [], 0)
    same = not length or abs(length - seconds) <= 1 or own and not seconds       # 不给看的，没写多长
    if own or gears and same:
        every = {which(g): g for g in old if same and not locked}
        every.update((which(g), {**g, 'at': now}) for g in gears)
        rows = sorted(every.values(), key=_order)
        _seen.pop(aid, None)
        for past in _seen, _told:
            while len(past) >= 1000:
                past.pop(next(iter(past)))
        since = min((g['at'] for g in {g['format_id']: g for g in rows}.values()), default=now)         # 同一档里小的那份只用来看它是几帧，过不过期不要紧
        _seen[aid] = since, seconds or length, rows, 2 if own and gears else max(own, said if same else 0)


def known(aweme_id):
    """这个作品的各档，记着的 → _seen 里的一行，没有是 None"""
    row = _seen.get(aweme_id)
    return row if row and time.time() - row[0] <= _KEEP else None


def frames(aweme_id):
    """网页写过的 {哪一份文件: 几帧}：播放入口给的没说是几帧，是同一份的就知道了"""
    return {file: fps for file, (fps, _) in _told.get(aweme_id, {}).items() if fps}


def listed(aweme_id, seconds, best, part=False):
    """这个作品有哪几档，网页列给过我们，最清楚的也不过短边 best。一档也没列的说明不了什么；长短对不上的不是同一个片子，不算。
    列表里写的可能不全，和手里的一样清楚才信；part：手里的也不全，只认作品自己的网页说的"""
    row = known(aweme_id)
    if not row or not row[2] or abs(row[1] - seconds) > 1:
        return False
    return _top(row[2]) <= best if row[3] == 2 else _top(row[2]) == best and not part


def _enough(row, seconds, above, want, part):
    """记着的这些（row）够不够用，够了就不打开作品的网页。它自己的网页看过了，再看也一样。列表里写的可能不全：长短一样，要的那几份（want，见 higher）都在里面，
    写着比 above 更清楚的，或者最清楚的和 above 一样、播放入口又都答上来了（不是 part），才够。above 是 None：手里的已经和原片一样清楚，只差 want"""
    if not row or row[3]:
        return bool(row)
    top = _top(row[2])
    return abs(row[1] - seconds) <= 1 and want <= {x for g in row[2] for x in (g['format_id'], which(g))} and (above is None or top > above or top == above and not part)


def drop(aweme_id):
    """不要记着的了，下次重新打开网页"""
    _seen.pop(aweme_id, None)


def forget(aweme_id, lost):
    """lost 这几档的地址打不开了。有早先记下的（会过期）：全忘掉，让 higher 再打开一次网页。都是刚记下的不算（除非用户点了「再查一次」），返回 False"""
    return any(g['at'] <= _asked or time.time() - g['at'] > 600 for g in lost) and bool(_seen.pop(aweme_id, None))


def _look(aweme_id, more, enough):
    """打开作品的网页，等它请求到这个作品的详情，记下来（作品本身的情况也记，分享页拦着时用得到）。网页不给，返回 False。
    more：后面还有别的要解析。作品在合集里的话多等几秒，后面几集的也记下来。
    列表先到的，也多等几秒它自己的详情；一直不来，看列表里写的够不够用（enough）"""
    from .extractors import _keep_douyin_item, _note_paid
    page, sent = 'https://www.douyin.com/video/' + aweme_id, time.monotonic()
    pacing.check()
    tab = douyin_comments.open_tab(page, human_check.cookies(human_check.DOUYIN), (_DETAIL, *_LISTS))
    found = came = False                    # 它自己的详情、带着它的列表，来了没有
    try:
        left = 15 if douyin_posts.phone is None else 20
        while left > 0:
            start = time.monotonic()
            got = tab.next(0.5)
            pacing.check()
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
                        _note_paid(a)
                    came = came or any(str(a.get('aweme_id')) == aweme_id for a in rows)
                    if came and found:
                        return True
                    if came and enough(known(aweme_id)):
                        left = min(left, 4)
                elif not found and parse_qs(url.query).get('aweme_id', [aweme_id]) == [aweme_id]:
                    item = data.get('aweme_detail')
                    if not item:                    # 空白、只有一句报错：再等也没有。说了这个作品为什么不给看的，不是网页不给了
                        if data.get('filter_detail'):
                            keep({'aweme_id': aweme_id}, own=True)
                        return bool(data.get('filter_detail')) or came and enough(known(aweme_id))
                    if str(item.get('aweme_id')) == aweme_id:
                        keep(item, own=True)
                        _keep_douyin_item(item)
                        if came or not (more and (item.get('mix_info') or item.get('series_info'))):
                            return True
                        found, left = True, 4       # 网页拿到详情以后，约两秒才去要后面几集
                        continue
            elif not got and tab.readPosts('', douyin_comments.CAPTCHA):
                now = human_check.refused(page, sent)
                if found:
                    if now:
                        rest()
                    return True
                raise douyin_comments.Blocked('verify' if now else 'again')
            left -= min(time.monotonic() - start, 4)    # 手机切到后台，网页和这里会一起停住：停住的那段不算
        return found or came and enough(known(aweme_id))
    finally:
        tab.closePosts('')


def rest(why='verify', seconds=_REST):
    """这么久里不再打开网页。默认是要人机验证了"""
    global _again, _why
    _again, _why = time.monotonic() + seconds, why


def wake():
    """用户自己要再查一次（换了网络、过了一阵子）：不接着歇"""
    global _fails, _again, _asked
    _fails, _again, _asked = 0, 0.0, time.time()


def resting():
    """因为一时没拿到而歇着的，还要歇几秒。排着的只陪着等第一次：等过还是没有，多半是这台机器上就打不开，不能越等越久"""
    return max(0.0, _again - time.monotonic()) if _why != 'verify' and _fails <= 2 else 0.0


def shut():
    """要人机验证了，或者没有浏览器：这阵子不会打开网页"""
    return _none or _why == 'verify' and time.monotonic() < _again


def _open(aweme_id, more, enough):
    """打开一次网页，见 _look。返回没拿到的原因：verify、timeout，none 是打不开网页。拿到了是空的"""
    global _fails, _none
    from .extractors import _Captcha, _douyin_pace
    if time.monotonic() < _again:
        return _why
    try:
        _douyin_pace.wait(page=True)
        if _look(aweme_id, more, enough):
            _fails, _none = 0, False
            return ''
    except fastdl.Cancelled:
        raise                           # 卡片暂停或移除，不算网站超时
    except _Captcha:                    # 分享页正要人机验证，这次没有去打开
        return 'verify'
    except douyin_comments.Blocked as e:
        _fails = 0
        if str(e) == 'again':           # 网页开着的时候，用户在别处做完了验证：带着新的再开一次
            return _open(aweme_id, more, enough)
        rest()
        return 'verify'
    except douyin_comments.NoPage:
        _none = True
        return 'none'
    except Exception as e:  # noqa: BLE001 - 打不开：照旧列分享页给的
        log.info('后台打开抖音作品的网页失败：%s', type(e).__name__)
    _fails += 1
    if _fails > 1:
        rest('timeout', min(_REST, 30 * 2 ** (_fails - 1)))
    return 'timeout'


def visit(aweme_id):
    """打开一次作品的网页，把它自己的详情记下来。返回没拿到的原因，拿到了是空的"""
    with _lock:
        return _open(aweme_id, False, lambda _row: False)


def _fit(aweme_id, seconds):
    """记着的一行。只有列表写过、长短又对不上的，不是同一个片子：不要了，免得把后面对得上的挡在外面"""
    row = known(aweme_id)
    if row and not row[3] and abs(row[1] - seconds) > 1:
        _seen.pop(aweme_id, None)
        return None
    return row


def higher(aweme_id, seconds, above, want=(), more=False, part=False):
    """比短边 above 更清楚的各档，还有原来选的那几份（want：哪一份文件，见 which；不知道的，写叫什么），从低到高；以及没查成的原因：verify 要人机验证，timeout 一时没拿到，空的 = 查到了。没查成的，记着的照样给。
    above 是 None：手里的已经和原片一样清楚，只要 want。part：播放入口没有都答上来，手里的不一定是最好的那一份，一样清楚的 60 帧、HDR 也要。
    more：一口气解析很多个，一时没拿到的隔几秒再试一次。没有浏览器的查不了，再查也一样，不算没查成"""
    want = set(want)
    with _lock:
        row, why = _fit(aweme_id, seconds), ''
        if not _enough(row, seconds, above, want, part):
            def enough(got):
                return _enough(got, seconds, above, want, part)
            why = _open(aweme_id, more, enough)
            if why == 'timeout' and more and time.monotonic() >= _again:
                pacing.wait(random.uniform(4, 8), time.sleep)
                _fit(aweme_id, seconds)
                why = _open(aweme_id, more, enough)
            row = known(aweme_id)
    why = '' if why == 'none' else why or ('' if row else 'timeout')
    if not row or abs(row[1] - seconds) > 1:
        return [], why

    # 同一档有好几份的只要一份，编号是一样的：原来选的那份；没有选过的是最大的（真的抖音上，最大的都是码率最高的）
    return [*{g['format_id']: g for g in sorted((named(aweme_id, g) for g in row[2]), key=lambda g: (which(g) in want, _order(g)))
              if chosen(g, want) or above is not None and grade(g) > (above, not part)}.values()], why
