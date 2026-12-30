"""解析结果留一份在本机（result_store.py，两端共用），和手机上存、读的那一半（bridge_results.py）。
界面上的「关掉再打开」：电脑版在 test_gui_smoke.py，手机版在 KeptResultsTest.kt。"""
import json
import os
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from testkit import BRIDGE, needs
from app import core, result_store
from app.result_store import ResultStore
from . import _TMP


def _video(n=0, **more):
    fmt = {'format_id': 'v', 'url': f'https://cdn.example/{n}.mp4?sign=1', 'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'mp4a', 'height': 1080, 'width': 1920,
           'cookies': 'sessionid=secret; Domain=.example.com', 'http_headers': {'User-Agent': 'UA', 'Referer': 'https://example.com/', 'Cookie': 'sessionid=secret',
                                                                                'Authorization': 'Bearer secret'}}
    return {'id': str(n), 'title': f'标题 {n} 😀', 'extractor_key': 'DouyinShare', 'webpage_url': f'https://www.douyin.com/video/{n}', 'formats': [fmt], 'duration': 61,
            'cookies': 'sessionid=secret', 'http_headers': dict(fmt['http_headers']), 'vd_source_side': 2160, **more}


class ResultStoreTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(dir=_TMP), 'results.db')

    def store(self):
        store = ResultStore(self.path)
        self.addCleanup(store.close)
        return store

    def again(self, store):
        """关掉软件再打开"""
        store.close()
        return self.store()

    def raw(self):
        with open(self.path, 'rb') as f:
            return f.read()

    @staticmethod
    def load(store):
        return [(cid, *store.one(cid)) for ids in store.ids() for cid in ids]

    def test_comes_back_in_the_same_order(self):
        """存下的都还在，从上到下还是那个先后；只改选择时，解析出来的东西不用重写"""
        store = self.store()
        self.assertEqual((store.ids(), store.one('x'), store.drop(bool), os.path.exists(self.path)), (([], []), None, [], False))      # 没存过的不建文件
        store.arrange([])
        self.assertFalse(os.path.exists(self.path))
        for n in range(3):
            store.put(f'c{n}', {'url': str(n)}, {'info': _video(n)})
        store.arrange(['c2', 'c0', 'c1'])
        store.put('c0', {'url': '0', 'picked': '1080'})
        store.put('没有这一张', {'url': 'x'})
        store = self.again(store)
        self.assertEqual(store.ids(), (['c2', 'c0', 'c1'], []))
        self.assertEqual([(c, h, b['info']['title']) for c, h, b in self.load(store)],
                         [('c2', {'url': '2'}, '标题 2 😀'), ('c0', {'url': '0', 'picked': '1080'}, '标题 0 😀'), ('c1', {'url': '1'}, '标题 1 😀')])
        self.assertIsNone(store.one('没有这一张'))
        self.assertEqual(store.drop(lambda head: head['url'] == '2'), ['c2'])
        store.arrange(['c1'])
        self.assertEqual(self.again(store).ids(), (['c1'], []))

    def test_last_time_waits_below(self):
        """重开以后先解析了别的：上次的那些还在，和这次的分得清，先后也不变；再下一次不要了的才删"""
        store = self.store()
        for n in range(3):
            store.put(f'a{n}', {'url': str(n)}, {})
        store.arrange(['a1', 'a0', 'a2'])
        store = self.again(store)
        store.put('b', {'url': 'b'}, {})
        store.arrange(['b'], ['a1', 'a0', 'a2'])
        store = self.again(store)
        self.assertEqual(store.ids(), (['b'], ['a1', 'a0', 'a2']))
        store.arrange([], ['b'])
        self.assertEqual(self.again(store).ids(), ([], ['b']))

    def test_only_count_cards_that_will_open(self):
        """重贴同一批再重启，头两次都保存了它们。同一条推文的两段视频都要。"""
        store = self.store()
        cards = [('d', 'douyin'), ('p', 'pixiv'), ('x1', 'post'), ('x2', 'post')]
        for prefix in ('last-', 'old-'):
            for cid, url in cards:
                store.put(prefix + cid, {'url': url, 'state': 'ok'}, {'info': _video()})
        store.put('unique', {'url': 'other', 'state': 'ok'}, {})
        store.arrange(['last-' + cid for cid, _ in cards], ['old-' + cid for cid, _ in cards] + ['unique'])
        self.assertEqual(self.again(store).ids(), (['last-d', 'last-p', 'last-x1', 'last-x2'], ['unique']))

    def test_better_previous_copy(self):
        """最新一次是失败卡片，之前成功了。保留能用的那组，不能多算，也不能把能用的丢掉。"""
        store = self.store()
        for cid in ('a', 'b', 'c'):
            store.put(cid, {'url': 'page', 'state': 'error' if cid == 'a' else 'ok'}, {'info': _video()})
        store.arrange(['a'], ['b', 'c'])
        self.assertEqual(self.again(store).ids(), ([], ['b', 'c']))

    def test_sharing_parameters_do_not_duplicate_results(self):
        """分享来源不同，缓存认成同一链接时只还原一组。分 P、网页实际参数仍要分清。"""
        store = self.store()
        dy = 'https://v.douyin.com/sample-one/'
        pix = 'https://www.pixiv.net/artworks/123456'
        bili = 'https://www.bilibili.com/video/BVexample'
        site = 'https://example.invalid/file?id='
        for prefix, suffix, part in (('new', '?utm_source=app', '1'), ('old', '', '2')):
            for name, url in [('d', dy + suffix), ('p', pix + suffix), ('b', bili + '?p=' + part), ('w', site + part)]:
                store.put(prefix + name, {'url': url, 'state': 'ok'}, {'info': _video()})
        store.arrange(['newd', 'newp', 'newb', 'neww'], ['oldd', 'oldp', 'oldb', 'oldw'])
        heads = {}
        self.assertEqual(self.again(store).ids(heads), (['newd', 'newp', 'newb', 'neww'], ['oldb', 'oldw']))
        self.assertEqual(heads['newd'], (dy + '?utm_source=app', True))

    def test_old_ones_keep_only_the_link(self):
        """上次关掉软件是很久以前了：还没摆出来的只剩标题和链接，和还没解析的一样。设置里选得再短也留一天；没解析成的、已经摆着的不动"""
        def closed(days):                   # 几天以前关掉的，这时候再打开
            nonlocal store
            store.close()
            os.utime(self.path, (time.time() - days * 86400 - 60,) * 2)
            store = ResultStore(self.path)
            self.addCleanup(store.close)

        def left():
            return {cid: (store.one(cid)[0]['state'], bool(store.one(cid)[1])) for cid in ('ok', 'list', 'error', 'shown')}
        store, all_there = self.store(), {'ok': ('ok', True), 'list': ('list', True), 'error': ('error', True), 'shown': ('ok', True)}
        for cid, (state, _) in all_there.items():
            store.put(cid, {'url': cid, 'state': state, 'title': '标题', 'picked': '1080'}, {'info': _video()})
        ids = ['ok', 'list', 'error', '没有这一张']
        for days, minutes in ((0, 0), (.9, 5), (.9, 1440), (2, 4320)):
            closed(days)
            store.expire(ids, minutes)
            with self.subTest(days=days, minutes=minutes):
                self.assertEqual(left(), all_there)
        store.touch()                       # 软件开着，每分钟记一次：上次是两天以前，还是两天以前
        store.expire(ids, 1440)
        self.assertEqual(left(), {**all_there, 'ok': ('wait', False), 'list': ('wait', False)})
        self.assertEqual((store.one('ok')[0]['title'], store.one('ok')[0]['picked']), ('标题', '1080'))
        self.assertLess(time.time() - os.path.getmtime(self.path), 60)
        closed(-30)                         # 电脑的时间往回调过
        store.expire(['shown'], 0)
        self.assertEqual(left()['shown'], ('ok', True))

    def test_several_of_one_link(self):
        """一条推文里有三个视频，很久以后再打开：三张都只剩同一个链接，留最上面一张就行，不然每张都去解析、各变出三张。没解析成的不去掉"""
        store, cards = self.store(), (('a1', 'a', 'ok'), ('b1', 'b', 'ok'), ('a2', 'a', 'ok'), ('a3', 'a', 'error'), ('b2', 'b', 'wait'), ('a4', 'a', 'list'))
        for cid, url, state in cards:
            store.put(cid, {'url': url, 'state': state, 'title': cid}, {'info': {}})
        store.arrange([cid for cid, *_ in cards])
        self.assertEqual((store.expire(store.ids()[0], 5), len(store.ids()[0])), ([], 6))           # 刚关掉的，解析结果都还在
        store.close()
        os.utime(self.path, (time.time() - 2 * 86400,) * 2)
        store = self.store()
        ids = store.ids()[0]
        with mock.patch.object(store, '_open', side_effect=sqlite3.OperationalError('database is locked')), self.assertLogs('app.result_store', 'WARNING'):
            self.assertEqual(store.expire(ids, 1440), [])               # 正被别的程序占着：过一会儿再来
        self.assertEqual(store.expire(ids, 1440), ['a2', 'b2', 'a4'])
        self.assertEqual([(cid, store.one(cid)[0]['state']) for cid in store.ids()[0]], [('a1', 'wait'), ('b1', 'wait'), ('a3', 'error')])
        self.assertEqual((store.expire(ids, 1440), len(store.ids()[0])), ([], 3))

    def test_no_logins_on_disk(self):
        """登录内容不写进文件：每个格式里的 Cookie、请求头里的 Cookie 和 Authorization。清空以后，解析出来的东西也不留在文件里"""
        store = self.store()
        info = result_store.slim(_video())
        self.assertNotIn('secret', json.dumps(info))
        self.assertEqual(info['formats'][0]['http_headers'], {'User-Agent': 'UA', 'Referer': 'https://example.com/'})
        self.assertEqual((info['formats'][0]['url'], info['vd_source_side']), ('https://cdn.example/0.mp4?sign=1', 2160))
        extra = result_store.clean({'headers': {'Referer': 'https://a/', 'cookie': 'secret'}, 'cookies': [{'value': 'secret'}], 'title': '标题'})
        self.assertEqual(extra, {'headers': {'Referer': 'https://a/'}, 'title': '标题'})
        self.assertIsNone(result_store.clean(None))
        store.put('a', {'url': 'https://example.com/private-link'}, {'info': info})
        self.assertIn(b'private-link', self.raw())
        store.arrange([])
        store.close()
        self.assertNotIn(b'private-link', self.raw())

    def test_lists_only_i_can_see(self):
        """登录了自己的账号才看得到的（私密收藏、稍后再看）不留：正看着它的整份都不留，藏在别的来源里的只去掉那一个"""
        up, fav = {'key': 'up:1', 'kind': '投稿视频'}, {'key': 'fav:2', 'kind': '收藏夹', 'private': True, 'post_entries': [{'title': '私密的'}]}
        later = {'key': 'watchlater', 'kind': '稍后再看'}
        for col, want in ((None, None), ({'kind': '播放列表', 'entries': [1]}, {'kind': '播放列表', 'entries': [1]}),
                          ({'source': 'up:1', 'sources': [up, fav, later]}, {'source': 'up:1', 'sources': [up]}),
                          ({'source': 'fav:2', 'sources': [up, fav]}, None), ({'source': 'watchlater', 'sources': [later]}, None),
                          ({'source': 'pixiv:1', 'sources': [], 'private': True}, None)):
            self.assertEqual(result_store.public(col), want)

    def test_links_with_a_password(self):
        for url, want in (('https://user:pw@a.com/x', True), ('http://user@a.com', True), ('https://a.com/@user/1', False), ('https://a.com?x=a@b', False),
                          ('https://a.com#a@b', False), ('magnet:?xt=a@b', False)):
            self.assertEqual(result_store.has_password(url), want, url)

    def test_only_the_auto_subtitles_that_may_be_used(self):
        """YouTube 的自动字幕有一百多种语言，占了一大半。只留换哪种字幕设置都可能用到的，选出来的和原来一样"""
        subs = {x: [{'url': f'https://a/{x}?' + 'x' * 500, 'ext': 'vtt'}] for x in ['en-orig', 'en', 'zh-Hans', 'zh-Hant', 'ja', *(f'x{i}' for i in range(150))]}
        info = _video(automatic_captions=subs, subtitles={}, language='en')
        slim = result_store.slim(info)
        self.assertLess(len(slim['automatic_captions']), 6)
        for mode in ('zh_orig', 'zh', 'all'):
            self.assertEqual(core.pick_subtitles(slim, mode), core.pick_subtitles(info, mode), mode)

    def test_same_video_when_it_comes_back(self):
        """存了再读回来，列出来的清晰度、有没有没查到的都和原来一样"""
        for info in (_video(), _video(formats=[dict(_video()['formats'][0], height=h, width=h * 16 // 9, format_id=str(h), vd_unconfirmed='verify') for h in (720, 1080)])):
            back = json.loads(json.dumps(result_store.slim(info)))
            self.assertEqual([(o.label, o.tag, o.selection, o.res) for o in core.build_options(back, 'compat')],
                             [(o.label, o.tag, o.selection, o.res) for o in core.build_options(info, 'compat')])
            self.assertEqual(bool(core.unseen(back)), bool(core.unseen(info)))

    def test_open_list(self):
        """主页、收藏夹读回来：正在看的来源和列表上的还是同一份，接着往下读时两边一起变多；正在读的那个记号不留"""
        entries = [{'url': 'https://a/1'}]
        col = {'source': 'up:1', 'entries': entries, 'posts': {'next': 2}, 'loading': True,
               'sources': [{'key': 'up:1', 'posts': {'next': 2}, 'post_entries': entries}, {'key': 'opus:1'}]}
        back = result_store.open_list(json.loads(json.dumps(col)))
        self.assertIs(back['sources'][0]['post_entries'], back['entries'])
        self.assertIs(back['sources'][0]['posts'], back['posts'])
        self.assertNotIn('loading', back)
        for plain in (None, {'entries': None, 'loading': True}, {'entries': entries, 'source': 'fav:1', 'sources': [{'key': 'fav:1'}]}):
            result_store.open_list(plain)

    def test_broken_file(self):
        """文件坏了、是别的版本存的：不要了，从头来，不报错；一张读不出来的只留链接，别的不受影响"""
        store = self.store()
        store.put('a', {'url': 'a'}, {'info': {}})
        store.close()
        with sqlite3.connect(self.path) as db:
            db.execute('PRAGMA user_version=99')
        db.close()
        store = self.store()
        self.assertEqual(store.ids(), ([], []))
        for n in range(2):
            store.put(f'c{n}', {'url': str(n)}, {'info': n})
        store.close()
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE cards SET body=x'00' WHERE id='c0'")
        db.close()
        store = self.store()
        self.assertEqual(self.load(store), [('c0', {'url': '0'}, {}), ('c1', {'url': '1'}, {'info': 1})])
        store.close()
        with open(self.path, 'wb') as f:
            f.write(b'not a database' * 500)
        with self.assertLogs('app.result_store', 'WARNING'):
            store = self.store()
            self.assertEqual(store.ids(), ([], []))
        store.put('b', {'url': 'b'}, {})
        self.assertEqual(self.again(store).ids(), (['b'], []))

    def test_cannot_write(self):
        """盘满了、写不进去：只是这一份没存上，软件照常用；好了以后接着存"""
        store = self.store()
        store.put('a', {'url': 'a'}, {})
        with mock.patch.object(store, '_open', side_effect=sqlite3.OperationalError('database or disk is full')), self.assertLogs('app.result_store', 'WARNING'):
            self.assertFalse(store.put('b', {'url': 'b'}, {}))
            self.assertFalse(store.arrange(['b']))
            self.assertEqual((store.ids(), store.one('a'), store.drop(bool)), (([], []), None, []))
        self.assertTrue(store.put('c', {'url': 'c'}, {}))
        self.assertEqual(store.ids(), (['a', 'c'], []))

    def test_could_not_read_at_first(self):
        """打开软件时读不出来（正被别的程序占着），不等于没有：后来存新的，不认识的那些不能当成不要的删掉，下次还在"""
        store = self.store()
        for cid in ('a', 'b'):
            store.put(cid, {'url': cid}, {})
        store = self.again(store)
        with mock.patch.object(store, '_open', side_effect=sqlite3.OperationalError('database is locked')), self.assertLogs('app.result_store', 'WARNING'):
            self.assertEqual(store.ids(), ([], []))
        store.put('c', {'url': 'c'}, {})
        store.put('d', {'url': 'd'}, {})
        self.assertTrue(store.arrange(['c']))
        store = self.again(store)
        self.assertEqual(sorted(store.ids()[0]), ['a', 'b', 'c'])           # d 是这次存的，不要了就真的删
        self.assertTrue(store.arrange(['c']))
        self.assertEqual(self.again(store).ids(), (['c'], []))

    def test_a_broken_head(self):
        store = self.store()
        for n in range(3):
            store.put(f'c{n}', {'url': str(n)}, {})
        store.close()
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE cards SET head='{' WHERE id='c1'")
        db.close()
        store = self.store()
        self.assertEqual((store.ids()[0], store.one('c1'), store.one('c2')), (['c0', 'c2'], None, ({'url': '2'}, {})))
        self.assertEqual(store.drop(lambda head: head['url'] == '0'), ['c0', 'c1'])


class PhoneResultsTest(unittest.TestCase):
    """手机上存一张、读一张：读回来的和刚解析好时交给界面的一模一样，接着下载、翻页都能用"""
    def setUp(self):
        sys.path.insert(0, BRIDGE)
        self.addCleanup(sys.path.remove, BRIDGE)
        import android_bridge as b
        from app.history import History, video_key
        self.b, self.video_key = b, video_key
        history = History(':memory:')
        self.addCleanup(history.conn.close)
        self.path = os.path.join(tempfile.mkdtemp(dir=_TMP), 'results.db')
        for name, value in (('_history', history), ('_core', core), ('_kept', ResultStore(self.path))):
            self.enterContext(mock.patch.object(b, name, value))
        self.addCleanup(lambda: b._kept.close())
        self.users = dict(b.results._users)

    def tearDown(self):
        self.assertEqual(self.b.results._users, self.users)         # 都归还了

    def parsed(self, info, locked='', probe=False):
        got = self.b._video_result(info, info['webpage_url'], None, types.SimpleNamespace(locked_formats=locked), probe=probe)
        self.assertNotIn('error', got)
        return json.loads(json.dumps(got))

    def keep(self, sid, head, got=None, sheet=''):
        """存好就把解析结果归还：手机上卡片没了，等着写的那一份要自己拿着"""
        key = got['key'] if got else ''
        self.b.keep_result(sid, json.dumps(head), True, key, sheet)
        self.b.release_result(key)

    def back(self, sid):
        """重启手机再打开：一打开就先看存着哪几张"""
        self.b._kept.close()
        self.b._kept = ResultStore(self.path)
        self.b.kept_ids()
        return json.loads(self.b.kept_open(sid) or 'null')

    def test_the_same_card(self):
        vp9 = {'format_id': '313', 'url': 'https://a/vp9', 'ext': 'webm', 'vcodec': 'vp9', 'acodec': 'none', 'height': 2160, 'width': 3840, 'fps': 30, 'tbr': 9000}
        opus = {'format_id': '251', 'url': 'https://a/opus', 'ext': 'webm', 'vcodec': 'none', 'acodec': 'opus', 'abr': 128}
        aac = {'format_id': '140', 'url': 'https://a/aac', 'ext': 'm4a', 'vcodec': 'none', 'acodec': 'mp4a.40.2', 'abr': 128}
        h264 = {'format_id': '137', 'url': 'https://a/h264', 'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'none', 'height': 1080, 'width': 1920, 'fps': 30, 'tbr': 4000}
        subs = [{'url': 'https://a/s', 'ext': 'vtt'}]
        pictures = [{'url': f'https://a/{i}.jpg', 'urls': [f'https://a/{i}.jpg'], 'thumb': f'https://a/t{i}.jpg', 'ext': 'jpg', 'width': 1080, 'height': 1440,
                     **({'live': {'url': 'https://a/l.mp4', 'urls': ['https://a/l.mp4']}} if i == 1 else {})} for i in range(3)]
        infos = {
            'youtube': _video(extractor_key='Youtube', webpage_url='https://www.youtube.com/watch?v=1', formats=[vp9, opus, aac, h264], subtitles={'en': subs},
                              automatic_captions={'zh-Hans': subs, 'en-orig': subs, 'fr': subs}, language='en', uploader='作者', comment_count=3),
            'unseen': _video(1, formats=[{**_video(1)['formats'][0], 'vd_unconfirmed': 'timeout'}]),
            'gallery': _video(2, formats=[], vd_gallery=pictures),
            'novel': {'extractor_key': 'PixivNovel', 'id': 'novel-345', 'title': '小说', 'uploader': '作者', 'webpage_url': 'https://www.pixiv.net/novel/show.php?id=345',
                      'thumbnail': '', 'vd_pixiv_uid': '99', 'vd_novel': {'kind': 'novel', 'id': '345', 'count': 1, 'series_id': '456', 'series_title': '书'}},
            'bilibili': _video(3, extractor_key='BiliBili', webpage_url='https://www.bilibili.com/video/BV1xx411c7mD', subtitles={'danmaku': subs}),
        }
        self.assertEqual({k: core.is_gallery(v) for k, v in infos.items()}['gallery'], True)
        with mock.patch.object(self.b, '_media_caps', types.SimpleNamespace(container_for=lambda *_a: 'webm')):
            for name, info in infos.items():
                with self.subTest(name):
                    got = self.parsed(info, locked='1080P 高码率' if name == 'bilibili' else '')
                    head = {'url': info['webpage_url'], 'state': 'ok', 'locked': got['locked'], 'pick': [1]}
                    self.keep(name, head, got)
                    back = self.back(name)
                    self.assertEqual(back['head'], head)
                    result = back['result']
                    key = result.pop('key')
                    self.assertNotEqual(key, got.pop('key'))
                    self.assertEqual(result, got)
                    for row in got['options']:              # 下载时认得出选的是哪一种
                        self.assertGreaterEqual(self.b.results.selection(key, row['choice'])[2], 0)
                    self.b.release_result(key)
        self.assertEqual(self.b._history.parse_count(), len(infos))         # 读回来不再记一次解析记录

    def downloaded_before(self, look):
        """抖音的 60 帧，2.9.8 不知道是几帧，记的是「原画1080p」，现在叫「原画1080p60」：还是同一份，不能当成没下过。两种都列着的、两边都知道是几帧的分得开；别的网站两种本来就是两份。
        look：给一个视频，返回卡片上写着下过哪几种"""
        def quality(info, *rows):
            return dict(info, formats=[{'format_id': f'{note}{fps}', 'url': 'https://a/v', 'ext': 'mp4', 'vcodec': 'h264', 'acodec': 'aac', 'width': 1920, 'height': 1080,
                                        'fps': fps, 'format_note': note} for note, fps in rows])
        douyin = {**_video(5), 'extractor_key': 'DouyinShare'}
        other = {**_video(6), 'extractor_key': 'Youtube'}
        for name, info, rows, was, want in (
                ('60 帧', douyin, [('原画', 60), (None, 60)], ['原画1080p', '1080p'], ['原画1080p60', '1080p60']),
                ('这次没查到几帧', douyin, [('原画', None)], ['原画1080p60'], ['原画1080p']),
                ('两种都有', douyin, [(None, 60), (None, 30)], ['1080p', '1080p60'], ['1080p', '1080p60']),
                ('记着是 30 帧', douyin, [(None, 60)], [('1080p', 30)], ['1080p']),
                ('名字里没写，记着是 60 帧', douyin, [(None, 60)], [('1080p', 59.94)], ['1080p60']),
                ('叫法一样，记着是 60 帧', douyin, [(None, 30)], [('1080p', 60)], ['1080p60']),
                ('记着是 60 帧，两种都有', douyin, [(None, 60), (None, 30)], [('1080p', 60)], ['1080p60']),
                ('25 帧和 30 帧，名字里都不写', douyin, [(None, 30)], [('1080p', 25)], ['1080p']),
                ('50 帧和 60 帧', douyin, [(None, 60)], ['1080p50'], ['1080p50']),
                ('这次写明是 30 帧', douyin, [(None, 30)], [('1080p60', 60)], ['1080p60']),
                ('只剪了一段的', douyin, [('原画', 60)], ['原画1080p] [片段 0m02s-0m05s'], ['原画1080p] [片段 0m02s-0m05s']),
                ('别的网站', other, [(None, 60)], ['1080p'], ['1080p'])):
            with self.subTest(name):
                self.b._history.conn.execute('DELETE FROM downloads')
                info = quality(info, *rows)
                for n, row in enumerate(was):
                    tag, fps = row if isinstance(row, tuple) else (row, 0)
                    self.b._history.add_record(self.video_key(info), 't', '抖音', '', info['webpage_url'], tag, f'content://{n}', 1, meta={'fps': fps} if fps else None)
                self.assertEqual(sorted(h['quality'] for h in look(info)), sorted(want))

    def test_downloaded_before(self):
        def phone(info):
            got = self.parsed(info)
            self.b.release_result(got['key'])
            return got['history']
        self.downloaded_before(phone)

    @needs('PySide6')
    def test_downloaded_before_on_desktop(self):
        from app.history_page import HistoryPage
        self.downloaded_before(lambda info: HistoryPage._history_of(types.SimpleNamespace(history=self.b._history),
                                                                    types.SimpleNamespace(info=info, options=core.build_options(info))))

    def test_lists(self):
        """主页、收藏夹：翻到第几页、正在看哪个来源都在；播放列表没有来源，也照样"""
        entries = [{'url': f'https://www.bilibili.com/video/BV{i}', 'title': f'第 {i} 个', 'duration': 60} for i in range(4)]
        col = {'kind': '主页', 'title': '甲', 'platform': 'B站', 'uploader': '甲', 'entries': entries[:2], 'source': 'up:1', 'posts': {'next': 2, 'total': 9, 'note': ''},
               'sources': [{'key': 'up:1', 'label': '投稿视频', 'count': 9, 'mid': 1}, {'key': 'fav:2', 'label': '收藏夹', 'count': 3, 'id': 2}]}
        sheet = self.b._list_sheet(col)
        now = {'kind': '主页', 'title': '甲', 'current': -1, 'entries': entries[2:], 'source': 'fav:2', 'posts': None}     # 换了来源
        self.keep('list', {'url': 'https://space.bilibili.com/1', 'state': 'list'}, sheet, json.dumps(now))
        back = self.back('list')['result']['playlist']
        self.assertEqual((back['entries'], back['source'], back['posts'], back['sources'], back['label'], back['platform']),
                         (entries[2:], 'fav:2', None, sheet['sources'], sheet['label'], 'B站'))
        self.assertEqual(self.b.results.collection(back['key'])['sources'], col['sources'])         # 接着换来源、翻页要用的都在
        self.b.release_result(back['key'])
        # 换来源以前已经翻出来的那几页也在，翻到第几页也记着：不用重新读，正被限流的时候也读不回来
        pages = {'up:1': {'entries': entries, 'posts': {'next': 3, 'total': 9, 'note': ''}}}
        self.keep('pages', {'url': 'https://space.bilibili.com/1', 'state': 'list'}, self.b._list_sheet(col), json.dumps({**now, 'pages': pages}))
        back = self.back('pages')['result']['playlist']
        self.assertEqual((back['pages'], back['source'], back['entries']), (pages, 'fav:2', entries[2:]))
        self.assertNotIn('pages', self.b.results.collection(back['key']))
        self.b.release_result(back['key'])
        plain = {'kind': '播放列表', 'title': '列表', 'current': -1, 'entries': entries, 'platform': 'YouTube', 'label': '播放列表', 'summary': '4 个', 'episodes': 4}
        self.keep('plain', {'url': 'https://www.youtube.com/playlist?list=1', 'state': 'list'}, None, json.dumps(plain))
        numbered = [{**e, 'episode': f'第{i:02d}集'} for i, e in enumerate(entries, 1)]
        self.assertEqual(self.back('plain')['result'], {'playlist': {**plain, 'entries': numbered}})

    def test_collection_of_a_video(self):
        col = {'kind': '合集', 'title': '合集', 'entries': [{'url': 'https://a/1', 'title': '一'}, {'url': 'https://a/2', 'title': '二'}], 'current': 1}
        with mock.patch('app.collection.probe', return_value=col):
            got = self.parsed(_video(), probe=True)
        self.keep('a', {'url': got['url'], 'state': 'ok'}, got)
        result = self.back('a')['result']
        self.assertEqual((got['episode'], result['episode']), ('第02集', '第02集'))
        self.assertEqual(result['collection'], got['collection'])
        self.assertEqual(json.loads(self.b.collection_entries(result['key']))['entries'], col['entries'])
        self.b.release_result(result['key'])

    def test_only_the_link_is_left(self):
        """没解析成的、停着的只有链接；存的时候解析结果已经没了、读出来用不了的，当成还没解析"""
        self.keep('bad', {'url': 'https://a/1', 'state': 'error', 'error': '没有网络'})
        self.assertEqual(self.back('bad'), {'head': {'url': 'https://a/1', 'state': 'error', 'error': '没有网络'}})
        self.keep('wait', {'url': 'https://a/2', 'state': 'wait', 'auto': 1080})
        self.b.keep_result('wait', json.dumps({'url': 'https://a/2', 'state': 'wait'}), False)
        for page in ('https://甲:密码@v.douyin.com/a/', 'https://www.douyin.com/video/1'):      # 停住它的是别的卡片，那一张的网址里带着账号密码
            self.b.keep_result('stop', json.dumps({'url': 'https://a/4', 'state': 'wait', 'stop': {'why': '要验证', 'site': 'douyin.com', 'gate': True, 'page': page}}), True)
            self.assertEqual(json.loads(self.b.kept_open('stop'))['head']['stop']['page'], '' if '@' in page else page)
        self.assertEqual(self.back('wait'), {'head': {'url': 'https://a/2', 'state': 'wait'}})
        self.b.keep_result('gone', json.dumps({'url': 'https://a/3', 'state': 'ok'}), True, 'parse:没有这个')
        self.assertEqual(self.back('gone'), {'head': {'url': 'https://a/3', 'state': 'wait'}})
        got = self.parsed(_video())
        self.keep('hdr', {'url': got['url'], 'state': 'ok'}, got)
        with mock.patch.object(self.b, '_phone_options', lambda info: (info, [])):          # 关掉了「显示 HDR」
            self.assertNotIn('result', self.back('hdr'))
        self.assertIsNone(self.back('没有这一张'))
        self.b.keep_order(json.dumps(['hdr', 'bad']), json.dumps(['wait']))
        self.assertEqual(json.loads(self.b.kept_ids()), [['hdr', 'bad'], ['wait']])

    def test_private_and_changed_pixiv(self):
        """私密收藏那一页、网址里带着账号密码的不存；换了 Pixiv 账号，读到的作品去掉，没解析成的留着。
        从选集里勾的、说好解析完就下载的不留：不能登录了另一个账号，重开以后自己下起来"""
        url, work = 'https://www.pixiv.net/users/11/bookmarks/artworks', 'https://www.pixiv.net/artworks/1'
        for sid, link, state, more in (('private', url + '?rest=hide', 'wait', {}), ('password', 'https://me:secret@a.com/1', 'wait', {}), ('public', url, 'wait', {}),
                                       ('failed', work, 'error', {}), ('listed', work, 'error', {'listed': True}), ('auto', work, 'error', {'auto': 0}),
                                       ('other', 'https://a/1', 'wait', {'auto': 1080})):
            self.keep(sid, {'url': link, 'state': state, **more})
        self.assertEqual(json.loads(self.b.kept_ids())[0], ['public', 'failed', 'listed', 'auto', 'other'])
        self.assertEqual(json.loads(self.b.kept_drop_pixiv()), ['public', 'listed', 'auto'])
        self.assertEqual(json.loads(self.b.kept_ids())[0], ['failed', 'other'])

    def test_only_the_link_of_these_is_left(self):
        """从网页里找到的（地址带着签名，过期了也没法重新解析）、B站 的稍后再看和私密收藏夹（换了账号就不该看到）：只留链接。
        藏在别的来源里的私密收藏夹，名字也不留"""
        info = _video(id='sniff_1', extractor_key='Generic')
        self.keep('sniff', {'url': info['webpage_url'], 'state': 'ok'}, self.parsed(info))
        self.assertEqual(self.back('sniff'), {'head': {'url': info['webpage_url'], 'state': 'wait'}})
        entries = [{'url': 'https://www.bilibili.com/video/BV1', 'title': '第 1 个'}]
        sources = [{'key': 'up:1', 'kind': '投稿视频', 'label': '投稿视频', 'count': 9, 'mid': 1},
                   {'key': 'fav:2', 'kind': '收藏夹', 'label': '收藏夹 · 悄悄看的', 'count': 3, 'id': 2, 'private': True},
                   {'key': 'watchlater', 'kind': '稍后再看', 'label': '稍后再看', 'count': 4}]
        head = {'url': 'https://space.bilibili.com/1', 'state': 'list'}
        for now, kept in (('up:1', True), ('fav:2', False), ('watchlater', False)):
            with self.subTest(now):
                col = {'kind': '主页', 'title': '甲', 'platform': 'B站', 'uploader': '甲', 'entries': entries, 'source': 'up:1', 'sources': sources}
                sheet = self.b._list_sheet(col)
                self.keep(now, head, sheet, json.dumps({'kind': '主页', 'title': '甲', 'current': -1, 'entries': entries, 'source': now, 'posts': None}))
                with open(self.path, 'rb') as f:
                    self.assertNotIn('悄悄看的'.encode(), f.read())
                back = self.back(now)
                if not kept:
                    self.assertEqual(back, {'head': {**head, 'state': 'wait'}})
                    continue
                got = back['result']['playlist']
                self.assertEqual([s['key'] for s in got['sources']], ['up:1'])
                self.b.release_result(got['key'])

    def test_not_written(self):
        """没写进去的要告诉界面，过一会儿再存"""
        with mock.patch.object(self.b._kept, '_open', side_effect=sqlite3.OperationalError('disk is full')), self.assertLogs('app.result_store', 'WARNING'):
            self.assertFalse(self.b.keep_result('a', json.dumps({'url': 'https://a/1', 'state': 'wait'}), True))
            self.assertFalse(self.b.keep_order('["a"]', '[]'))
        self.assertTrue(self.b.keep_result('a', json.dumps({'url': 'https://a/1', 'state': 'wait'}), True))
        self.assertTrue(self.b.keep_order('["a"]', '[]'))

    def test_only_hdr(self):
        """只有 HDR 的视频，重开以后「显示 HDR」关着：和刚解析时一样要先说清楚，不能悄悄变成只下声音"""
        hdr = {'format_id': '1', 'url': 'https://a/1', 'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'none', 'height': 1080, 'width': 1920, 'dynamic_range': 'HDR10'}
        sound = {'format_id': '2', 'url': 'https://a/2', 'ext': 'm4a', 'vcodec': 'none', 'acodec': 'mp4a.40.2', 'abr': 128}
        got = self.parsed(_video(formats=[sound, hdr]))
        self.assertIn('video', [o['kind'] for o in got['options']])
        self.keep('hdr', {'url': got['url'], 'state': 'ok'}, got)
        with mock.patch.object(self.b, '_show_hdr', False):
            self.assertNotIn('result', self.back('hdr'))        # 界面看见没有结果，就当成还没解析
