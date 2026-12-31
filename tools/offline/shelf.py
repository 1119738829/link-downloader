"""仅模拟番茄网页版的书架响应，账号及书名均为测试数据。"""
import json
import time
import unittest
from unittest.mock import patch

import requests

from app import fanqie
from .support import _cookie, core_settings

_SITE = 'https://fanqienovel.com'
_LONG = '7312345678901234567'
_COVER = 'https://p3-novel-sign.byteimg.com/novel-pic/cover.image'


def response(data=None, *, code=0, status=200, **headers):
    r = requests.Response()
    r.status_code = status
    r.headers.update(headers)
    r._content = json.dumps({'data': data, 'code': code, 'message': '不应回显'}).encode()
    return r


def detail(book_id, genre='0', visible=3942, cover=_COVER):
    return dict(book_id=book_id, book_name='书' + book_id, thumb_url=cover, genre=genre, book_type='0',
                visibility_info=json.dumps({'2503': {'final_platform_visibility': visible}}))


def one(cover=_COVER):
    return [response(dict(book_shelf_info=[dict(book_id=_LONG, book_type=0)])),
            response(dict(bookList=[detail(_LONG, cover=cover)]))]


class ShelfTest(unittest.TestCase):
    def setUp(self):
        self.settings = core_settings()
        self.account = _cookie('sessionid', self.id(), '.fanqienovel.com')
        self.cookies = self.enterContext(patch.object(fanqie, '_cookies', return_value=[self.account]))
        self.net = self.enterContext(patch.object(requests.Session, 'request'))

    def read(self, **kwargs):
        return fanqie.bookshelf(self.settings, cookie_path='test', **kwargs)

    def test_order_groups_visibility_and_urls(self):
        items = [dict(book_id=_LONG, book_type=0, group_id='9', group_name=' 测试  分组 '),
                 dict(book_id='1', book_type=1), dict(book_id='2', book_type=1),
                 dict(book_id='3', book_type=0), dict(book_id='4', book_type=0), dict(book_id='1', book_type='0')]
        self.net.side_effect = [response(dict(book_shelf_info=items)), response(dict(bookList=[
            detail('1', genre='6', cover='https://p3.byteimg.com.evil.test/a'), detail('2'),
            detail('3', genre='8'), detail('4', visible=0), detail(_LONG), detail('99')]))]
        result = self.read()
        self.assertEqual(result['books'], [
            dict(title='书' + _LONG, group='测试 分组', url=_SITE + '/page/' + _LONG, cover=_COVER),
            dict(title='书1', group='', url=_SITE + '/page/1', cover='')])
        self.assertEqual(result['skipped'], 3)
        self.assertNotIn(self.account.value, str(result))
        get, post = self.net.call_args_list
        self.assertIn('/bookshelf/info/v:version/', get.args[1])
        self.assertEqual(post.args[1], _SITE + '/api/book/simple/info')
        self.assertEqual(post.kwargs['json']['book_ids'], [_LONG, '1', '2', '3', '4'])
        for call in (get, post):
            self.assertFalse(call.kwargs['allow_redirects'])
            self.assertEqual(call.kwargs['headers']['Referer'], _SITE + '/bookshelf')

    def test_account_switch_and_logout(self):
        self.net.side_effect = one() + [response(dict(book_shelf_info=[]))]
        token = self.read()['account']
        self.assertTrue(fanqie.shelf_current(token, cookie_path='test'))
        self.account.value = '另一个账号'
        self.assertFalse(fanqie.shelf_current(token, cookie_path='test'))
        self.assertEqual(self.read()['books'], [])
        self.cookies.return_value = []
        with self.assertRaises(fanqie.LoginRequired):
            self.read()
        self.assertEqual(self.net.call_count, 3)

    def test_account_changed_while_loading(self):
        self.cookies.side_effect = [[self.account], []]
        self.net.side_effect = one()
        with self.assertRaises(fanqie.LoginRequired):
            self.read()

    def test_reuse_refresh_and_expiry(self):
        now = int(time.time())
        self.net.side_effect = one(_COVER + '?x-expires=' + str(now + 300)) + one() * 3
        with patch('time.time', return_value=now) as clock:
            first = self.read()
            first['books'].clear()
            self.assertEqual(len(self.read()['books']), 1)
            self.assertEqual(self.net.call_count, 2)
            clock.return_value += 301
            self.assertEqual(self.read()['books'][0]['cover'], _COVER)
            self.assertEqual(self.net.call_count, 4)
            self.read(refresh=True)
            self.assertEqual(self.net.call_count, 6)
            clock.return_value += 5 * 3600
            self.read()
            self.assertEqual(self.net.call_count, 6)
            clock.return_value += 3601
            self.read()
            self.assertEqual(self.net.call_count, 8)

    def test_no_private_error_details_or_cached_failures(self):
        self.net.side_effect = [one()[0], response(status=403), response(code=-1),
                                response(**{'bdturing-verify': '不应回显'}), response({}),
                                requests.Timeout('不应回显'), *one()]
        for kind in [fanqie.LoginRequired, fanqie.LoginRequired, fanqie.FanqieError,
                     fanqie.FanqieError, fanqie.FanqieError]:
            with self.assertRaises(kind) as error:
                self.read()
            self.assertNotIn('不应回显', str(error.exception))
        self.assertEqual(len(self.read()['books']), 1)
