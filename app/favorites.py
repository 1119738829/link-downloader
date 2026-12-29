"""两端共用的本机收藏夹。收藏与分类是用户数据，独立于历史和可再生成的缓存。"""
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from urllib.parse import parse_qs, unquote_plus, urlsplit

from .parse_cache import link_key
from .result_store import has_password


_XT = re.compile(r'urn:(?:btih:(?:[0-9a-f]{40}|[a-z2-7]{32})|btmh:1220[0-9a-f]{64})', re.I | re.ASCII)
_TG = re.compile(r'(?:www\.)?(?:t\.me|telegram\.(?:me|dog))')


def _magnet(query):
    kept, found, named = [], False, False
    for part in query.split('&'):
        key, _, value = part.partition('=')
        key, value = unquote_plus(key).lower(), unquote_plus(value)
        if key == 'xt' and _XT.fullmatch(value):
            found = True
            part = "xt=" + value
        elif key == 'dn' and value.strip() and not named and value.isprintable():
            named = True
        else:
            continue
        kept.append(part)
    return 'magnet:?' + '&'.join(kept) if found else ''


def _public_chat(name, post):
    if not re.fullmatch('[a-zA-Z][a-zA-Z0-9_]{2,31}', name) or name.lower() in ('c', 'joinchat', 'login', 'proxy', 'socks'):
        return ''
    if post and not re.fullmatch('[1-9][0-9]*', post):
        return ''
    return 'https://t.me/' + name + ('/' + post if post else '')


def favorite_url(url):
    """只留能再次打开的入口。邀请、私聊、Tracker、内嵌凭据、本地文件等不落盘。"""
    if not url or has_password(url) or '\\' in url or any(c.isspace() or ord(c) < 32 or 127 <= ord(c) <= 159 for c in url):
        return ''
    try:
        parts = urlsplit(url)
        if parts.scheme == 'magnet':
            return _magnet(parts.query) if not parts.path and not parts.netloc else ''
        if parts.scheme == 'tg' and parts.netloc == 'resolve' and not parts.path:
            query = parse_qs(parts.query, keep_blank_values=True)
            if set(query) - {'domain', 'post'} or any(len(v) != 1 for v in query.values()):
                return ''
            return _public_chat(query.get('domain', [''])[0], query.get('post', [''])[0])
        host = (parts.hostname or '').rstrip('.')
        if (parts.scheme not in ('http', 'https') or not host or parts.username is not None or parts.port == 0
                or '%' in host):
            return ''
        if _TG.fullmatch(host):
            match = re.fullmatch(r'/(?:s/)?([\w]+)(?:/(\d+))?/?', parts.path)
            if not match or any(k.lower().startswith('start') for k in parse_qs(parts.query, keep_blank_values=True)):
                return ''
            return _public_chat(*match.groups())
        if host == 'bilibili.com' or host.endswith('.bilibili.com'):
            if unquote_plus(parts.path).lower().startswith(('/watchlater', '/list/watchlater')):
                return ''
        if host == 'pixiv.net' or host.endswith('.pixiv.net'):
            if any(v.lower() == 'hide' for k, vs in parse_qs(parts.query).items() if k.lower() == 'rest' for v in vs):
                return ''
            from . import pixiv_lists
            if pixiv_lists.is_private_tab((pixiv_lists.match(url) or {}).get('tab')):
                return ''
        return url
    except ValueError:
        return ''


class Favorites:
    """在后台串行处理。界面绘制星标、解析缓存判断期限时只读上一次提交的快照。"""

    def __init__(self, path, cache):
        self.path, self.cache = path, cache
        self._lock = threading.Lock()
        self.links = {}
        cache.favorites = self
        if os.path.exists(path):
            self.run({'op': 'load'})

    def contains(self, url):
        return link_key(url) in self.links

    def run(self, request):
        with self._lock:
            try:
                if request['op'] == 'cached':
                    return {'cached': self.cache.has(request['url'])}
                result = {} if request['op'] == 'check' else self._run(request)
                if 'check' in request:
                    result['checked'] = {url: saved for url in request['check'] if (saved := self.links.get(link_key(url)))}
                return result
            except sqlite3.IntegrityError:
                return {'error': '已经有同名分类了'}
            except (sqlite3.Error, OSError, UnicodeError):
                return {'error': '收藏夹读写失败，请检查剩余空间后重试'}
            except ValueError as e:
                return {'error': str(e)}

    def _run(self, r):
        op = r['op']
        if op in ('list', 'load') and not os.path.exists(self.path):
            self.links = {}
            return dict(folders=[], items=[], bytes=0)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA secure_delete=ON')
            db.execute('CREATE TABLE IF NOT EXISTS folders (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, folded TEXT UNIQUE)')
            db.execute('''CREATE TABLE IF NOT EXISTS favorites (link TEXT PRIMARY KEY, url TEXT, title TEXT, platform TEXT,
                        uploader TEXT, folder INTEGER NOT NULL DEFAULT 0, at REAL)''')
            if op == 'load':
                self.links = dict(db.execute('SELECT link,url FROM favorites'))
                return {}
            if op not in ('list', 'clear'):
                db.execute('BEGIN IMMEDIATE')
                self._edit(db, r)
            folders = [dict(row) for row in db.execute('SELECT id,name FROM folders ORDER BY id')]
            items = [dict(row) for row in db.execute('SELECT * FROM favorites ORDER BY rowid DESC')]
        self.links = {row.pop('link'): row['url'] for row in items}
        if op == 'clear':
            self.cache.clear(True)
        elif op == 'add':
            self.cache.promote(r['url'])
        if op in ('clear', 'remove', 'add'):
            self.cache.sweep()
        if op == 'clear' and self.cache.pending_delete():
            raise ValueError('缓存没有清理完，请稍后重试')
        for row in items:
            row['cached'] = self.cache.has(row['url'])
        return dict(folders=folders, items=items, bytes=self.cache.favorite_size())

    @staticmethod
    def _edit(db, r):
        op, folder = r['op'], r.get('folder', 0)
        url = r.get('url', '').strip()
        links = [(link_key(u),) for u in r.get('urls', [url] if url else [])]
        if op in ('delete', 'rename') or (op in ('add', 'move') and folder):
            if not db.execute('SELECT 1 FROM folders WHERE id=?', (folder,)).fetchone():
                raise ValueError('这个分类已经不存在了')
        if op in ('create', 'rename'):
            name = r['name'].strip()
            if not name or len(name) > 40 or name in ('全部', '未分类') or not name.isprintable():
                raise ValueError('请用 1～40 个字命名，避开「全部」和「未分类」')
            if op == 'rename':
                db.execute('UPDATE folders SET name=?, folded=? WHERE id=?', (name, name.casefold(), folder))
            else:
                folder = db.execute('INSERT INTO folders(name,folded) VALUES(?,?)', (name, name.casefold())).lastrowid
        if op in ('move', 'create'):
            db.executemany('UPDATE favorites SET folder=? WHERE link=?', [(folder, key) for key, in links])
        elif op == 'delete':
            db.execute('UPDATE favorites SET folder=0 WHERE folder=?', (folder,))
            db.execute('DELETE FROM folders WHERE id=?', (folder,))
        elif op == 'add':
            if not url or favorite_url(url) != url:
                raise ValueError('这个链接不适合保存在收藏夹里')
            db.execute('''INSERT INTO favorites VALUES(?,?,?,?,?,?,?) ON CONFLICT(link) DO NOTHING''',
                       (link_key(url), url, (r.get('title') or '').strip()[:200] or urlsplit(url).hostname or '分享链接',
                        r.get('platform') or '', r.get('uploader') or '', folder, time.time()))
        elif op == 'remove':
            db.executemany('DELETE FROM favorites WHERE link=?', links)
        elif op == 'retitle':
            title = r['title'].strip()
            if not title or len(title) > 200:
                raise ValueError('请用 1～200 个字命名')
            db.execute('UPDATE favorites SET title=? WHERE link=?', (title, link_key(url)))
        elif op != 'rename':
            raise ValueError('无法识别的收藏夹操作')
