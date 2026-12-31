"""快手主页和短剧。只给网页端公开的字段，分享者、相关推荐不能混进待下载列表。"""
import json
import tempfile
import subprocess
import unittest
from unittest import mock

from app import core, explain, fastdl
from testkit import PROGRAMS, needs_program
from . import sites
from .support import _cookie, core_settings

HOME = 'https://www.kuaishou.com/profile/'
WORK = 'https://www.kuaishou.com/short-video/'
MOBILE = 'https://c.kuaishou.com/fw/user/'
SHORT = 'https://v.kuaishou.com/Abc'
UID = '3xauthor'


def profile(public='0', private='0'):
    return {'profile': {'eid': UID, 'kwaiId': 'alias', 'user_name': '目标作者',
                        'headurl': 'https://static.yximgs.com/a.jpg'},
            'ownerCount': {'photo_public': 6},
            'showPhotoCollectTab': True,
            'userSettingOption': {'not_public_collect': public, 'privacy_user': private}}


def share(user=None):
    return 'window.INIT_STATE=' + json.dumps({
        'sender': {'userProfile': dict(profile(), profile={'eid': 'sender', 'user_name': '分享者'})},
        'target': {'userProfile': user or profile()},
        'list': {'feeds': [
            {'photoId': 21, 'share_info': '?photoId=a1&shareToken=discard', 'userEid': UID,
             'caption': '相册', 'photoType': 'PHOTO_ATLAS', 'coverUrls': [{'url': 'https://img.kwimgs.com/a.jpg'}]},
            {'photoId': 22, 'share_info': '?photoId=other', 'userEid': 'sender', 'caption': '隐私'},
            {'photoId': 23, 'share_info': '?photoId=a2&photoId=a3', 'userEid': UID},
        ]}})


def series(sid='drama1', **kw):
    return dict({'serialId': sid, 'valid': True, 'show': True, 'title': '同名剧', 'msg': '共3集'}, **kw)


def single(aid, serial):
    return {'photo': {'photoId': 120, 'share_info': '?photoId=' + aid + '&shareToken=discard',
                      'userEid': UID, 'caption': '同名剧', 'mainMvUrls': [{'url': 'https://v.yximgs.com/v.mp4'}]},
            'serialInfo': serial}


def feed(aid, title='同名剧', author=UID, **kw):
    return dict(id=aid, title=title, author=author, time=1680000000000, duration=63900,
                cover='https://img.kwimgs.com/b.jpg', **kw)


def posts(*items, more=False, public=False, **kw):
    return dict(items=list(items), more=more, public=public, **kw)


class Web:
    def __init__(self, *results):
        self.urls, self.results, self.closed = [], iter(results), []

    def openPosts(self, key, url, observer, cookies):
        self.urls.append(url)
        return True

    def readPosts(self, key, js):
        return json.dumps(next(self.results))

    def closePosts(self, key):
        self.closed.append(key)


class KuaishouListsTest(unittest.TestCase):
    def setUp(self):
        from app import ks_lists as ks
        self.ks = ks
        self.addCleanup(ks.close_all)
        self.enterContext(mock.patch.object(ks.pacing, 'wait'))
        self.enterContext(mock.patch.object(ks, '_inspect', side_effect=AssertionError('不应联网')))

    def web(self, *results):
        web = Web(*results)
        self.enterContext(mock.patch.object(self.ks, 'phone', web))
        return web

    @staticmethod
    def extract(url, **kw):
        return sites.ShareLinkTest().run_ie('KuaishouShare', url, **kw)

    def test_hosts(self):
        cls = core.yt().extractors.KuaishouShareIE
        for base in (HOME, MOBILE, 'https://live.kuaishou.com/profile/', 'https://m.gifshow.com/fw/user/'):
            url = base + UID + '/?x=1'
            self.assertTrue(cls.suitable(url))
            self.assertFalse(explain.page_kind(url))
        for url in ('https://www.kuaishou.com.evil.test/profile/id', HOME + 'a/b', HOME + '..',
                    'https://untrusted.kuaishou.com/fw/user/a', HOME, HOME + 'a%2fb'):
            self.assertFalse(cls.suitable(url), url)

    def test_local_catalog_distinguishes_reruns_and_restores_official_selection_order(self):
        from app import ks_catalog, collection
        data = dict(uid=UID, id='drama1', total=3, title='同名剧')
        with tempfile.TemporaryDirectory() as folder, mock.patch('app.config.data_root', return_value=folder):
            text = ks_catalog.dumps(data, ['part1', 'part2', 'part3'])
            sheet = ks_catalog.install(text)
            self.assertEqual([e['episode'] for e in sheet['entries']], ['第01集', '第02集', '第03集'])
            self.assertIn('本机选集清单', sheet['note'])
            self.assertEqual(sheet['current'], -1)
            self.assertIsNone(ks_catalog.find(dict(data, uid='other'), 'part2'))
            self.assertIsNone(ks_catalog.find(dict(data, id='another'), 'part2'))
            self.assertIsNone(ks_catalog.find(dict(data, total=4), 'part2'))
            self.assertIsNone(ks_catalog.find(dict(data, episode=1), 'part2'))
            self.assertIsNone(ks_catalog.find(data, 'other'))
            with mock.patch.object(self.ks, '_login', side_effect=AssertionError('本机清单无需再次翻作者主页')):
                one = collection.probe(dict(id='part2', extractor_key='KuaishouShare', ks_series=data), '', None)
                self.assertEqual(collection.position(one), '2/3')
                collection.load_lazy(one, self.fail, core_settings())
                self.assertEqual(one['current'], 1)
                self.assertEqual([e['url'] for e in one['entries']], [WORK + 'part' + str(i) for i in (1, 2, 3)])
                self.web(posts(feed('recent', '最近的作品')))
                profile = collection.from_playlist(self.extract(HOME + UID))
                self.assertIn('ksseries:drama1', [s['key'] for s in profile['sources']])
                self.assertEqual(len(collection.switch(profile, 'ksseries:drama1', core_settings())), 3)
                self.assertIn('本机选集清单', profile['note'])
            self.assertEqual(ks_catalog.for_author('other'), [])

    def test_local_catalog_cannot_supply_arbitrary_urls_extra_items_or_paths(self):
        from app import ks_catalog
        with tempfile.TemporaryDirectory() as folder, mock.patch('app.config.data_root', return_value=folder):
            data = dict(uid=UID, id='drama1', total=2, title='同名剧')
            valid = ks_catalog.dumps(data, ['part1', 'part2'])
            for bad in [valid.replace(WORK, 'https://example.org/'), valid.replace(UID, '../other'),
                        valid.replace('part2', 'part1'), valid.replace('part1', 'part1?shareToken=x'),
                        valid.replace('drama1', 'x/y'), valid.replace('第2集', '第3集'),
                        valid + 'https://example.org/', valid[:valid.index('part2')], '无格式的标题']:
                with self.subTest(n=len(bad)), self.assertRaises(ValueError):
                    ks_catalog.install(bad)
            self.assertFalse(ks_catalog.for_author(UID))
            ks_catalog.install(valid)
            self.assertEqual(len(ks_catalog.for_author(UID)), 1)
            self.assertEqual(ks_catalog.for_author('../other'), [])
            self.assertIsNone(ks_catalog.find(dict(data, paid=True), 'part1'))

    def test_reopening_a_stale_single_keeps_the_verified_series_and_finds_a_later_import(self):
        from app import collection, ks_catalog
        data = dict(uid=UID, id='series', total=3, title='同名剧', episode=2)
        with tempfile.TemporaryDirectory() as folder, mock.patch('app.config.data_root', return_value=folder):
            self.web(posts(feed('a'), feed('b'), more=True))
            self.ks._inspect.side_effect = lambda aid, _: dict(data, episode={'a': 1, 'b': 2, 'c': 3}[aid])
            col = collection.probe(dict(id='b', extractor_key='KuaishouShare', ks_series=data), '', None)
            collection.load_lazy(col, None, core_settings())
            source = col['sources'][0]
            rows, cursor = self.ks.post_page(source, col['posts'], {WORK + 'b'})
            self.assertEqual([e['id'] for e in rows], ['a'])
            col['entries'].extend(rows)
            col['posts'] = cursor
            self.ks.close_all()
            self.web(posts(feed('a'), feed('b'), feed('c')))
            self.ks.reopen(col, core_settings())
            self.assertEqual([e['id'] for e in col['entries']], ['b', 'a'])
            self.assertNotEqual(cursor['session'], col['posts']['session'])
            rows, end = self.ks.post_page(col['sources'][0], col['posts'], {WORK + x for x in 'ab'})
            self.assertFalse(end['next'])
            self.assertEqual([e['id'] for e in rows], ['c'])
            self.assertEqual(self.ks._inspect.call_count, 2)
            ks_catalog.install(ks_catalog.dumps(data, ['a', 'b', 'c']))
            self.ks.reopen(col, core_settings())
            self.assertEqual(col['current'], 1)
            self.assertIsNone(col['posts'])
            self.assertEqual([e['id'] for e in col['entries']], ['a', 'b', 'c'])
            self.assertFalse(col.get('sources'))
            self.assertTrue(col.get('local_catalog'))

    def test_work_ids_are_never_truncated(self):
        cls = core.yt().extractors.KuaishouShareIE
        links = [WORK, 'https://m.gifshow.com/fw/photo/', 'https://m.kuaishou.com/fw/long-video/']
        video_id = 'ax9-2_f'
        mobile = 'window.INIT_STATE=' + json.dumps({'current': single(video_id, None)})
        for base in links:
            result = self.extract(base + video_id + '/?x=1', page=lambda _: mobile)
            self.assertEqual(result['id'], video_id)
            self.assertFalse(cls.suitable(base + '3x.name'))
            self.assertFalse(cls.suitable(base + '3x/another'))

    def test_short_drama_accepts_varied_episode_captions_only_after_verification(self):
        self.web(posts(feed('a1', '第1集｜《同名剧》 #短剧'), feed('a2', '第二集 | 同名剧'),
                       feed('wrong', '同名剧（第3集）'), feed('a3', '《同名剧》 第03集 大结局'),
                       feed('other', '同名剧第二季'), feed('similar', '另一个同名剧')))
        def inspect(aid, _):
            return dict(id='other' if aid == 'wrong' else 'series', uid=UID, title='同名剧', total=3)
        self.ks._inspect.side_effect = inspect
        pl = self.extract(HOME + UID)
        col = dict(source='ks:' + UID, sources=pl['vd_sources'], entries=pl['entries'], posts=pl['vd_posts'])
        seed = self.ks.switch(col, 'ksseries:series', core_settings())
        rows, state = self.ks.post_page(col['sources'][0], col['posts'], {seed[0]['url']})
        self.assertEqual([r['id'] for r in seed + rows], ['a1', 'a2', 'a3'])
        self.assertFalse(state['next'])
        self.assertFalse(any(r.get('no') for r in seed + rows))
        self.assertEqual({c.args[0] for c in self.ks._inspect.call_args_list}, {'a1', 'a2', 'a3', 'wrong'})

    def test_epilogue_and_chapter_headings_still_require_same_series(self):
        self.web(posts(feed('similar', '相似清泉 第五十一话'), feed('other', '《清泉》第二季 第51回'),
                       feed('wrong', '《清泉》大结局'), feed('a', '第五十一回《清泉》'),
                       feed('b', '清泉 第52话'), feed('c', '清泉（完结）'), feed('d', '《清泉》大结局（下）')))
        info = dict(id='target', uid=UID, title='清泉', total=5)
        self.ks._inspect.side_effect = lambda aid, _: dict(info, id='other') if aid == 'wrong' else info
        col = self.ks.load_series(info, 'seed', core_settings())
        seen, state = {WORK + 'seed'}, col['posts']
        while state['next']:
            rows, state = self.ks.post_page(col['sources'][0], state, seen)
            self.assertFalse(any(e.get('no') for e in rows))
            seen.update(e['url'] for e in rows)
        self.assertEqual(seen, {WORK + s for s in ('seed', 'a', 'b', 'c', 'd')})
        self.assertEqual({c.args[0] for c in self.ks._inspect.call_args_list}, {'wrong', 'a', 'b', 'c', 'd'})

    def test_caption_preserves_distinct_titles_and_seasons(self):
        for name in ('第51回 《清泉》', '清泉（第五十一话）', '《清泉》｜最终回', '清泉 - 大结局 #短剧',
                     '《清泉》 第01话 新的开始', '【第5话】清泉', '第1回｜《清泉》 新的一天',
                     '热播《清泉》第2集', '新剧《清泉》大结局'):
            with self.subTest(name=name):
                self.assertEqual(self.ks._caption(name), '清泉')
        for name in ('相似清泉 第51回', '《清泉外传》大结局', '《清泉》第二季 第2集', '《清泉》与《山风》第3话',
                     '清泉 第1回合', '清泉 第2话题', '《清泉》剪辑', '清泉（完结版剪辑）', '清泉大结局之谜',
                     '热播《清泉》第二季 第5集', '剪辑《清泉》与《山风》第2集'):
            with self.subTest(name=name):
                self.assertNotEqual(self.ks._caption(name), '清泉')

    def test_ordinary_hashtags_do_not_eat_drama_discovery_budget(self):
        self.web(posts(feed('x', '美食 #记录'), feed('y', '今日分享 #摄影'), feed('z', '植物 #记录'),
                       feed('first', '《同名剧》第1集#短剧'), feed('second', '《同名剧》第2集 他回来了'),
                       feed('third', '第3集｜《同名剧》 新的开始')))
        self.ks._inspect.side_effect = lambda aid, _: None if len(aid) == 1 else dict(
            id='series', uid=UID, title='同名剧', total=3)
        pl = self.extract(HOME + UID)
        self.assertEqual([s['key'] for s in pl['vd_sources']], ['ksseries:series'])
        col = dict(source='ks:' + UID, sources=pl['vd_sources'], entries=pl['entries'], posts=pl['vd_posts'])
        seed = self.ks.switch(col, 'ksseries:series', core_settings())
        rows, _ = self.ks.post_page(col['sources'][0], col['posts'], {seed[0]['url']})
        self.assertEqual([e['id'] for e in seed + rows], ['first', 'second', 'third'])
        self.assertEqual(self.ks._inspect.call_count, 3)

    def test_larger_total_supersedes_stale_single_episode_count(self):
        self.web(posts(feed('d'), feed('e'), more=True), posts(feed('other', '另一部')))
        info = dict(id='series', uid=UID, title='同名剧', total=3, episode=1)
        self.ks._inspect.side_effect = lambda aid, _: dict(info, total=8, episode=4 if aid == 'd' else 5)
        col = self.ks.load_series(info, 'a', core_settings())
        rows, cursor = self.ks.post_page(col['sources'][0], col['posts'], {WORK + 'a'})
        self.assertEqual([e['no'] for e in rows], [4, 5])
        self.assertTrue(cursor['next'])
        self.assertEqual(cursor['total'], 8)
        self.assertIn('还有 5 集未核对', cursor['note'])
        _, last = self.ks.post_page(col['sources'][0], cursor, {WORK + e for e in 'ade'})
        self.assertEqual(last['total'], 8)

    def test_gone_work_is_skipped_but_rate_limit_stops_immediately(self):
        for status in (404, 410, 403, 429):
            with self.subTest(status=status):
                info = dict(uid=UID, id='series', total=2, title='同名剧')
                self.web(posts(feed('gone'), feed('b')))
                exc = RuntimeError('读取失败')
                exc.cause = mock.Mock(status=status)
                self.ks._inspect.side_effect = [exc, info]
                col = self.ks.load_series(info, 'a', core_settings())
                rows, cursor = self.ks.post_page(col['sources'][0], col['posts'], {WORK + 'a'})
                self.assertEqual([e['id'] for e in rows], ['b'] if status in (404, 410) else [])
                self.assertFalse(cursor['next'])
                if status == 429:
                    self.assertIn('频繁', cursor['note'])

    def test_partial_series_shows_shortfall_when_stopped_or_expired(self):
        info = dict(id='series', uid=UID, title='同名剧', total=53)
        self.web(posts(feed('one'), more=True), posts(block='server'))
        col = self.ks.load_series(info, 'one', core_settings())
        source, seen = col['sources'][0], {WORK + 'one'}
        rows, cursor = self.ks.post_page(source, col['posts'], seen)
        self.assertIn('52 集未核对', cursor['note'])
        rows, stop = self.ks.post_page(source, cursor, seen)
        self.assertFalse(stop['next'])
        self.assertIn('服务器异常', stop['note'])
        self.assertIn('52 集未核对', stop['note'])
        self.ks.close_all()
        _, expired = self.ks.post_page(source, cursor, seen)
        self.assertFalse(expired['next'])
        self.assertIn('重新解析', expired['note'])
        self.assertIn('52 集未核对', expired['note'])

    def test_cancelled_discovery_replays_confirmed_groups(self):
        self.web(posts(feed('a', '故事甲 第1集'), feed('b', '故事乙 第1集')))
        session = self.ks._Session(self.ks.profile(UID, {}), [])
        page = session.page(1)
        a = dict(uid=UID, id='storya', title='故事甲', total=12)
        self.ks._inspect.side_effect = [a, fastdl.Cancelled(), dict(a, id='storyb', title='故事乙')]
        with self.assertRaises(fastdl.Cancelled):
            session.discover(page, None)
        self.assertEqual([s['key'] for s in session.discover(page, None)], ['ksseries:storya', 'ksseries:storyb'])
        self.assertEqual(self.ks._inspect.call_count, 3)

    def test_cached_candidates_do_not_use_the_network_batch_limit(self):
        self.web(posts(*(feed('part' + str(i)) for i in range(20))))
        info = dict(id='series', uid=UID, title='同名剧', total=20)
        col = self.ks.load_series(info, 'part0', core_settings())
        source = col['sources'][0]
        session = self.ks._session(UID, col['posts']['session'])
        for i in range(1, 20):
            session.checked['part' + str(i)] = info
        rows, end = self.ks.post_page(source, col['posts'], {WORK + 'part0'})
        self.assertEqual(len(rows), 19)
        self.assertFalse(end['next'])
        self.ks._inspect.assert_not_called()

    def test_profile_can_notice_the_same_caption_across_two_pages(self):
        self.web(posts(feed('x', '茶园'), feed('a'), more=True), posts(feed('b'), feed('y', '普洱')))
        info = dict(id='series', uid=UID, title='同名剧', total=2)
        self.ks._inspect.side_effect = None
        self.ks._inspect.return_value = info
        pl = self.extract(HOME + UID)
        self.assertFalse(pl['vd_sources'])
        _, state = self.ks.post_page({'key': 'ks:' + UID}, pl['vd_posts'], {WORK + 'a', WORK + 'x'})
        self.assertEqual([s['key'] for s in state['sources']], ['ksseries:series'])
        self.assertEqual(self.ks._inspect.call_count, 1)

    def test_cached_series_beats_caption_and_rechecks_after_seed(self):
        self.web(posts(dict(feed('later'), time=1672617600000), dict(feed('changed', '没有剧名的文案'), time=1672617600000),
                       dict(feed('a'), time=1672531200000), more=True), posts(block='server'))
        info = dict(uid=UID, id='story', title='同名剧', total=3, date='2023-01-01')
        self.ks._inspect.side_effect = None
        self.ks._inspect.return_value = info
        col = self.ks.load_series(info, 'a', core_settings())
        session = self.ks._session(UID, col['posts']['session'])
        session.checked['changed'] = info
        source, seen, cursor = col['sources'][0], {WORK + 'a'}, col['posts']
        for _ in range(3):
            if not cursor['next']:
                break
            rows, cursor = self.ks.post_page(source, cursor, seen)
            seen.update(e['url'] for e in rows)
        self.assertEqual(seen, {WORK + a for a in ['a', 'changed', 'later']})
        self.assertEqual(self.ks._inspect.call_count, 1)

    def test_mixed_numbered_and_unnumbered_works_keep_looking_for_confirmed_numbers(self):
        self.web(posts(feed('un1'), feed('un2'), more=True), posts(feed('b'), feed('c')))
        info = dict(uid=UID, id='series', title='同名剧', total=3)
        self.ks._inspect.side_effect = lambda aid, _: dict(info, episode={'b': 2, 'c': 3}.get(aid))
        col = self.ks.load_series(dict(info, episode=1), 'a', core_settings())
        source = col['sources'][0]
        rows, state = self.ks.post_page(source, col['posts'], {WORK + 'a'})
        self.assertTrue(state['next'])
        self.assertIn('未标明集号', state['note'])
        self.assertIn('有集号 1 / 3', state['note'])
        rest, end = self.ks.post_page(source, state, {WORK + 'a', *(e['url'] for e in rows)})
        self.assertEqual([e['no'] for e in rest], [2, 3])
        self.assertFalse(end['next'])
        self.assertIn('有集号 3 / 3', end['note'])
        self.assertEqual(end['numbered'], 3)

    def test_directory_shows_date_for_different_editions_of_same_title(self):
        info = dict(id='s', uid=UID, title='同名剧', total=2, date='2026-11-05')
        source = self.ks._source(info, 'a1', '')
        self.assertIn('2026-11-05', source['label'])
        self.assertEqual(source['title'], '同名剧')

    def test_login_is_host_only_and_path_cannot_inject_attributes(self):
        session = _cookie('kuaishou.server.webday7_st', 'test', '.kuaishou.com')
        visitor = _cookie('did', 'guest', 'www.kuaishou.com')
        others = [_cookie('foreign', 'test', '.example.org'),
                  _cookie('ambiguous', 'test', 'kuaishou.com', subdomains=False),
                  _cookie('expired', 'test', 'www.kuaishou.com'),
                  _cookie('unsafe', 'test', '.kuaishou.com', path='/; Domain=example.org')]
        others[2].expires = 1
        self.assertEqual(self.ks.login_lines([visitor]), '')
        self.assertEqual(self.ks.login_lines([visitor, *others, session]).splitlines(),
                         ['kuaishou.server.webday7_st=test; Path=/; Secure', 'did=guest; Path=/; Secure'])

    @needs_program('node')
    def test_observer_filters_endpoint_target_and_hidden_collection(self):
        script = r"""
          const assert = require('node:assert/strict');
          const window = globalThis, top=window, self=window, location = new URL('https://www.kuaishou.com/profile/target');
          let clicks = 0, follow = false, hidden = false;
          const area = {innerText:''}, collect = {innerText:'收藏', click(){clicks++}, getClientRects(){return hidden? []:[{}]}};
          const main = {querySelectorAll:()=>[collect], querySelector:s=>s==='.wb-content' ? area :
            s.includes('follow-btn') && follow ? {getClientRects:()=>[{}]} : null};
          const document = {body:{}, title:'', querySelector:s=>s==='.profile-view'?main:null};
          const getComputedStyle = () => ({visibility:'visible'}), performance = {now:()=>8000};
          class XMLHttpRequest {
            open(method,url){this.responseURL = new URL(url,location.href).href}
            addEventListener(_, fn){this.fn=fn}
            send(body){this.fn?.()}
          }
          OBSERVE
          function deliver(url, body, author='target', status=200) {
            const r = new XMLHttpRequest();
            r.open('POST', url);
            r.status = status;
            r.responseType='json';
            r.response={result:1,pcursor:'no_more',feeds:[{author:{id:author},photo:{id:'a',caption:'标题',manifest:'omitted'}}]};
            r.send(body);
          }
          const works='/rest/v/profile/feed', fav='/rest/v/collect/list';
          const profile=()=>JSON.parse((PROFILE)||'{}'), choose=()=>JSON.parse((CHOOSE)||'{}');
          deliver('https://example.org'+works, 'user_id=target');
          deliver(works,'user_id=unrelated');
          deliver(fav,'userId=target');
          assert.equal(window.__ldKS.pages.length,0);
          deliver(works,JSON.stringify({user_id:'target'}));
          window.__ldKS.pages[0].time=0;
          assert.equal(profile().items[0].id,'a');
          assert.equal(JSON.stringify(window.__ldKS.pages[0]).includes('omitted'),false);
          area.innerText='《私密账号》第2集';
          assert.equal(profile().items[0].id,'a');
          area.innerText='今天演到这里，没有更多了';
          area.scrollTo=()=>{};
          const second=()=>JSON.parse((MORE)||'{}');
          assert.equal(second().block,undefined);
          area.innerText='';
          assert.equal(choose().block,'hidden');
          follow=true;hidden=true;
          assert.equal(choose().block,'hidden');
          assert.equal(clicks,0);
          hidden=false;
          choose(); choose();
          assert.equal(clicks,1);
          deliver(fav,'userId=other');
          deliver(works,'user_id=target');
          assert.equal(window.__ldKS.pages.length,0);
          deliver(fav,'userId=target','friend');
          deliver(fav,'userId=target','friend');
          assert.equal(window.__ldKS.pages.length,1);
          window.__ldKS.pages[0].time=0;
          assert.equal(choose().items[0].author,'friend');
          deliver(fav,'userId=target','friend',429);
          assert.equal(choose().block,'limit');
          assert.equal(clicks,1);
          const s=window.__ldKS;
          s.block='';
          deliver(fav,'userId=target','friend',403);
          assert.equal(choose().block,'forbidden');
          s.block='';
          area.innerText='服务器异常，稍后重试';
          assert.equal(choose().block,'server');
          document.title='安全验证';
          assert.equal(choose().block,'verify');
        """
        poll = self.ks.ks_web.POLL.replace('__UID__', '"target"').replace('__PAGE__', '1')
        script = script.replace('OBSERVE', self.ks.ks_web.OBSERVE).replace('PROFILE', poll.replace('__FAV__', 'false'))
        script = script.replace('CHOOSE', poll.replace('__FAV__', 'true'))
        script = script.replace('MORE', poll.replace('const n = 1,', 'const n = 2,').replace('__FAV__', 'false'))
        test = subprocess.run([PROGRAMS['node'], '-'], input=script, capture_output=True, encoding='utf8', timeout=15)
        self.assertEqual(test.returncode, 0, test.stderr)

    def test_profile_paging_and_public_collect(self):
        web = self.web(posts(feed('a1', '相册'), feed('a2', '文本'), feed('b1', '其他作者', 'different'),
                             public=True, more=True),
                       posts(feed('a2', '重复'), feed('a3', '新作品', paid=True)),
                       posts(feed('f1', '收藏', 'another'), feed('f1', '重复', 'another'), public=True))
        pl = self.extract(SHORT, to='https://live.kuaishou.com/profile/alias?shareToken=discard',
                          page=lambda _: share())
        self.assertEqual(web.urls, [HOME + UID])
        self.assertEqual((pl['vd_kind'], pl['id'], pl['uploader']), ('快手主页', UID, '目标作者'))
        self.assertEqual(pl['vd_avatar'], 'https://static.yximgs.com/a.jpg')
        self.assertEqual([i['url'] for i in pl['entries']], [WORK + 'a1', WORK + 'a2'])
        self.assertTrue(pl['entries'][0]['image'])
        self.assertEqual(pl['entries'][1]['duration'], 63.9)
        self.assertNotIn('discard', json.dumps(pl))
        original = {'key': 'ks:' + UID, 'uid': UID}
        cursor = pl['vd_posts']
        self.assertEqual((cursor['total'], cursor['next']), (6, 2))
        seen = {i['url'] for i in pl['entries']}
        rows, state = self.ks.post_page(original, cursor, seen)
        self.assertEqual([i['id'] for i in rows], ['a3'])
        self.assertTrue(rows[0]['paid'])
        self.assertFalse(state['next'])
        self.assertTrue(state['note'])
        self.assertEqual(self.ks.post_page(original, cursor, seen), (rows, state))
        self.assertEqual([i['key'] for i in pl['vd_sources']], ['ksfav:' + UID])
        col = dict(source=original['key'], sources=pl['vd_sources'], entries=[], posts=cursor)
        result = self.ks.switch(col, 'ksfav:' + UID, core_settings())
        self.assertEqual([i['url'] for i in result], [WORK + 'f1'])
        self.assertEqual(col['source'], 'ksfav:' + UID)
        self.assertFalse(col.get('posts'))

    def test_mobile_profile_only_own_rows_fallback(self):
        self.web({'block': 'login'})
        pl = self.extract(MOBILE + 'alias?shareToken=discard', page=lambda _: share(profile(public='1')))
        self.assertEqual([i['id'] for i in pl['entries']], ['a1'])
        self.assertFalse(pl['vd_sources'])
        self.assertIn('登录', pl['vd_posts']['note'])
        self.assertFalse(pl['vd_posts']['next'])

    def test_empty_profile_keeps_public_collection_for_manual_selection(self):
        web = self.web(posts(public=True, block='empty'),
                       posts(feed('f1', '公开条目', 'other'), public=True, more=True),
                       posts(feed('f2', '公开条目', 'different'), public=True))
        pl = self.extract(HOME + UID)
        self.assertEqual(web.urls, [HOME + UID])
        self.assertEqual([src['key'] for src in pl['vd_sources']], ['ksfav:' + UID])
        self.assertEqual(pl['entries'], [])
        self.assertEqual((pl['vd_posts']['total'], pl['vd_posts']['next']), (0, 0))
        self.assertIn('公开收藏', pl['vd_posts']['note'])
        col = dict(source='ks:' + UID, sources=pl['vd_sources'], entries=[], posts=pl['vd_posts'])
        result = self.ks.switch(col, 'ksfav:' + UID, core_settings())
        self.assertEqual([item['url'] for item in result], [WORK + 'f1'])
        rows, cursor = self.ks.post_page(pl['vd_sources'][0], col['posts'], {WORK + 'f1'})
        self.assertEqual([item['url'] for item in rows], [WORK + 'f2'])
        self.assertFalse(cursor['next'])

    def test_empty_visible_profile_cannot_open_a_hidden_or_blocked_collection(self):
        web = self.web(posts(public=True, block='empty'), posts(feed('f1', '本人收藏', 'other'), public=False))
        pl = self.extract(HOME + UID)
        col = dict(source='ks:' + UID, sources=pl['vd_sources'], entries=[], posts=pl['vd_posts'])
        with self.assertRaisesRegex(Exception, '未公开收藏'):
            self.ks.switch(col, 'ksfav:' + UID, core_settings())
        self.assertEqual(web.urls, [HOME + UID, HOME + UID])
        for block in ('private', 'limit', 'verify'):
            web = self.web(posts(public=True, block=block))
            with mock.patch.object(self.ks.human_check, 'refused', return_value=False), self.assertRaisesRegex(Exception, '快手主页'):
                self.extract(HOME + UID)
            self.assertEqual(web.urls, [HOME + UID])

    def test_mobile_public_summary_survives_unavailable_web_profile(self):
        self.web({'block': 'failed'})
        pl = self.extract(MOBILE + 'alias', page=lambda _: share())
        self.assertEqual([src['key'] for src in pl['vd_sources']], ['ksfav:' + UID])
        self.assertIn('登录快手', pl['vd_posts']['note'])
        self.assertIn('1', pl['vd_posts']['note'])

    def test_mobile_drama_available_when_only_share_preview_is_public(self):
        self.web({'block': 'failed'})
        self.ks._inspect.side_effect = lambda *_args: {'id': 's', 'uid': UID, 'title': '同名剧', 'total': 5}
        data = json.loads(share(profile('1')).partition('=')[2])
        data['list']['feeds'] = [{'userEid': UID, 'caption': '同名剧', 'share_info': '?photoId=' + i} for i in ('a1', 'a2')]
        pl = self.extract(MOBILE + 'alias', page=lambda _: 'window.INIT_STATE=' + json.dumps(data))
        self.assertEqual([src['key'] for src in pl['vd_sources']], ['ksseries:s'])
        col = dict(source='ks:' + UID, sources=pl['vd_sources'], entries=[], posts=pl['vd_posts'])
        self.ks.switch(col, 'ksseries:s', core_settings())
        rows, cursor = self.ks.post_page(col['sources'][0], col['posts'], {WORK + 'a1'})
        self.assertEqual([r['url'] for r in rows], [WORK + 'a2'])
        self.assertFalse(cursor['next'])
        self.assertIn('登录快手', cursor['note'])

    def test_public_collection_must_recheck_visibility_for_each_page(self):
        self.web(posts(feed('a1', '普通'), public=True),
                 posts(feed('f1', '公开条目', 'other'), public=True, more=True),
                 posts(feed('f2', '无效', 'different'), public=False))
        pl = self.extract(HOME + UID)
        col = dict(source='ks:' + UID, sources=pl['vd_sources'], entries=[], posts=pl['vd_posts'])
        self.ks.switch(col, 'ksfav:' + UID, core_settings())
        rows, cursor = self.ks.post_page(col['sources'][0], col['posts'], {WORK + 'f1'})
        self.assertEqual(rows, [])
        self.assertFalse(cursor['next'])
        self.assertIn('未公开收藏', cursor['note'])

    def test_collection_end_does_not_refer_to_the_author_works(self):
        self.web(posts(feed('f1', '公开条目', 'other'), public=True, more=True), posts(public=True))
        key = 'ksfav:' + UID
        col = dict(source='ks:' + UID, sources=[dict(key=key, uid=UID)], entries=[])
        self.ks.switch(col, key, core_settings())
        rows, state = self.ks.post_page({'key': key}, col['posts'], {WORK + 'f1'})
        self.assertEqual(rows, [])
        self.assertFalse(state['next'])
        self.assertIn('公开收藏', state['note'])
        self.assertNotIn('作品', state['note'])

    def test_profile_can_cross_filtered_pages_without_crossing_privacy_or_retrying_forever(self):
        self.web(posts(more=True), posts(feed('first', '第一条'), more=True), posts(more=True),
                 posts(feed('last', '最后一条')))
        pl = self.extract(HOME + UID)
        self.assertEqual([e['id'] for e in pl['entries']], ['first'])
        rows, state = self.ks.post_page({'key': 'ks:' + UID}, pl['vd_posts'], {WORK + 'first'})
        self.assertEqual([x['id'] for x in rows], ['last'])
        self.assertFalse(state['next'])
        self.web(posts(feed('first', '入口'), public=True), posts(public=False, more=True),
                 posts(feed('forbidden', '隐藏作品'), public=True))
        pl = self.extract(HOME + UID)
        col = dict(source='ks:' + UID, sources=pl['vd_sources'], entries=pl['entries'], posts=pl['vd_posts'])
        with self.assertRaisesRegex(RuntimeError, '未公开收藏'):
            self.ks.switch(col, 'ksfav:' + UID, core_settings())
        self.web(*(posts(more=True) for _ in range(8)), posts(feed('too_late', '不应读取')))
        with self.assertRaisesRegex(Exception, '没有更多|连续|重复'):
            self.extract(HOME + UID)

    def test_never_offer_hidden_folders_or_open_private_profile(self):
        for value in ('1', None):
            self.web(posts(feed('a', '普通'), public=True))
            pl = self.extract(MOBILE + 'alias', page=lambda _: share(profile(public=value)))
            self.assertFalse(pl['vd_sources'])
        web = self.web()
        with self.assertRaisesRegex(Exception, '私密|不可见'):
            self.extract(MOBILE + 'alias', page=lambda _: share(profile(private='1')))
        self.assertFalse(web.urls)

    def test_series_metadata_requires_matched_id(self):
        ydl = self.enterContext(core.new_ydl({'quiet': True, 'no_warnings': True}))
        ie = ydl.get_info_extractor('KuaishouShare')
        def read(entry):
            state = {'other': single('other', series('wrong')), 'current': entry}
            return ie._mobile_data('main', 'window.INIT_STATE=' + json.dumps(state)) or {}
        item = read(single('main', series()))
        self.assertEqual(item['ks_series'], {'id': 'drama1', 'uid': UID, 'title': '同名剧', 'total': 3})
        for unsupported in (series(show=False), series(valid=False), series('../bad'), {}, None):
            self.assertFalse(read(single('main', unsupported)).get('ks_series'))
        self.assertFalse(read(single('other', series())).get('ks_series'))
        bad = single('main', series())
        bad['photo']['share_info'] = '?photoId=main&photoId='
        self.assertFalse(read(bad).get('ks_series'))

    def test_episode_numbers_and_limits_are_official_not_assumed(self):
        row = single('main', series(msg='第2集 · 共8集'))
        row['photo'].update(needPay=1, caption='第4集')
        info = self.ks.series_info(row['photo'], row['serialInfo'])
        self.assertEqual((info['episode'], info['total'], info['paid']), (2, 8, True))
        self.assertNotIn('episode', self.ks.series_info(row['photo'], series(episodeNumber=27)))
        row['photo']['isPrivate'] = True
        self.assertFalse(self.ks.series_info(row['photo'], row['serialInfo']))
        self.assertFalse(self.ks._mobile_item(dict(row['photo'], isPrivate=False, disableSensitivePhoto=True)))

    def test_captcha_on_profile_landing_stops_before_second_read(self):
        from app import extractors, human_check
        self.web()
        with mock.patch.object(extractors, '_kuaishou_pace', extractors._Pace(1, 0, '快手')), \
                mock.patch.object(human_check, 'met'), self.assertRaisesRegex(Exception, '要求人机验证'):
            self.extract(SHORT, to=HOME + UID, body=b'<html>captcha</html>', page=self.fail)

    def test_profile_script_does_not_mean_there_is_a_challenge(self):
        from app import extractors, human_check
        self.web(posts(feed('a1', '作品'), public=True))
        body = b'<html><title>Live</title><script>window.modules=["captcha","profile"]</script></html>'
        with mock.patch.object(extractors, '_kuaishou_pace', extractors._Pace(1, 0, '快手')), \
                mock.patch.object(human_check, 'met') as met:
            result = self.extract(SHORT, to='https://live.kuaishou.com/profile/alias', body=body, page=lambda _: share())
        self.assertEqual(result['id'], UID)
        self.assertEqual(result['entries'][0]['id'], 'a1')
        met.assert_not_called()

    def test_challenge_must_point_at_the_actual_blocked_page(self):
        from app import extractors, human_check
        self.web()
        with mock.patch.object(extractors, '_kuaishou_pace', extractors._Pace(1, 0, '快手')), \
                mock.patch.object(human_check, 'met') as met, self.assertRaisesRegex(Exception, '要求人机验证'):
            self.extract(SHORT, to='https://live.kuaishou.com/profile/alias', body=b'<html></html>',
                         page=lambda _: '<title>安全验证</title><iframe src="/captcha/start"></iframe>')
        met.assert_called_once_with(SHORT)

    def test_unavailable_site_preserves_public_preview_without_false_verification(self):
        self.web({'block': 'server'})
        user = self.ks.profile(UID, json.loads(share().partition('=')[2]))
        rows, cursor, _ = self.ks.first(user, [])
        self.assertEqual([e['id'] for e in rows], ['a1'])
        self.assertIn('服务器异常', cursor['note'])
        self.assertEqual((cursor['next'], cursor['verify']), (0, ''))
        self.web({'block': 'forbidden'})
        with self.assertRaisesRegex(RuntimeError, '拒绝'):
            self.ks.first(self.ks.profile(UID, {}), [])

    def test_desktop_video_can_open_mobile_series(self):
        desktop = 'window.__APOLLO_STATE__=' + json.dumps({'defaultClient': {
            'VisionVideoDetailPhoto:main': {'caption': '标题', 'photoUrl': 'https://v.yximgs.com/v.mp4'}}})
        mobile = 'window.INIT_STATE=' + json.dumps({'current': single('main', series())})
        for pc in (desktop, ''):
            result = self.extract(WORK + 'main', page=lambda url: pc if url.startswith(WORK) else mobile)
            self.assertEqual(result['ks_series']['id'], 'drama1')
            self.assertTrue(result['formats'])
            self.assertNotIn('discard', json.dumps(result))

    def test_short_link_retains_verified_series_while_seeking_media(self):
        def state(item):
            return 'window.INIT_STATE=' + json.dumps({'item': item})
        title = single('main', series())
        title['photo'].pop('mainMvUrls')
        media = single('main', None)
        for a, b in [(title, media), (media, title)]:
            calls = []
            def fetch(url):
                calls.append(url)
                return '' if url.startswith(WORK) else state(b)
            row = self.extract(SHORT, to='https://c.kuaishou.com/fw/photo/main?shareToken=demo',
                               body=state(a).encode(), page=fetch)
            self.assertEqual(row['ks_series']['id'], 'drama1')
            self.assertTrue(row['formats'])
            self.assertEqual(calls.count('https://m.gifshow.com/fw/photo/main'), 1)
        media['photo']['userEid'] = 'somebodyElse'
        row = self.extract(SHORT, to='https://c.kuaishou.com/fw/photo/main?shareToken=demo',
                           body=state(title).encode(), page=lambda url: '' if url.startswith(WORK) else state(media))
        self.assertNotIn('ks_series', row)

    def test_confirmed_episode_outside_previous_total_invalidates_the_old_total(self):
        self.web(posts(feed('third'), more=True), posts(feed('second')))
        info = dict(uid=UID, id='series', title='同名剧', total=2, episode=1)
        self.ks._inspect.side_effect = [dict(info, episode=3, total=0), dict(info, episode=2, total=3)]
        col = self.ks.load_series(info, 'a', core_settings())
        source = col['sources'][0]
        rows, cursor = self.ks.post_page(source, col['posts'], {WORK + 'a'})
        self.assertTrue(cursor['next'])
        self.assertEqual(cursor['total'], 0)
        self.assertEqual([e['no'] for e in rows], [3])
        rest, last = self.ks.post_page(source, cursor, {WORK + 'a', WORK + 'third'})
        self.assertEqual(last['total'], 3)
        self.assertEqual([e['no'] for e in rest], [2])
        self.assertFalse(last['next'])

    def test_pinned_nonseries_item_does_not_start_rechecking_reruns(self):
        info = dict(uid=UID, id='series', title='同名剧', total=2, date='2023-01-10')
        self.web(posts(dict(feed('pin', '公告'), time=1672531200000), feed('rerun'), more=True),
                 posts(dict(feed('a'), time=1673308800000), dict(feed('b'), time=1673308800000)))
        self.ks._inspect.side_effect = lambda aid, _: info if aid in ('a', 'b') else dict(info, id='no')
        col = self.ks.load_series(info, 'a', core_settings())
        source, seen = col['sources'][0], {WORK + 'a'}
        _, state = self.ks.post_page(source, col['posts'], seen)
        rows, last = self.ks.post_page(source, state, seen)
        self.assertEqual([e['id'] for e in rows], ['b'])
        self.assertFalse(last['next'])
        self.assertEqual(self.ks._inspect.call_count, 1)

    def test_profile_returns_flat_playlist_through_core(self):
        from app import config
        self.web(posts(feed('a1', '单一作品'), public=True))
        opts = dict(core.base_options(config.Settings(), core._Logger()), extract_flat='in_playlist')
        pl = core.extract(opts, HOME + UID)
        self.assertEqual(pl['extractor_key'], 'KuaishouShare')
        self.assertEqual(pl['_type'], 'playlist')
        self.assertEqual(pl['entries'][0]['url'], WORK + 'a1')
        self.assertEqual(pl['entries'][0]['ie_key'], 'KuaishouShare')
        self.assertEqual(pl['vd_sources'][0]['key'], 'ksfav:' + UID)
        self.web(posts(block='empty', public=True))
        empty = core.extract(opts, HOME + UID)
        self.assertEqual(empty['entries'], [])
        self.assertEqual(empty['vd_sources'][0]['key'], 'ksfav:' + UID)

    def test_playlet_metadata_and_page_are_not_inferred_from_caption(self):
        self.web(posts(feed('a1'), feed('a2'), feed('a3'), more=True),
                 posts(feed('a4'), feed('a5', '其他')))
        def inspect(aid, proxy=None):
            return {'id': 'wrong' if aid == 'a2' else 'drama1', 'uid': UID, 'title': '同名剧', 'total': 3}
        self.ks._inspect.side_effect = inspect
        pl = self.extract(HOME + UID)
        key = 'ksseries:drama1'
        self.assertIn(key, [s['key'] for s in pl['vd_sources']])
        col = dict(source='ks:' + UID, sources=pl['vd_sources'], entries=pl['entries'], posts=pl['vd_posts'])
        entries = self.ks.switch(col, key, core_settings())
        self.assertEqual([row['id'] for row in entries], ['a1'])
        self.assertFalse(any(r.get('episode') or r.get('no') for r in entries))
        self.assertIn('3', col['posts']['note'])
        source = next(s for s in col['sources'] if s['key'] == key)
        rows, state = self.ks.post_page(source, col['posts'], {r['url'] for r in entries})
        self.assertEqual([r['id'] for r in rows], ['a3'])
        rows, state = self.ks.post_page(source, state, {r['url'] for r in entries + rows})
        self.assertEqual([r['id'] for r in rows], ['a4'])
        self.assertFalse(state['next'])

    def test_single_preserved_when_list_is_partial(self):
        self.web(posts(feed('a1', '新剧'), feed('a2', '旧作')))
        col = self.ks.load_series({'id': 'drama1', 'uid': UID, 'title': '同名剧', 'total': 3}, 'one', core_settings())
        self.assertEqual(col['kind'], '短剧')
        self.assertEqual(col['entries'][col['current']]['url'], WORK + 'one')
        self.assertIn('3', col['note'])
        self.assertIn('1', col['note'])
        self.assertFalse(col['entries'][col['current']].get('episode'))
        self.assertEqual([col['posts'][k] for k in ('next', 'page', 'offset')], [2, 1, 0])
        rows, state = self.ks.post_page(col['sources'][0], col['posts'], {WORK + 'one'})
        self.assertEqual(rows, [])
        self.assertEqual(state['next'], 0)
        self.assertIn('未核对', state['note'])

    def test_series_switch_opens_the_confirmed_work_first(self):
        self.web(posts(feed('n1', '其他'), more=True), posts(feed('b1'), feed('b2')))
        self.ks._inspect.return_value = {'id': 'drama1', 'uid': UID, 'title': '同名剧', 'total': 2, 'episode': 2}
        self.ks._inspect.side_effect = None
        pl = self.extract(HOME + UID)
        source = dict(key='ks:' + UID, uid=UID)
        _, cursor = self.ks.post_page(source, pl['vd_posts'], {WORK + 'n1'})
        col = dict(source=source['key'], sources=cursor['sources'], entries=[], posts=cursor)
        entries = self.ks.switch(col, cursor['sources'][0]['key'], core_settings())
        self.assertEqual([(row['id'], row['no']) for row in entries], [('b1', 2)])
        self.assertNotIn('episode', entries[0])
        self.assertTrue(col['posts']['next'])
        self.assertEqual(self.ks._inspect.call_count, 1)

    def test_republished_drama_is_a_different_series_even_when_captions_match(self):
        first = [dict(feed(i), time=1672617600000) for i in ('b1', 'b2')]
        second = [dict(feed(i), time=1672531200000) for i in ('a1', 'a2')]
        self.web(posts(*first, more=True), posts(*second))
        def inspect(aid, _proxy):
            return dict(id=aid[0], uid=UID, title='同名剧2' if aid.startswith('b') else '同名剧', total=2)
        self.ks._inspect.side_effect = inspect
        pl = self.extract(HOME + UID)
        self.assertEqual([s['title'] for s in pl['vd_sources']], ['同名剧2'])
        rejected, end = self.ks.post_page(pl['vd_sources'][0], pl['vd_posts'], set())
        self.assertFalse(rejected)
        self.assertFalse(end['next'])
        _, state = self.ks.post_page({'key': 'ks:' + UID}, pl['vd_posts'], {e['url'] for e in pl['entries']})
        self.assertEqual([s['key'] for s in state['sources']], ['ksseries:a'])
        col = dict(sources=pl['vd_sources'] + state['sources'], source='ks:' + UID, entries=[], posts=state)
        self.ks.switch(col, 'ksseries:b', core_settings())
        rows, end = self.ks.post_page({'key': 'ksseries:b'}, col['posts'], {WORK + 'b1'})
        self.assertEqual([e['id'] for e in rows], ['b2'])
        self.assertFalse(end['next'])

    def test_only_identifies_missing_numbers_when_known_and_stops_at_an_error(self):
        for numbered in (False, True):
            self.web(posts(feed('second'), more=True), posts(block='server'))
            info = dict(uid=UID, id='s', title='同名剧', total=5, episode=1 if numbered else 0)
            self.ks._inspect.side_effect = lambda aid, _: dict(info, episode=4 if numbered else 0)
            col = self.ks.load_series(info, 'first', core_settings())
            source = col['sources'][0]
            _, cursor = self.ks.post_page(source, col['posts'], {WORK + 'first'})
            _, end = self.ks.post_page(source, cursor, {WORK + 'first', WORK + 'second'})
            self.assertFalse(end['next'])
            self.assertIn('服务器异常', end['note'])
            self.assertIn('已查看作者的 1 个作品', end['note'])
            self.assertIn('3 集未核对', end['note'])
            self.assertEqual('第 2、3、5 集' in end['note'], numbered)
            self.assertNotIn('继续读取', end['note'])

    def test_quick_mode_can_resume_after_a_long_gap_without_restarting(self):
        info = dict(uid=UID, id='s', title='同名剧', total=3)
        self.web(posts(feed('second'), more=True),
                 *(posts(feed('gap' + str(i), '其他'), more=True) for i in range(35)), posts(feed('last')))
        self.ks._inspect.side_effect = lambda *_: info
        col = self.ks.load_series(info, 'first', core_settings())
        state, seen, pauses = col['posts'], {WORK + 'first'}, []
        for i in range(37):
            rows, state = self.ks.post_page(col['sources'][0], state, seen)
            seen.update(r['url'] for r in rows)
            if state.get('quick_pause'):
                pauses.append(i)
                self.assertTrue(state['next'])
        self.assertEqual(len(pauses), 1)
        self.assertFalse(state['next'])
        self.assertEqual(seen, {WORK + x for x in ('first', 'second', 'last')})
        self.assertEqual(self.ks._inspect.call_count, 2)

    def test_stopped_review_survives_reading_another_series_by_same_author(self):
        self.web(posts(*(feed('copy' + str(i)) for i in range(9)), feed('other', '另一个剧')))
        info = dict(uid=UID, id='real', title='同名剧', total=4, date='2023-01-01')
        self.ks._inspect.side_effect = lambda aid, _: info if aid == 'copy0' else None
        col = self.ks.load_series(info, 'seed', core_settings())
        session = self.ks._session(UID, col['posts']['session'])
        seen, source = {WORK + 'seed'}, col['sources'][0]
        _, first = self.ks.post_page(source, col['posts'], seen)
        rows, cursor = self.ks.post_page(source, first, seen)
        self.assertEqual([e['id'] for e in rows], ['copy0'])
        other = dict(info, id='other', title='另一个剧')
        src = self.ks._source(other, 'other', session.key)
        session.checked['other'] = other
        _, second = self.ks._seed(session, src, 'other', other)
        self.ks.post_page(src, second, {WORK + 'other'})
        self.assertEqual(self.ks.post_page(source, first, seen), (rows, cursor))

    def test_many_repost_days_do_not_starve_older_pages(self):
        recent = [dict(feed(f'copy{d}'), time=1672531200000 + d * 86400000) for d in range(121, 1, -1)]
        self.web(*(posts(*recent[i:i + 20], more=True) for i in range(0, len(recent), 20)),
                 posts(dict(feed('seed'), time=1672617600000), more=True),
                 posts(dict(feed('tail'), time=1672531200000)))
        info = dict(uid=UID, id='real', title='同名剧', total=2, date='2023-01-02')
        self.ks._inspect.side_effect = lambda aid, _: info if aid == 'tail' else None
        col = self.ks.load_series(info, 'seed', core_settings())
        seen, state = {WORK + 'seed'}, col['posts']
        while state['next']:
            rows, state = self.ks.post_page(col['sources'][0], state, seen)
            seen.update(r['url'] for r in rows)
        self.assertEqual(seen, {WORK + 'seed', WORK + 'tail'})
        self.assertLessEqual(self.ks._inspect.call_count, 6)

    def test_cached_other_drama_does_not_lower_the_priority_of_an_unrelated_day(self):
        info = dict(uid=UID, id='real', title='同名剧', total=2, date='2023-01-12')
        self.web(posts(dict(feed('other', '其他剧'), time=1672531200000),
                       dict(feed('tail'), time=1672531200000), more=True), posts(block='server'))
        self.ks._inspect.side_effect = lambda *_: info
        col = self.ks.load_series(info, 'seed', core_settings())
        session = self.ks._session(UID, col['posts']['session'])
        session.checked['other'] = dict(info, id='other', title='其他剧')
        rows, state = self.ks.post_page(col['sources'][0], col['posts'], {WORK + 'seed'})
        self.assertEqual([e['id'] for e in rows], ['tail'])
        self.assertFalse(state['next'])

    def test_last_page_newer_than_seed_does_not_pause_before_sampling(self):
        self.web(posts(*(feed('clip' + str(i)) for i in range(12))))
        info = dict(uid=UID, id='real', title='同名剧', total=2, date='2023-01-12')
        self.ks._inspect.side_effect = lambda *_: info
        col = self.ks.load_series(info, 'seed', core_settings())
        source, seen = col['sources'][0], {WORK + 'seed'}
        _, state = self.ks.post_page(source, col['posts'], seen)
        self.assertFalse(state.get('quick_pause'))
        rows, state = self.ks.post_page(source, state, seen)
        self.assertEqual([e['id'] for e in rows], ['clip0'])
        self.assertFalse(state['next'])

    def test_many_reposts_do_not_delay_a_different_day(self):
        def at(aid, day):
            return dict(feed(aid), time=1672531200000 + day * 86400000)
        info = dict(uid=UID, id='real', total=4, title='同名剧', date='2023-01-12')
        pages = [posts(*(at(f'copy{d}x{i}', d) for i in range(15)), more=True)
                 for d in range(21, 1, -1)]
        pages[10] = posts(at('one', 11), at('two', 11), more=True)
        self.web(*pages, posts(at('three', 1), at('four', 1)))
        self.ks._inspect.side_effect = lambda aid, _: dict(info, id='other') if aid.startswith('copy') else info
        col = self.ks.load_series(info, 'one', core_settings())
        seen, state = {WORK + 'one'}, col['posts']
        for _ in range(100):
            if not state['next']:
                break
            rows, state = self.ks.post_page(col['sources'][0], state, seen)
            seen.update(e['url'] for e in rows)
        self.assertEqual(seen, {WORK + x for x in ('one', 'two', 'three', 'four')})
        self.assertFalse(state['next'])
        self.assertLessEqual(self.ks._inspect.call_count, 26)

    def test_quick_pause_keeps_midday_matches_and_correctly_replays(self):
        info = dict(uid=UID, id='real', total=3, title='同名剧', date='2023-01-12')
        def copies(day):
            return posts(*(dict(feed(f'd{day}x{i}'), time=1672531200000 + day * 86400000)
                           for i in range(20)), more=True)
        self.web(copies(14), posts(dict(feed('seed'), time=1673481600000), more=True),
                 copies(1), posts(feed('end', '别的剧')))
        good = ['d14x12', 'd1x9']
        self.ks._inspect.side_effect = lambda aid, _: info if aid in good else dict(info, id='other')
        col = self.ks.load_series(info, 'seed', core_settings())
        seen, state, pause = {WORK + 'seed'}, col['posts'], False
        for _ in range(30):
            if not state['next']:
                break
            old = state
            rows, state = self.ks.post_page(col['sources'][0], old, seen)
            self.assertEqual(self.ks.post_page(col['sources'][0], old, seen), (rows, state))
            if state.get('quick_pause'):
                self.assertTrue(state['next'])
                pause = True
            seen.update(e['url'] for e in rows)
        self.assertTrue(pause)
        self.assertEqual(seen, {WORK + x for x in ['seed', *good]})
        self.assertFalse(state['next'])
        self.assertEqual(len({c.args[0] for c in self.ks._inspect.call_args_list}), self.ks._inspect.call_count)

    def test_expired_single_series_can_resume_after_receiving_the_expired_cursor(self):
        info = dict(uid=UID, id='story', title='同名剧', total=3, episode=1)
        self.web(posts(feed('b'), more=True))
        self.ks._inspect.side_effect = lambda aid, _: dict(info, episode=2 if aid == 'b' else 3)
        col = self.ks.load_series(info, 'a', core_settings())
        col.update(video_id='a', ks_series=info)
        rows, col['posts'] = self.ks.post_page(col['sources'][0], col['posts'], {WORK + 'a'})
        col['entries'].extend(rows)
        self.ks.close_all()
        seen = {e['url'] for e in col['entries']}
        _, col['posts'] = self.ks.post_page(col['sources'][0], col['posts'], seen)
        self.assertFalse(col['posts']['next'])
        self.web(posts(feed('b'), feed('c')))
        self.ks.reopen(col, core_settings())
        self.assertTrue(col['posts']['next'])
        rows, last = self.ks.post_page(col['sources'][0], col['posts'], seen)
        self.assertEqual([e['id'] for e in rows], ['c'])
        self.assertFalse(last['next'])

    def test_older_episode_prioritizes_its_day_and_rechecks_later_candidates(self):
        self.web(posts(dict(feed('dup'), time=1672617600000), dict(feed('later'), time=1672617600000), more=True),
                 posts(dict(feed('same'), time=1672531200000)))
        info = self.ks.series_info(dict(userEid=UID, timestamp=1672531200000, caption='同名剧'), series())
        self.assertEqual(info['date'], '2023-01-01')
        self.ks._inspect.side_effect = lambda aid, _: dict(info, id='other' if aid == 'dup' else info['id'])
        col = self.ks.load_series(info, 'seed', core_settings())
        source, seen = col['sources'][0], {WORK + 'seed'}
        rows, cursor = self.ks.post_page(source, col['posts'], seen)
        self.assertEqual(rows, [])
        self.assertFalse(self.ks._inspect.called)
        rows, cursor = self.ks.post_page(source, cursor, seen)
        self.assertEqual([e['id'] for e in rows], ['same'])
        self.assertTrue(cursor['next'])
        rows, cursor = self.ks.post_page(source, cursor, seen | {WORK + 'same'})
        self.assertEqual([e['id'] for e in rows], ['later'])
        self.assertFalse(cursor['next'])
        self.assertEqual(self.ks._inspect.call_count, 3)

    def test_review_newer_candidates_on_an_empty_last_page_but_never_after_a_block(self):
        info = dict(id='s', uid=UID, title='同名剧', total=2, date='2023-01-01')
        self.ks._inspect.side_effect = None
        self.ks._inspect.return_value = info
        for block in ('empty', 'limit'):
            self.web(posts(dict(feed('recent'), time=1672617600000), more=True), posts(block=block))
            col = self.ks.load_series(info, 'seed', core_settings())
            source = col['sources'][0]
            rows, state = self.ks.post_page(source, col['posts'], {WORK + 'seed'})
            self.assertFalse(rows)
            rows, state = self.ks.post_page(source, state, {WORK + 'seed'})
            if block == 'empty':
                self.assertTrue(state['next'])
                rows, state = self.ks.post_page(source, state, {WORK + 'seed'})
                self.assertEqual([e['id'] for e in rows], ['recent'])
            self.assertFalse(state['next'])
            self.assertEqual(self.ks._inspect.call_count, 1)

    def test_series_throttles_candidate_checks_and_can_replay_last_batch(self):
        self.web(posts(*(feed('a' + str(i)) for i in range(14))))
        self.ks._inspect.return_value = meta = {'id': 'drama1', 'uid': UID, 'title': '同名剧', 'total': 14}
        self.ks._inspect.side_effect = None
        col = self.ks.load_series(meta, 'a0', core_settings())
        source, seen = col['sources'][0], {WORK + 'a0'}
        self.assertEqual(self.ks._inspect.call_count, 0)
        data = self.ks.post_page(source, col['posts'], seen)
        self.assertIn(len(data[0]), range(1, 7))
        self.assertEqual(self.ks.post_page(source, col['posts'], seen), data)
        self.assertEqual(self.ks._inspect.call_count, len(data[0]))
        rows, state = data
        while state['next']:
            seen.update(r['url'] for r in rows)
            rows, state = self.ks.post_page(source, state, seen)
        self.assertEqual(len(seen) + len(rows), 14)

    def test_old_tail_is_not_starved_by_newer_reruns(self):
        # 选集的末几集可能比开头早发数天，不能等数百条较新的同名重发全查完才翻下一页。
        info = dict(uid=UID, id='real', total=3, title='同名剧', date='2023-01-10')
        def at(aid, day):
            return dict(feed(aid), time=1672531200000 + (day - 1) * 86400000)
        self.web(posts(*(at('copy' + str(i), 15) for i in range(20)), more=True),
                 posts(at('b', 10), at('filler', 9) | {'title': '其他'}, more=True),
                 posts(at('c', 2)))
        self.ks._inspect.side_effect = lambda aid, _: dict(info, id='other') if aid.startswith('copy') else info
        col = self.ks.load_series(info, 'a', core_settings())
        source, seen, state = col['sources'][0], {WORK + 'a'}, col['posts']
        for _ in range(5):
            if not state['next']:
                break
            rows, state = self.ks.post_page(source, state, seen)
            seen.update(e['url'] for e in rows)
        self.assertEqual(seen, {WORK + x for x in 'abc'})
        self.assertFalse(state['next'])
        self.assertLessEqual(self.ks._inspect.call_count, 7)

    def test_official_duplicate_numbers_do_not_hide_a_missing_episode(self):
        info = dict(uid=UID, id='series', total=3, title='同名剧', episode=1)
        self.web(posts(feed('a'), feed('aold'), feed('b'), more=True), posts(feed('bx'), feed('c')))
        self.ks._inspect.side_effect = lambda aid, _: dict(info, episode={'a': 1, 'b': 2, 'c': 3}[aid[0]])
        col = self.ks.load_series(info, 'a', core_settings())
        source, seen = col['sources'][0], {WORK + 'a'}
        rows, next_ = self.ks.post_page(source, col['posts'], seen)
        self.assertEqual([e['no'] for e in rows], [2])
        self.assertTrue(next_['next'])
        self.assertEqual(self.ks.post_page(source, col['posts'], seen), (rows, next_))
        rest, end = self.ks.post_page(source, next_, seen | {WORK + 'b'})
        self.assertEqual([e['no'] for e in rest], [3])
        self.assertFalse(end['next'])

    def test_single_missing_work_does_not_stop_siblings(self):
        info = dict(uid=UID, id='series', total=2, title='同名剧')
        self.web(posts(feed('gone'), feed('b')))
        self.ks._inspect.side_effect = [None, info]
        col = self.ks.load_series(info, 'a', core_settings())
        rows, cursor = self.ks.post_page(col['sources'][0], col['posts'], {WORK + 'a'})
        self.assertEqual([e['id'] for e in rows], ['b'])
        self.assertFalse(cursor['next'])

    def test_cancelled_is_not_empty_or_retry(self):
        web = self.web(posts(feed('a1'), feed('a2'), more=True))
        self.ks._inspect.side_effect = fastdl.Cancelled()
        with self.assertRaises(fastdl.Cancelled):
            self.extract(HOME + UID)
        self.assertTrue(web.closed)

    def test_series_key_only_can_restore_and_ignores_unrelated_source(self):
        self.web(posts(feed('s1', '《同名剧》第1集'), feed('s2', '同名剧 第02集'),
                       feed('s3', '同名剧 第03集'), feed('s4', '相似同名剧')))
        self.ks._inspect.side_effect = lambda aid, _: dict(id='fake' if aid == 's2' else 'series',
                                                          uid=UID, title='同名剧', total=3)
        pl = self.extract(HOME + UID)
        key = 'ksseries:series'
        col = dict(sources=pl['vd_sources'], source='ks:' + UID, entries=pl['entries'], posts=pl['vd_posts'])
        self.ks.switch(col, key, core_settings())
        seen = {WORK + 's1'}
        for source in ({'key': key, 'uid': 'unrelated'}, {'key': 'ksseries:fake'}, {'key': 'ks:other', 'uid': UID}):
            rows, state = self.ks.post_page(source, col['posts'], seen)
            self.assertEqual(rows, [])
            self.assertFalse(state['next'])
        rows, state = self.ks.post_page({'key': key}, col['posts'], seen)
        self.assertEqual([i['id'] for i in rows], ['s3'])
        self.assertFalse(any(i.get('no') for i in rows))
        self.assertFalse(state['next'])
        self.assertEqual(self.ks._inspect.call_count, 3)

    def test_one_episode_has_no_next_page(self):
        web = self.web()
        meta = {'id': 'drama1', 'uid': UID, 'title': '同名剧', 'total': 1, 'episode': 1}
        col = self.ks.load_series(meta, 'a0', core_settings())
        self.assertFalse(col['posts'])
        self.assertEqual([e.get('no') for e in col['entries']], [1])
        self.assertNotIn('继续读取', col['note'])
        self.assertFalse(web.urls)
