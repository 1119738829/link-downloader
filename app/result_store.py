"""解析结果留一份在这台机器上：关掉软件、划掉后台、重启以后，在首页点一下还能接着用，不用从头解析（X-199）。两端都用。

一张卡片一行，放在 results.db 里：head 是链接、解析成没有、怎么选的（小，常常改），body 是解析出来的东西（大，压缩过）。
从列表里移除、清空时跟着删。重开以后先解析了别的，上次的那些排在 rest 里等着，点一下还能接上；再下一次还没点，才不要了。
写坏了、版本对不上就整个不要：丢了也只是要重新解析一次。
- 不存登录内容：yt-dlp 会把和视频地址同域名的 Cookie 放进每个格式里，存之前去掉（和 task_store.py 一样）。
- Pixiv 私密收藏里的一张都不存（和解析记录一样），网址里带着账号密码的、从网页里找到的也不存，由两端自己不往这里放。
- B站 的稍后再看、私密收藏夹只留链接：换了账号再打开，照那时候的登录重新读（public）。
- 视频的下载地址过几个小时会过期，下载时碰到了本来就会重新解析。上次关掉软件已经很久了，还没摆出来的只留标题和链接（expire）。
"""
import json
import logging
import os
import re
import sqlite3
import threading
import time
import zlib

from .config import SUB_LANG_MODES

HEADERS = {'user-agent', 'referer', 'origin', 'accept', 'accept-language', 'accept-encoding', 'range', 'connection'}
log = logging.getLogger(__name__)


def clean(value):
    """去掉登录内容。请求头只留下载要用的那几种（防盗链要看从哪个网页来的、是什么浏览器），别的可能带着账号"""
    if isinstance(value, dict):
        return {k: {h: v for h, v in (x or {}).items() if h.lower() in HEADERS} if k in ('http_headers', 'headers') else clean(x)
                for k, x in value.items() if k != 'cookies'}
    if isinstance(value, (list, tuple)):
        return [clean(x) for x in value]
    return value


def has_password(url):
    """网址里带着账号密码：https://账号:密码@网站/…"""
    return bool(re.match(r'(?i)https?://[^/?#]*@', url))


def secret(source):
    """列表的这个来源只有自己看得到：B站 的稍后再看、私密收藏夹"""
    return source.get('key') == 'watchlater' or bool(source.get('private') and source.get('kind') == '收藏夹')


def public(col):
    """列表要存的样子。Pixiv 私密收藏，正看着 B站 的稍后再看、私密收藏夹：整份都不存（None）；别的来源里有它们的，只去掉那几个。
    Pixiv 的来源里只有名字，读到的不放在里面，不用去"""
    if not col or col.get('private'):
        return None
    gone = [s for s in col.get('sources') or () if secret(s)]
    if any(s['key'] == col.get('source') for s in gone):
        return None
    return {**col, 'sources': [s for s in col['sources'] if s not in gone]} if gone else col


def slim(info):
    """一个视频解析出来的信息，要存的样子。YouTube 的自动字幕有一百多种语言，占了一大半，只留可能用到的"""
    from . import core
    out = clean({k: v for k, v in info.items() if k != 'automatic_captions'})
    if auto := info.get('automatic_captions'):
        want = {x for mode in SUB_LANG_MODES for x in core.pick_subtitles(info, mode)[1]}
        out['automatic_captions'] = {k: clean(v) for k, v in auto.items() if k in want}
    return out


def open_list(col):
    """读回来的列表。正在看的那个来源，已读的作品和列表上的是同一份（接着往下读时两边一起变多），存的时候拆成了两份"""
    if col:
        from .collection import number_entries
        col.pop('loading', None)        # 存的时候正在读整个合集：没读完，要重新点
        src = next((s for s in col.get('sources') or [] if s.get('key') == col.get('source')), None)
        number_entries(col.get('entries'), (src or {}).get('kind') or col.get('kind'),
                       (src or {}).get('count') or col.get('episodes'))
        if src and src.get('posts') and col.get('posts'):
            src.update(posts=col['posts'], post_entries=col['entries'])
    return col


def pack(body):
    return zlib.compress(json.dumps(body, ensure_ascii=False).encode('utf-8', 'surrogatepass'), 6)


def unpack(blob):
    """坏了的报 ValueError"""
    try:
        return json.loads(zlib.decompress(blob).decode('utf-8', 'surrogatepass'))
    except zlib.error as e:
        raise ValueError(str(e)) from e


class Store:
    """本机的一个小数据库，用到时才打开文件。存不下、读不出来都不打扰用户，当成没有存过"""
    VERSION = 1
    TABLE = ('', '')                    # 表名，有哪几列

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._db = None

    def _open(self):
        if self._db is None:
            db = sqlite3.connect(self.path, check_same_thread=False)
            try:
                db.execute('PRAGMA secure_delete=ON')       # 清空了的，文件里不留
                if db.execute('PRAGMA user_version').fetchone()[0] != self.VERSION:
                    name, columns = self.TABLE
                    db.executescript(f'''DROP TABLE IF EXISTS {name}; PRAGMA auto_vacuum=FULL; VACUUM;
                        CREATE TABLE {name} ({columns}); PRAGMA user_version={self.VERSION}''')
            except BaseException:
                db.close()
                raise
            self._db = db
        return self._db

    def _run(self, work, default=None):
        with self._lock:
            for again in (True, False):
                try:
                    with self._open() as db:
                        return work(db)
                except sqlite3.OperationalError as e:       # 盘满了、只读、别的程序占着
                    log.warning('解析结果没存上：%s', e)
                    break
                except sqlite3.DatabaseError as e:          # 文件坏了：删掉重来
                    log.warning('存着的解析结果坏了，不要了：%s', e)
                    self._close()
                    if not again or not self._delete():
                        break
        return default

    def _close(self):
        db, self._db = self._db, None
        if db is not None:
            db.close()

    def _delete(self):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning('删不掉存着的解析结果：%s', e)
            return False
        return True

    def close(self):
        with self._lock:
            self._close()

    def _empty(self):
        return self._db is None and not os.path.exists(self.path)


class ResultStore(Store):
    """put、arrange 返回存上了没有：没存上的（盘满了、正被别的程序占着）由两端过一会儿再存"""
    TABLE = ('cards', 'id TEXT PRIMARY KEY, place INTEGER DEFAULT 0, head TEXT, body BLOB')

    def __init__(self, path):
        super().__init__(path)
        self._known = set()             # 这次打开以后见过的编号。读不出来时别的有没有都不知道，不能当成不要的删掉
        self.back()

    def back(self):
        """上次用到什么时候，打开软件时看一眼。手机上划掉以后，后台还在下载的话软件没有退出，再打开时要重新看"""
        try:
            self._left = os.path.getmtime(self.path)    # 见 touch、expire。0 = 不用清
        except OSError:
            self._left = 0

    def put(self, cid, head, body=None):
        """存一张。body 不给：只改 head，解析出来的东西不动"""
        head = json.dumps(head, ensure_ascii=False)
        self._known.add(cid)
        if body is None:
            return bool(self._run(lambda db: db.execute('UPDATE cards SET head=? WHERE id=?', (head, cid))))
        body = pack(body)
        return bool(self._run(lambda db: db.execute(
            'INSERT INTO cards (id, head, body) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET head=excluded.head, body=excluded.body',
            (cid, head, body))))

    def arrange(self, ids, rest=()):
        """只留这些。ids：摆着的，从上到下就是这个先后；rest：上次留下来、这次还没摆出来的"""
        place = {cid: n for n, cid in enumerate(ids)} | {cid: -1 - n for n, cid in enumerate(rest)}
        if not place and self._empty():
            return True

        def work(db):
            old = dict(db.execute('SELECT id, place FROM cards'))
            db.executemany('DELETE FROM cards WHERE id=?', [(cid,) for cid in old if cid not in place and cid in self._known])
            db.executemany('UPDATE cards SET place=? WHERE id=?', [(n, cid) for cid, n in place.items() if old.get(cid, n) != n])
            return True
        return self._run(work, False)

    @staticmethod
    def _head(text):
        """坏了的是 None"""
        try:
            head = json.loads(text)
        except (TypeError, ValueError):
            return None
        return head if isinstance(head, dict) and isinstance(head.get('url'), str) else None

    def drop(self, test):
        """head 符合 test 的、坏了的删掉，返回删了哪几张"""
        def work(db):
            gone = [cid for cid, text in db.execute('SELECT id, head FROM cards') if (head := self._head(text)) is None or test(head)]
            db.executemany('DELETE FROM cards WHERE id=?', [(cid,) for cid in gone])
            return gone
        return [] if self._empty() else self._run(work, [])

    def touch(self):
        """软件还开着：下次打开时看这个文件是什么时候改的，就知道上次用到什么时候"""
        try:
            os.utime(self.path)
        except OSError:
            pass

    def expire(self, ids, minutes):
        """上次用是很久以前了：那时候留下来、还没摆出来的这几张，读到的东西清掉，只留下标题和链接，和还没解析的一样。
        同一个链接的（一条推文里的几个视频）只留最上面一张：每张都去解析一遍，三张会变成九张。返回去掉了哪几张。
        minutes：设置里的「解析结果留多久」。选得再短也留一天，不然关掉软件、睡一觉起来就都没有了"""
        def work(db):
            links, gone = set(), []
            for cid in ids:
                text = db.execute('SELECT head FROM cards WHERE id=?', (cid,)).fetchone()
                head = self._head(text[0]) if text else None
                if not head or head.get('state') not in ('ok', 'list', 'wait'):
                    continue
                if head['url'] in links:
                    gone.append(cid)
                elif head['state'] != 'wait':
                    db.execute('UPDATE cards SET head=?, body=NULL WHERE id=?', (json.dumps({**head, 'state': 'wait'}, ensure_ascii=False), cid))
                links.add(head['url'])
            db.executemany('DELETE FROM cards WHERE id=?', [(cid,) for cid in gone])
            return gone
        if not self._left or time.time() - self._left < max(minutes, 1440) * 60:
            return []
        gone = [] if not ids or self._empty() else self._run(work)
        if gone is not None:            # 没写成的，过一会儿再来
            self._left = 0
        return gone or []

    def ids(self, cards=None):
        """按实际会打开的卡片分两组。只读卡片头，不解压正文。

        同一链接拆出的多张可能是同一条推文里的不同视频，整组保留。按解析缓存
        的规则忽略分享来源。优先最近一次，除非它失败或尚未解析，而前一次有可用结果。
        """
        from .parse_cache import link_key
        rows = [] if self._empty() else self._run(
            lambda db: db.execute('SELECT id, place, head FROM cards ORDER BY place<0, abs(place), rowid').fetchall(), [])
        self._known.update(cid for cid, _, _ in rows)
        groups = [], []
        preferred = {}
        for cid, place, text in rows:
            head = self._head(text)
            if not head or not head['url']:
                continue
            url, ready = head['url'], head.get('state') in ('ok', 'list')
            part = int(place < 0)
            key = link_key(url)
            groups[part].append((cid, url, ready, key))
            if key not in preferred or ready and not preferred[key][2]:
                preferred[key] = part, url, ready
        result = [], []
        for part, group in enumerate(groups):
            for cid, url, ready, key in group:
                if preferred[key][:2] == (part, url):
                    result[part].append(cid)
                    if cards is not None:
                        cards[cid] = (url, ready)
        return result

    def one(self, cid):
        """(head, body)，没有这一张、坏了是 None。解析出来的东西读不出来的，body 是空的（链接还在，再解析一次就行）"""
        row = None if self._empty() else self._run(lambda db: db.execute('SELECT head, body FROM cards WHERE id=?', (cid,)).fetchone())
        head = self._head(row[0]) if row else None
        if head is None:
            return None
        try:
            body = unpack(row[1]) if row[1] else {}
        except ValueError:
            body = {}
        return head, body
