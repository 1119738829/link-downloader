"""作者主页和选集在两端共用的内容。这里不访问网站。"""
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from testkit import BRIDGE, PROGRAMS, needs, needs_program
from app import collection, core, result_store, site_login
from .support import core_settings


def profile(platform):
    dy = platform == '抖音'
    site = 'douyin.com' if dy else 'kuaishou.com'
    prefix = 'dy' if dy else 'ks'
    return dict(id='author', title='测试作者', vd_kind=platform + '主页', extractor_key='DouyinUser' if dy else 'KuaishouShare',
                vd_avatar=f'https://www.{site}/face.jpg',
                vd_posts=dict(next=2, total=12, note='', session='page'),
                vd_sources=[dict(key=prefix + 'mix:25', label='合集 · 植物', kind='合集', title='植物', count=3),
                            (dict(key='dyplaylet:57', label='短剧 · 茶', kind='短剧', title='茶', count=4) if dy else
                             dict(key='ksfav:57', label='收藏夹 · 茶', kind='收藏夹', title='茶', count=4))],
                entries=[dict(_type='url', url=f'https://www.{site}/video/24', id='24', title='作品',
                              date='2026-02-04', image=True, thumbnail=f'https://www.{site}/24.jpg')])


class AuthorListsTest(unittest.TestCase):
    def test_author_and_lists_are_separate(self):
        for site, key in (('抖音', 'douyin:author'), ('快手', 'ks:author')):
            with self.subTest(site=site):
                info = profile(site)
                col = collection.from_playlist(info)
                last = '短剧' if site == '抖音' else '收藏夹'
                self.assertEqual([s['label'] for s in col.get('sources', [])], ['作品', '合集 · 植物', last + ' · 茶'])
                self.assertEqual((col['source'], col['platform'], col['avatar']), (key, site, info['vd_avatar']))
                self.assertEqual(col['entries'][0]['date'], '2026-02-04')
                self.assertTrue(col['entries'][0]['image'])
                self.assertNotIn('episode', col['entries'][0])
                self.assertIn('1 / 12', collection.summary(col))
                self.assertIn('合集', collection.summary(col))
                self.assertIn(last, collection.summary(col))
                stored = result_store.open_list(result_store.unpack(result_store.pack(result_store.public(col))))
                stored.update(source=col['sources'][1]['key'], posts=None, entries=[])
                self.assertEqual(collection.switch(stored, key, core_settings()), col['entries'])
                self.assertEqual(stored['posts']['next'], 2)

    def test_unusable_sources_and_profile_images(self):
        info = profile('抖音')
        info['vd_sources'].extend([info['vd_sources'][0], dict(key='watchlater', label='伪造来源'),
                                   dict(key='dyfav:31', label='仅自己可见', kind='收藏夹', private=True),
                                   dict(key='dyfolder:91', label='对方的收藏', kind='收藏夹')])
        for url in ('http://example.com/image', 'https://u:p@www.douyin.com/a', 'https://127.0.0.1/a', 'data:image/png,'):
            col = collection.from_playlist(dict(info, vd_avatar=url))
            self.assertEqual(len(col['sources']), 3)
            self.assertFalse(col.get('avatar'))
            with self.assertRaises(RuntimeError):
                collection.switch(col, 'watchlater', core_settings())

    def test_empty_works_tab_may_have_other_lists(self):
        col = collection.from_playlist(dict(profile('快手'), entries=[]))
        self.assertIsNotNone(col)
        self.assertEqual(col['entries'], [])
        self.assertGreater(len(col['sources']), 1)
        self.assertIsNone(collection.from_playlist(dict(entries=[])))

    def test_profile_does_not_duplicate_a_directory_on_later_pages(self):
        col = collection.from_playlist(profile('抖音'))
        extra = dict(key='dyplaylet:25', title='新标题', kind='合集', label='合集 · 新标题', count=7)
        collection.merge_sources(col, [extra])
        self.assertEqual(len(col['sources']), 3)
        self.assertEqual((col['sources'][1]['key'], col['sources'][1]['count']), ('dymix:25', 7))
        self.assertEqual(col['sources'][1]['label'], '合集 · 新标题')
        self.assertEqual(col['sources'][0]['posts']['next'], 2)

    def test_profile_avatar_must_belong_to_the_same_site(self):
        for site, host, expected in [('抖音', 'p1.douyinstatic.com', True), ('抖音', 'p1.kwimgs.com', False),
                                     ('快手', 's1.kwaicdn.com', True), ('快手', 'www.douyin.com', False)]:
            col = collection.from_playlist(dict(profile(site), vd_avatar='https://' + host + '/a.png'))
            self.assertIs(bool(col.get('avatar')), expected)

    def test_playlet_landing_and_real_title(self):
        col = collection.probe(dict(extractor_key='DouyinShare', id='22',
                                    douyin_mix=dict(route='playlet', kind='短剧', id='5', no=2, total=3)), '', None)
        self.assertEqual(col['lazy'], 'https://www.iesdouyin.com/share/playlet/detail/5/')
        self.assertEqual(col['kind'], '短剧')
        full = dict(vd_kind='合集', title='茶艺入门', entries=[dict(url='https://www.douyin.com/video/22', id='22',
                                                             title='温杯', episode_number=2)])
        collection.load_lazy(col, lambda url: full)
        self.assertEqual((col['title'], col['kind'], col['current']), ('茶艺入门', '合集', 0))
        self.assertEqual(col['entries'][0]['episode'], '第02集')

    def test_kuaishou_login_recognizes_only_login_marker(self):
        site = site_login.get('kuaishou.com')
        self.assertIsNotNone(site)
        self.assertEqual(site.url, 'https://www.kuaishou.com/')
        cookie = dict(domain='.kuaishou.com', value='test', name='kuaishou.server.webday7_st')
        self.assertTrue(site_login.has_login(site, [cookie]))
        self.assertTrue(site_login.has_login(site, [dict(cookie, name='kuaishou.server.web_st')]))
        self.assertFalse(site_login.has_login(site, [dict(cookie, name='did'), dict(cookie, name='userId'),
                                                     dict(cookie, domain='notkuaishou.com')]))

    def test_unknown_series_position_is_not_the_seed_index(self):
        info = dict(ks_series=dict(uid='author', title='山间', id='91', total=120), id='v', extractor_key='KuaishouShare')
        col = collection.probe(info, '', None)
        col.update(entries=[dict(id='v', title='清泉', url='https://www.kuaishou.com/short-video/v')], current=0)
        self.assertEqual(collection.position(col), '120 集')
        self.assertEqual(collection.current_episode(info, col), '')
        info['ks_series']['episode'] = 3
        col = collection.probe(info, '', None)
        self.assertEqual(collection.current_episode(info, col), '第003集')
        self.assertEqual(collection.position(col), '3/120')

    def test_kuaishou_single_episode_opens_the_verified_series(self):
        series = dict(id='98', uid='u3', title='寻茶', total=4)
        info = dict(ks_series=series, id='sample', extractor_key='KuaishouShare')
        col = collection.probe(info, 'https://www.kuaishou.com/short-video/sample', None)
        self.assertIsNotNone(col)
        self.assertEqual((col['kind'], col['title'], col['episodes'], col['entries']), ('短剧', '寻茶', 4, None))
        entries = [dict(id='sample', title='山间', url='https://www.kuaishou.com/short-video/sample', no=3)]
        settings = core_settings()
        def load(series, video_id, cfg):
            self.assertEqual((series['id'], video_id, cfg), ('98', 'sample', settings))
            return dict(entries=entries, current=0, episodes=4, title='寻茶', kind='短剧', note='只找到一集')
        with mock.patch.dict('sys.modules', {'app.ks_lists': mock.Mock(load_series=load)}):
            import app
            with mock.patch.object(app, 'ks_lists', sys.modules['app.ks_lists'], create=True):
                collection.load_lazy(col, None, settings)
        self.assertEqual((col['current'], col['episodes'], col['entries'][0]['episode']), (0, 4, '第03集'))
        self.assertIn('只找到', col['note'])


class DouyinFavoritePagingTest(unittest.TestCase):
    @needs_program('node')
    def test_late_replies_do_not_change_the_selected_tab_or_folder(self):
        from app import douyin_lists
        js = r"""
        global.location = {hostname:'www.douyin.com', pathname:'/user/self'};
        global.self = global.top = global.window = global;
        global.XMLHttpRequest = class {addEventListener(_, fn) { this.read = fn; } send() {}};
        let now = 10000, current = '视频', hit;
        Date.now = () => now;
        const actions = [];
        function node(name, left) {
          return {innerText:name, getClientRects:()=>[1], getBoundingClientRect:()=>({left,top:0,height:2,width:2}),
            getAttribute:()=>name===current?'true':'false', closest:()=>null, contains(other){return other===this},
            click:()=>actions.push(left)};
        }
        const tabs = ['视频','收藏夹','合集'].map(node), folders = ['同名','同名'].map(node);
        for (const tab of tabs) tab.parentElement = {children:tabs};
        global.getComputedStyle = () => ({visibility:'visible'});
        global.document = {title:'', body:{innerText:''}, querySelector:()=>null,
          querySelectorAll:q=>q.includes('data-tabkey')?tabs:folders, elementFromPoint:()=>hit,
          scrollingElement:{scrollTo:()=>actions.push('滚动')}};
        OBSERVE;
        function give(path, data, query='') {
          const x = new XMLHttpRequest();
          Object.assign(x, {responseURL:'https://www.douyin.com/aweme/v1/web/'+path+'/?'+query,
            status:200, responseType:'json', response:{status_code:0,...data}});
          x.send(); x.read();
        }
        give('collects/list', {collects_list:[{collects_id:'91',collects_name:'同名'}, {collects_id:'92',collects_name:'同名'}]});
        give('aweme/listcollection', {aweme_list:[{aweme_id:'1'}],has_more:true});
        give('mix/listcollection', {mix_infos:[{mix_id:'12'}]});
        const waitVideo = VIDEO;
        now += 2000;
        give('aweme/listcollection', {aweme_list:[{aweme_id:'99'}],has_more:true});
        give('mix/listcollection', {mix_infos:[{mix_id:'12'}]});
        const duplicate = VIDEO;
        current='收藏夹'; hit=folders[1];
        const waitFolder = FIRST;
        give('collects/video/list', {aweme_list:[{aweme_id:'21'}],has_more:true}, 'collects_id=92');
        const first = FIRST;
        now += 2000;
        give('collects/video/list', {aweme_list:[{aweme_id:'11'}],has_more:true}, 'collects_id=91');
        const waitMore = SECOND;
        now += 2000;
        give('collects/video/list', {aweme_list:[{aweme_id:'12'}]}, 'collects_id=91&cursor=10');
        const old = SECOND;
        give('collects/video/list', {aweme_list:[{aweme_id:'22'}]}, 'collects_id=92&cursor=10');
        const second = SECOND;
        console.log(JSON.stringify({actions, waits:[waitVideo,duplicate,waitFolder,waitMore,old], first, second}));
        """
        for token, key, page in [('VIDEO', 'dyfav:all', 2), ('FIRST', 'dyfolder:92', 1), ('SECOND', 'dyfolder:92', 2)]:
            js = js.replace(token, douyin_lists.FAVORITE_PAGE.replace('__KEY__', json.dumps(key)).replace('__PAGE__', str(page)))
        js = js.replace('OBSERVE', douyin_lists.FAVORITES)
        result = subprocess.run([PROGRAMS['node'], '-'], input=js, capture_output=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(out['actions'], ['滚动', 1, '滚动'])
        self.assertEqual(out['waits'], [''] * 5)
        self.assertEqual([json.loads(out[k])['items'][0]['id'] for k in ('first', 'second')], ['21', '22'])

    def test_empty_and_duplicate_pages_do_not_hide_newer_results_or_advance_forever(self):
        from app import douyin_lists as api
        for key in ('dyfav:music', 'dyfolder:92'):
            with self.subTest(key=key):
                src = dict(key=key, count=0)
                page = mock.Mock(sources={key: src})
                with mock.patch.object(api, '_session', return_value=page):
                    _, cursor = api._favorite_rows(src, dict(items=[], more=True), 1, set())
                    self.assertEqual(cursor['next'], 2)
                    seen = {'1' if key == 'dyfav:music' else 'https://www.douyin.com/video/1'}
                    page.get.return_value = dict(items=[dict(id='1')], more=True)
                    rows, cursor = api.post_page(src, cursor, seen)
                    self.assertEqual((rows, cursor['next']), ([], 3))
                    page.get.return_value = dict(items=[dict(id='2')], more=True)
                    rows, cursor = api.post_page(src, cursor, seen)
                    self.assertEqual(([r['id'] for r in rows], cursor['next']), (['2'], 4))
                    page.get.return_value = dict(items=[], more=True)
                    for _ in range(3):
                        rows, cursor = api.post_page(src, cursor, seen)
                    self.assertEqual(cursor['next'], 0)
                    self.assertIn('停止', cursor['note'])
                    self.assertEqual(page.get.call_count, 5)

    @needs('yt_dlp')
    def test_account_change_while_reading_an_empty_page_still_closes_session(self):
        from app import douyin_lists as api, douyin_posts as posts
        tab = mock.Mock()
        tab.readPosts.return_value = json.dumps(dict(key='dyfav:all', items=[], more=True))
        with mock.patch.object(posts, 'phone', tab), mock.patch.object(api, '_login', side_effect=[([], b'a'), ([], b'b')]):
            page = api._Favorites(None, (), b'a')
            posts._register(page)
            self.addCleanup(posts._close, page.key)
            with self.assertRaises(api.LoginRequired):
                page.get('dyfav:all', 1)
            tab.closePosts.assert_called_once()
            self.assertFalse(page.pages or page.mark)


class AuthorBridgeTest(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(sys, 'path', [BRIDGE] + sys.path):
            import android_bridge
            import bridge_parse
        self.b, self.parse = android_bridge, bridge_parse
        for patch in (mock.patch.object(self.b, '_settings', core_settings),
                      mock.patch.object(self.parse, '_list_record')):
            patch.start()
            self.addCleanup(patch.stop)

    def test_author_catalog_explicit_file_opens_checked_series(self):
        from app import ks_catalog
        data = dict(uid='demo', id='series1', total=2, title='茶园')
        with tempfile.TemporaryDirectory() as folder, mock.patch('app.config.data_root', return_value=folder):
            text = ks_catalog.dumps(data, ['a', 'b'])
            bad = json.loads(self.b.import_ks_catalog(text.replace('kuaishou.com', 'example.org')))
            self.assertIn('error', bad)
            self.assertFalse(ks_catalog.for_author('demo'))
            sheet = json.loads(self.b.import_ks_catalog('\ufeff' + text))['playlist']
            self.addCleanup(self.b.release_result, sheet['key'])
            self.assertEqual((sheet['kind'], sheet['platform'], sheet['episodes']), ('短剧', '快手', 2))
            self.assertIn('本机选集清单', sheet['note'])
            self.assertEqual([e['episode'] for e in sheet['entries']], ['第01集', '第02集'])
            self.assertIsNone(sheet['posts'])
            self.assertIsNotNone(ks_catalog.find(data, 'a'))

    def test_android_receives_all_sources_and_avatar(self):
        for site in ('抖音', '快手'):
            with self.subTest(site=site):
                raw = profile(site)
                with mock.patch.object(self.b, '_core') as core:
                    core.platform_name.return_value = site
                    sheet = self.parse._playlist_result(raw, 'test', None, None)['playlist']
                self.addCleanup(self.b.release_result, sheet.get('key', ''))
                self.assertEqual(sheet.get('avatar'), raw['vd_avatar'])
                last = '短剧' if site == '抖音' else '收藏夹'
                self.assertEqual([s['kind'] for s in sheet['sources']], ['作者作品', '合集', last])
                self.assertEqual(sheet['posts']['next'], 2)
                self.assertIn('error', json.loads(self.b.collection_switch(sheet['key'], 'watchlater')))

    def test_after_accepting_a_page_new_sources_can_be_selected(self):
        for site, pref, kind in (('抖音', 'dymix:', '合集'), ('快手', 'ksseries:', '短剧')):
            col = collection.from_playlist(dict(profile(site), vd_sources=[]))
            key = self.parse._list_sheet(col)['key']
            self.addCleanup(self.b.release_result, key)
            new = dict(key=pref + '42', label=kind + ' · 山间', title='山间', kind=kind, count=5, uid='author', video_id='episode')
            bad = dict(key='dyfolder:2', label='对方收藏', kind='收藏夹')
            cursor = dict(next=3, total=15, note='', sources=[new, new, bad])
            src = col['source']
            with mock.patch.object(collection, 'post_page', return_value=([], cursor)):
                result = json.loads(self.b.collection_more(key, src, '{}', ''))
            self.assertEqual(len(col['sources']), 1)
            sources = json.dumps(result['posts']['sources'])
            for _ in range(2):
                display = json.loads(self.b.accept_sources(key, src, sources))
                self.assertEqual([s['label'] for s in display], ['作品', new['label']])
                self.assertNotIn('video_id', display[-1])
            self.assertEqual(col['sources'][1].get('video_id'), 'episode')
            self.assertEqual(json.loads(self.b.accept_sources(key, 'bad', sources)), [])
            self.assertEqual(col['sources'][0]['posts']['next'], 2)
            self.assertEqual(json.loads(self.b.accept_sources('closed', src, sources)), [])

    def test_android_must_accept_the_resolved_type_and_title_before_changing_the_menu(self):
        col = collection.from_playlist(profile('抖音'))
        key = self.parse._list_sheet(col)['key']
        self.addCleanup(self.b.release_result, key)
        chosen = col['sources'][2]
        page = dict(id='57', title='春茶', vd_kind='合集', playlist_count=1,
                    entries=[dict(id='42', title='采摘', url='https://www.douyin.com/video/42')])
        with mock.patch.object(core.Parser, '_flat', return_value=page):
            result = json.loads(self.b.collection_switch(key, chosen['key']))
        self.assertEqual(chosen['kind'], '短剧')
        data = json.dumps(result['resolved'])
        self.assertEqual(json.loads(self.b.accept_sources(key, 'dymix:25', data)), [])
        display = json.loads(self.b.accept_sources(key, chosen['key'], data))
        self.assertEqual((display[2]['label'], display[2]['kind'], display[2]['count']), ('合集 · 春茶', '合集', 1))
        collection.merge_sources(col, profile('抖音')['vd_sources'])
        self.assertEqual(chosen['label'], '合集 · 春茶')
        self.assertEqual(chosen['kind'], '合集')

    def test_android_single_episode_can_read_more(self):
        source = dict(key='ksseries:42', label='短剧 · 山间', kind='短剧', count=8)
        col = dict(kind='短剧', title='山间', platform='快手', source=source['key'], sources=[source],
                   entries=[dict(url='https://www.kuaishou.com/short-video/3a', title='清泉')], current=0,
                   posts=dict(next=2, total=8, note='仍有未读取的作品'), note='仍有未读取的作品')
        key = self.b.results.remember(col=col)
        self.addCleanup(self.b.release_result, key)
        sheet = json.loads(self.b.collection_entries(key))
        self.assertEqual((sheet['key'], sheet['source'], sheet['posts']['next']), (key, source['key'], 2))
        self.assertEqual(sheet['sources'][0]['kind'], '短剧')
        col['ks_series'] = dict(uid='author', id='42', title='山间', total=8)
        page = [dict(id='3b', no=2, title='山路', url='https://www.kuaishou.com/short-video/3b')]
        state = dict(next=3, total=8, note='已核对 2 集')
        with mock.patch('app.ks_lists.post_page', return_value=(page, state)):
            result = json.loads(self.b.collection_more(key, source['key'], json.dumps(col['posts']), col['entries'][0]['url']))
        self.assertEqual(result['entries'][0]['episode'], '第02集')
        self.assertEqual(len(json.loads(self.b.collection_entries(key))['entries']), 1)
        self.assertTrue(self.b.accept_series_page(key, source['key'], 2, json.dumps(result)))
        self.assertFalse(self.b.accept_series_page(key, source['key'], 2, json.dumps(result)))
        reopened = json.loads(self.b.collection_entries(key))
        self.assertEqual(reopened['posts']['next'], 3)
        self.assertEqual(reopened['note'], state['note'])
        self.assertEqual(len(reopened['entries']), 2)

    def test_mine_does_not_number_the_favorited_collections(self):
        src = dict(key='dyfav:mix', kind='合集', session='test', count=1)
        col = dict(private=True, platform='抖音', session='test', sources=[src])
        with mock.patch('app.douyin_lists._session') as session:
            session.return_value.get.return_value = dict(items=[dict(id='31', title='茶艺')])
            self.assertNotIn('episode', collection.switch(col, 'dyfav:mix', core_settings())[0])

    def test_android_empty_public_tab_can_switch(self):
        raw = dict(profile('抖音'), entries=[])
        with mock.patch.object(self.b, '_core') as core:
            core.platform_name.return_value = '抖音'
            result = self.parse._playlist_result(raw, 'test', None, None)
        self.assertIn('playlist', result)
        self.addCleanup(self.b.release_result, result['playlist']['key'])
        self.assertEqual(len(result['playlist']['sources']), 3)

    def test_private_folders_have_no_history_and_expire_with_panel(self):
        import app
        source = dict(key='dyfav:1', label='我的文件夹', kind='收藏夹', count=1)
        private = dict(kind='我的收藏', title='我的抖音收藏夹', platform='抖音', private=True, account='hidden',
                       source=source['key'], sources=[source], posts=dict(total=1, next=0, note=''),
                       entries=[dict(id='1', title='私密收藏的作品', url='https://www.douyin.com/video/1')])
        lists = mock.Mock(LoginRequired=RuntimeError)
        lists.mine.return_value = private
        with mock.patch.dict(sys.modules, {'app.douyin_lists': lists}), mock.patch.object(app, 'douyin_lists', lists, create=True):
            data = json.loads(self.b.douyin_favorites())
            self.assertNotIn('hidden', str(data))
            self.assertTrue(data['playlist']['private'])
            key = data['playlist']['key']
            self.assertIsNone(result_store.public(self.b.results.collection(key)))
            self.assertEqual(json.loads(self.b.verify_douyin_favorites(key)), {'ok': True})
            lists.verify_mine.side_effect = RuntimeError('抖音登录已变更')
            self.assertIn('error', json.loads(self.b.verify_douyin_favorites(key)))
            self.assertTrue(json.loads(self.b.collection_more(key, 'dyfav:1', '{}', ''))['login_changed'])
            self.b.release_result(key)
            self.assertIsNone(self.b.results.collection(key))
            lists.close.assert_called_once()
            self.assertIn('error', json.loads(self.b.verify_douyin_favorites(key)))
        self.parse._list_record.assert_not_called()

    def test_failed_favorite_publication_releases_private_page(self):
        from app import douyin_lists
        private = dict(kind='我的收藏', title='我的抖音收藏夹', platform='抖音', private=True,
                       session='first', entries=[], sources=[], source='')
        before = set(self.b.results._cols)
        with mock.patch.object(douyin_lists, 'mine', return_value=private), \
                mock.patch.object(douyin_lists, 'close') as close, \
                mock.patch.object(self.parse, '_phone_sources', side_effect=ValueError('不应显示的内容')):
            result = self.b.douyin_favorites()
            self.assertNotIn('不应显示的内容', result)
            self.assertIn('error', json.loads(result))
            self.assertEqual(set(self.b.results._cols), before)
            close.assert_called_once()
