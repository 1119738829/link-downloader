"""原生多选、未选择默认值和旧协议降级。"""
import asyncio
from types import SimpleNamespace
from unittest import TestCase

from mcp_types import ElicitResult

from link_agent import forms

from .test_mcp import Harness


class Compatibility(TestCase):
    def test_legacy_fallback_all(self):
        item = dict(options=[dict(kind='gallery', option_id='one', label='图片')], image_count=100,
                    title='合成', cover_available=False)
        self.assertEqual(forms.decode(item, SimpleNamespace(choice='1 · 图片', numbers='全部')),
                         ('one', list(range(1, 101)), False))
        self.assertIsNone(forms.decode(item, SimpleNamespace(choice='1 · 图片', numbers='')))


class Choices(Harness):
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
