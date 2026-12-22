"""原生多选、未选择默认值和旧协议降级。"""
import asyncio
from types import SimpleNamespace
from unittest import TestCase

from mcp_types import ElicitResult

from link_agent import forms
from link_agent.server import BLINK

from .test_mcp import Harness


class Compatibility(TestCase):
    def test_legacy_fallback_all(self):
        item = dict(options=[dict(kind='gallery', option_id='one', label='图片')], image_count=100,
                    title='合成', cover_available=False)
        self.assertEqual(forms.decode(item, SimpleNamespace(choice='1 · 图片', numbers='全部')),
                         ('one', list(range(1, 101)), False))
        self.assertIsNone(forms.decode(item, SimpleNamespace(choice='1 · 图片', numbers='')))


class Choices(Harness):
    async def test_text_numbers_match_form_and_cover(self):
        menus = []

        async def answer(ctx, params):
            field = params.requested_schema['properties']['choice']
            self.assertNotIn('default', field)
            menus.append(field['enum'])
            return ElicitResult(action='accept', content={'choice': field['enum'][0]})

        async with self.client(elicitation_callback=answer) as client:
            offer = await self.inspect(client, '/video')
            item, = offer['items']
            self.assertIn('choose_download', offer['next_step'])
            self.assertEqual([o['menu_number'] for o in item['options']], [1, 3, 5, 6, 7])
            self.assertEqual([o['with_cover_number'] for o in item['options'] if 'with_cover_number' in o], [2, 4])
            args = dict(inspection_id=offer['inspection_id'], item_id=item['item_id'])
            reply = await self.call(client, 'choose_download', **args)
            self.assertEqual(reply['status'], 'not_submitted')
            self.assertEqual(reply['reason'], 'no_download')
            self.assertIn('暂不下载', reply['message'])
            self.assertEqual((await self.call(client, 'recent_downloads'))['jobs'], [])
        entries, = menus
        self.assertEqual(len(entries), 8)
        for pos, label in enumerate(entries):
            self.assertTrue(label.startswith(f'{pos} · '))
        for o in item['options']:
            label = entries[o['menu_number']]
            self.assertIn(o['label'], label)
            self.assertNotIn('另存封面', label)
            if o['kind'] == 'video':
                combined = entries[o['with_cover_number']]
                self.assertIn(str(o['quality']) + 'p + 另存封面', combined[:24])
        async with self.client(mode='legacy') as plain:
            fallback = await self.call(plain, 'choose_download', **args)
            self.assertEqual(fallback['status'], 'awaiting_choice')
            self.assertEqual(fallback['item'], item)
            self.assertFalse((self.root/'files').exists())

    async def test_multiple_works_before_format_and_declined_form(self):
        async def decline(ctx, params):
            await asyncio.sleep(BLINK + .1)         # 人看见了，点了关闭
            return ElicitResult(action='decline')

        async with self.client(mode='legacy', elicitation_callback=decline) as client:
            offer = await self.inspect(client, '/two')
            self.assertIn('先选作品', offer['next_step'])
            self.assertEqual([i['options'][0]['menu_number'] for i in offer['items']], [1, 1])
            silent, = offer['items'][1]['options']
            self.assertNotIn('with_cover_number', silent)
            self.assertIn('无音轨', silent['label'])
            reply = await self.call(client, 'choose_download', inspection_id=offer['inspection_id'],
                                    item_id=offer['items'][1]['item_id'])
            self.assertEqual(reply['status'], 'not_submitted')
            self.assertEqual(reply['reason'], 'form_closed')
            self.assertIn('直接回复', reply['message'])
            self.assertEqual((await self.call(client, 'recent_downloads'))['jobs'], [])

    async def test_form_refused_before_anyone_could_see_it(self):
        """Codex 开着「完全访问」时不弹选择框，马上替用户回「拒绝」。原来就当用户不想下，停在那里；
        现在把选项列在对话里，回个编号就能下。人自己关掉的照旧算不下（两种协议都一样）"""
        waits = []

        async def answer(ctx, params):
            wait, action = waits.pop(0)
            await asyncio.sleep(wait)
            return ElicitResult(action=action)

        for mode in ('legacy', '2026-07-28'):
            with self.subTest(mode=mode):
                async with self.client(mode=mode, elicitation_callback=answer) as client:
                    offer = await self.inspect(client, '/video')
                    item, = offer['items']
                    args = dict(inspection_id=offer['inspection_id'], item_id=item['item_id'])
                    waits[:] = [(0, 'decline'), (BLINK + .1, 'cancel'), (0, 'cancel')]
                    for expected in ('awaiting_choice', 'not_submitted', 'awaiting_choice'):
                        reply = await self.call(client, 'choose_download', **args)
                        self.assertEqual(reply['status'], expected, reply)
                    self.assertEqual(reply['item'], item)
                    self.assertIn('没有给用户看到', reply['message'])
                    self.assertIn('menu_number', reply['message'])
                    self.assertEqual((await self.call(client, 'recent_downloads'))['jobs'], [])
                    self.assertFalse((self.root/'files').exists())

    async def test_offer_expires_while_selecting(self):
        async def answer(ctx, params):
            label = next(v for v in params.requested_schema['properties']['choice']['enum'] if '1080p' in v)
            self.execute('UPDATE offers SET expires=0')
            return ElicitResult(action='accept', content={'choice': label})

        for mode in ('legacy', '2026-07-28'):
            with self.subTest(mode=mode):
                async with self.client(mode=mode, elicitation_callback=answer) as client:
                    doc = await self.inspect(client)
                    outcome = await self.call(client, 'choose_download', inspection_id=doc['inspection_id'],
                                              item_id=doc['items'][0]['item_id'])
                    self.assertEqual(outcome.get('code'), 'expired', outcome)
                    self.assertFalse((await self.call(client, 'recent_downloads'))['jobs'])
                    self.assertFalse((self.root/'files').exists())

    async def test_conversation_closes_with_unanswered_form(self):
        showing = asyncio.Event()

        async def unanswered(ctx, params):
            showing.set()
            await asyncio.Event().wait()

        async with self.client(mode='legacy', elicitation_callback=unanswered) as client:
            doc = await self.inspect(client)
            request = asyncio.create_task(self.call(client, 'choose_download', inspection_id=doc['inspection_id'],
                                                    item_id=doc['items'][0]['item_id']))
            await asyncio.wait_for(showing.wait(), timeout=8)
            request.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await request
        async with self.client() as restored:
            self.assertFalse((await self.call(restored, 'recent_downloads'))['jobs'])
            self.assertEqual(self.site.requests['/high.mp4', False], 0)
            self.assertFalse((self.root/'files').exists())

    async def test_client_returns_a_choice_outside_the_list(self):
        async def invalid(ctx, params):
            return ElicitResult(action='accept', content={'choice': 'sample-secret'})

        async with self.client(mode='legacy', elicitation_callback=invalid) as client:
            doc = await self.inspect(client)
            async with asyncio.timeout(14):
                reply = await self.call(client, 'choose_download', inspection_id=doc['inspection_id'],
                                        item_id=doc['items'][0]['item_id'])
            self.assertIn(reply['status'], ['error', 'not_submitted'])
            self.assertFalse((await self.call(client, 'recent_downloads'))['jobs'])
            self.assertFalse((self.root/'files').exists())

    async def test_multiple_images_no_default(self):
        actions = ['none', 'first', 'subset', 'all']

        async def select(ctx, params):
            schema = params.requested_schema['properties']['choice']
            self.assertEqual(schema.get('type'), 'array')
            self.assertNotIn('default', schema)
            values = schema['items']['enum']
            self.assertIn('暂不下载', values[0])
            action = actions.pop(0)
            picked = {'none': [], 'first': [values[0]], 'subset': [values[1], values[3]],
                      'all': [next(v for v in values if '全部' in v)]}
            return ElicitResult(action='accept', content={'choice': picked[action]})

        async with self.client(elicitation_callback=select) as client:
            doc = await self.inspect(client, '/pictures')
            args = dict(inspection_id=doc['inspection_id'], item_id=doc['items'][0]['item_id'])
            for _ in range(2):
                self.assertEqual((await self.call(client, 'choose_download', **args))['status'], 'not_submitted')
            self.assertFalse((self.root/'files').exists())
            for indexes in [[1, 3], [1, 2, 3]]:
                paths = await self.finished(client, await self.call(client, 'choose_download', **args))
                self.assertEqual([p.read_bytes() for p in paths], [self.site.media[f'/{n}.png'] for n in indexes])
                direct = self.choice(doc, 'gallery')
                again = await self.call(client, 'start_download', **direct, images=indexes)
                self.assertTrue(again['duplicate'])
            self.assertFalse(actions)

    async def test_cancel_during_wait_on_same_client(self):
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            job = await self.call(client, 'start_download', **self.choice(doc))
            await self.wait_some_bytes(client, job)
            wait = asyncio.create_task(self.call(client, 'get_status', job_id=job['job_id'], wait_seconds=20))
            await asyncio.sleep(.2)
            async with asyncio.timeout(5):
                stop = await self.call(client, 'cancel_download', job_id=job['job_id'])
                self.assertIn(stop['status'], ('canceling', 'canceled'))
                self.assertEqual((await wait)['status'], 'canceled')
            self.assertFalse(list((self.root/'files').glob('**/*')))
