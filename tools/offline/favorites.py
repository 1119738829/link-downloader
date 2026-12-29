"""收藏夹的变更、重开、过期与清理（两端共用）。"""
import json
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from app import parse_cache
from app.favorites import Favorites, favorite_url
from app.parse_cache import ParseCache
from .parse_cache import DOUYIN, BILI, DAY, HOUR, _info


class FavoritesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.minutes, self.now, self.logins = 1440, time.time(), {}
        self.enterContext(mock.patch.object(parse_cache, 'time', mock.Mock(time=lambda: self.now)))
        self.open()

    def open(self):
        self.cache = ParseCache(os.path.join(self.root, 'parsed.db'), lambda: self.minutes, lambda: self.logins)
        self.addCleanup(self.cache.close)
        self.fav = Favorites(os.path.join(self.root, 'favorites.db'), self.cache)
        self.cache.load()

    def request(self, op='list', **kwargs):
        res = self.fav.run(dict(op=op, **kwargs))
        self.assertNotIn('error', res)
        return res

    def test_folders_and_multiple_selection(self):
        self.assertEqual(self.request()['items'], [])
        self.request('add', url=DOUYIN, title='你好', uploader='作者', platform='抖音')
        other = DOUYIN + '?from=xyz'
        self.request('add', url=other, title='换了分享参数')
        check = self.request('check', check=[other, BILI])
        self.assertEqual(check, {'checked': {other: DOUYIN}})
        self.request('add', url=BILI)
        self.request('add', url=BILI + '?p=2')
        res = self.request('create', name='  学习 ', urls=[other, BILI])
        fid = res['folders'][0]['id']
        self.assertEqual([i['folder'] for i in res['items']], [0, fid, fid])
        for name in ('学习', '全部', '未分类', 'x' * 41, ' '):
            self.assertIn('error', self.fav.run(dict(op='create', name=name)))
        self.request('rename', folder=fid, name='剪辑')
        self.request('move', folder=0, url=other)
        self.request('retitle', url=other, title='晚霞')
        self.cache.close()
        self.open()
        res = self.request()
        self.assertEqual([i['folder'] for i in res['items']], [0, fid, 0])
        self.assertEqual(res['folders'], [{'id': fid, 'name': '剪辑'}])
        self.assertEqual((res['items'][-1]['title'], res['items'][-1]['uploader']), ('晚霞', '作者'))
        self.assertTrue(all(i['folder'] == 0 for i in self.request('delete', folder=fid)['items']))
        self.assertIn('error', self.fav.run(dict(op='move', folder=fid, url=BILI)))
        self.assertEqual(len(self.request('remove', urls=[other, BILI])['items']), 1)

    def test_lifetime_and_clear_in_isolation(self):
        self.cache.put(DOUYIN, [(_info(), '')])
        self.cache.put(BILI, [(_info(BILI, 'BiliBili'), '')])
        res = self.request('add', url=DOUYIN)
        self.assertGreater(res['bytes'], 0)
        self.assertTrue(res['items'][0]['cached'])
        self.assertEqual(self.request('cached', url=DOUYIN), {'cached': True})
        self.cache.clear(False)
        self.assertTrue(self.cache.has(DOUYIN))
        self.assertFalse(self.cache.has(BILI))
        self.now += 8 * DAY
        self.cache.close()
        self.open()
        self.assertTrue(self.cache.get(DOUYIN))
        self.cache.put(BILI, [(_info(BILI, 'BiliBili', thumbnail=''), '')])
        before = self.cache.begin()
        res = self.request('clear')
        self.assertEqual(self.request('cached', url=DOUYIN), {'cached': False})
        self.assertEqual((res['bytes'], res['items'][0]['cached']), (0, False))
        self.assertFalse(self.cache.put(DOUYIN, [(_info(), '')], since=before))
        self.assertTrue(self.cache.has(BILI))
        self.cache.close()
        self.open()
        self.assertIsNone(self.cache.get(DOUYIN))
        self.assertEqual(len(self.request()['items']), 1)

    def test_real_deadlines_login_and_upgrade(self):
        self.request('add', url=BILI)
        media = f'https://cdn.example/movie?deadline={int(self.now) + 3 * HOUR}'
        self.cache.put(BILI, [(_info(BILI, 'BiliBili', at=media), '')])
        self.now += 3 * HOUR
        self.assertIsNone(self.cache.get(BILI))
        self.cache.put(BILI, [(_info(BILI, 'BiliBili'), '')])
        self.logins['bilibili.com'] = 4
        self.assertIsNone(self.cache.get(BILI))
        self.cache.put(BILI, [(_info(BILI, 'BiliBili'), '')])
        self.cache.close()
        with mock.patch.object(parse_cache, 'APP_VERSION', '99.0'):
            self.open()
        self.assertFalse(self.cache.has(BILI))
        self.assertEqual(len(self.request()['items']), 1)

    def test_disabled_normal_cache_and_unstar(self):
        self.minutes = 0
        self.cache.put(DOUYIN, [(_info(), '')])
        self.assertFalse(self.cache.has(DOUYIN))
        self.request('add', url=DOUYIN)
        self.assertTrue(self.cache.get(DOUYIN))
        self.request('remove', url=DOUYIN)
        self.assertFalse(self.cache.has(DOUYIN))
        self.request('add', url=BILI)
        self.assertTrue(self.cache.put(BILI, [(_info(BILI, 'BiliBili'), '')]))
        self.cache.forget('bilibili.com')
        self.assertIsNone(self.cache.get(BILI))

    def test_inflight_clear_only_its_own_group(self):
        self.request('add', url=DOUYIN)
        for starred in (False, True):
            before = self.cache.begin()
            self.cache.clear(starred)
            self.assertEqual(self.cache.put(DOUYIN, [(_info(), '')], since=before), not starred)
            self.assertEqual(self.cache.put(BILI, [(_info(BILI, 'BiliBili'), '')], since=before), starred)

    def test_clear_during_insert(self):
        self.request('add', url=DOUYIN)
        db = self.cache._open()
        db.set_trace_callback(lambda sql: self.cache.clear(True) if sql.startswith('INSERT') else None)
        self.assertFalse(self.cache.put(DOUYIN, [(_info(), '')]))
        self.assertFalse(self.cache.has(DOUYIN))
        self.cache.sweep()
        self.cache.close()
        self.open()
        self.assertFalse(self.cache.has(DOUYIN))

    def test_promote_keeps_newest(self):
        self.minutes = 0
        self.cache.put(DOUYIN, [(_info(title='旧'), '')])
        self.now += 1
        self.minutes = 30
        self.cache.put(DOUYIN, [(_info(title='新'), '')])
        self.request('add', url=DOUYIN)
        self.assertEqual(self.cache.get(DOUYIN).videos[0][0]['title'], '新')

    def test_promote_only_recent(self):
        self.minutes = 0
        self.cache.put(DOUYIN, [(_info(), '')])
        self.now += HOUR + 1
        self.request('add', url=DOUYIN)
        self.assertFalse(self.cache.has(DOUYIN))

    def test_independent_limits(self):
        self.request('add', url=BILI)
        self.cache.put(BILI, [(_info(BILI, 'BiliBili', thumbnail=''), '')])
        with mock.patch.object(parse_cache, 'MOST', 1):
            self.cache.put(DOUYIN, [(_info(), '')])
            self.assertTrue(self.cache.has(BILI))
            self.assertFalse(self.cache.has(DOUYIN))
        with mock.patch.object(parse_cache, 'FAVORITE_MOST', 1):
            self.cache.put(DOUYIN, [(_info(), '')])
            self.cache.sweep()
            self.assertFalse(self.cache.has(BILI))
            self.assertTrue(self.cache.has(DOUYIN))
        self.assertTrue(self.fav.contains(BILI))

    def test_public_entries_only(self):
        for url in ('https://t.me/+abcdef', 'https://t.me/c/123/2', 'https://t.me/joinchat/abc',
                    'tg://resolve?xdomain=public', 'tg://resolve?domain=public&start=secret', 'magnet:?fake=xt=urn:123',
                    'https://www.pixiv.net:443/users/123/bookmarks/artworks?rest=hide',
                    'https://www.bilibili.com/list/watchlater', 'https://fake:99999/a', 'http://a b/', 'http://name@host/', 'https://foo\\bar/'):
            self.assertFalse(favorite_url(url), url)
        self.assertEqual(favorite_url('tg://resolve?domain=example&post=3'), 'https://t.me/example/3')
        self.assertEqual(favorite_url('https://t.me/s/example/3?single'), 'https://t.me/example/3')
        magnet = 'magnet:?xt=urn:btih:' + '0' * 40 + '&dn=a'
        self.assertEqual(favorite_url(magnet.replace(':btih:', '%3Abtih%3A')), magnet)
        self.assertEqual(favorite_url(magnet + '&tr=https://tracker.example/private'), magnet)

    def test_private_and_broken_database(self):
        for url in ('file:///tmp/secret', 'https://a:b@example.com/', 'tg://saved', '', 'https://a.example/\nhttps://b.example'):
            self.assertIn('error', self.fav.run(dict(op='add', url=url)))
        self.request('add', url=BILI)
        with mock.patch('app.favorites.sqlite3.connect', side_effect=sqlite3.OperationalError('locked')):
            self.assertIn('error', self.fav.run(dict(op='remove', url=BILI)))
        self.assertTrue(self.fav.contains(BILI))
        self.assertNotIn('secret', json.dumps(self.request()))
