"""核对读取上限、压缩文档、截断响应和重试。仅使用本机样本。"""
import gzip
import io
import json
import zlib
from unittest import TestCase

from link_agent import entry
from link_agent.network import Network
from link_agent.runtime import Problem, Runtime
from link_agent.segments import segment

from .fixture import ROOT, VIDEO, streams
from .test_mcp import Harness


class Limits(TestCase):
    def test_parser_pipe_is_bounded_before_writing(self):
        subject = {'items': ['大' * 80]}
        self.assertEqual(json.loads(entry.encode_result(subject, 512)), subject)
        with self.assertRaises(Problem) as caught:
            entry.encode_result(subject, 110)
        self.assertEqual(caught.exception.code, 'too_large')

    def test_inspection_budget_spans_requests(self):
        net = Network(Runtime(ROOT, ROOT, ()), read_budget=5)
        self.assertEqual(net.read(io.BytesIO(b'abcde'), 3, prefix=True), b'abc')
        with self.assertRaises(Problem) as caught:
            net.read(io.BytesIO(b'123'), 3)
        self.assertEqual(caught.exception.code, 'too_large')

    def test_segment_expansion_is_bounded(self):
        net = Network(Runtime(ROOT, ROOT, ()))
        net.plan_remaining = 200
        base = 'https://example.org/' + 'a' * 80 + '/'
        first = segment(net, base, 'chunk-1.ts', 'https://example.org/')
        self.assertTrue(first['url'].startswith(base))
        with self.assertRaises(Problem) as caught:
            segment(net, base, 'chunk-2.ts', 'https://example.org/')
        self.assertEqual(caught.exception.code, 'too_large')


class Responses(Harness):
    def compressed(self, name, data, encoding='gzip'):
        self.site.media[name] = data
        self.site.encodings[name] = encoding
        self.addCleanup(self.site.media.pop, name)
        self.addCleanup(self.site.encodings.pop, name)

    async def test_compressed_metadata(self):
        # 模拟站点无视 identity 并对压缩后的表示执行区间请求。
        self.compressed('/compressed', gzip.compress(VIDEO.encode()))
        self.compressed('/deflate', zlib.compress(VIDEO.encode()), 'deflate')
        self.compressed('/compressed.m3u8', gzip.compress(self.site.media['/stream.m3u8']))
        async with self.client() as client:
            for route in ('/compressed', '/deflate', '/compressed.m3u8'):
                with self.subTest(route=route):
                    doc = await self.inspect(client, route)
                    self.assertTrue(self.choice(doc, height=720))
            self.assertFalse((self.root/'files').exists())

    async def test_reject_bad_encoding_and_ranges(self):
        self.compressed('/corrupt', gzip.compress(VIDEO.encode())[:-4])
        self.compressed('/huge', gzip.compress(b'x' * (3 * 1024 * 1024 + 10)))
        self.compressed('/data.mp4', gzip.compress(self.site.media['/silent.mp4']))
        self.site.wrong_range.add('/low.mp4')
        self.addCleanup(self.site.wrong_range.discard, '/low.mp4')
        async with self.client() as client:
            for route, code in [('/corrupt', 'encoding'), ('/huge', 'too_large'),
                                ('/data.mp4', 'encoding'), ('/low.mp4', 'range')]:
                with self.subTest(route=route):
                    result = await self.call(client, 'inspect_media', text=self.site.origin + route)
                    self.assertEqual(result.get('code'), code, result)
        self.assertFalse((self.root/'files').exists())

    async def test_incomplete_response_retries_once(self):
        self.site.short.add('/low.mp4')
        self.addCleanup(self.site.short.discard, '/low.mp4')
        async with self.client() as client:
            offer = await self.inspect(client, '/low.mp4')
            job = await self.call(client, 'start_download', **self.choice(offer))
            outcome = await self.wait_job(client, job)
            self.assertEqual(outcome['status'], 'failed')
            self.assertIn(outcome['code'], ('network', 'incomplete'))
            self.assertTrue(outcome['can_retry'])
            self.assertEqual(list((self.root/'files').glob('**/*')), [])
            self.site.short.discard('/low.mp4')
            retry = dict(job_id=job['job_id'], attempt=1, confirmed=True)
            done = await self.call(client, 'retry_download', **retry)
            path, = await self.finished(client, done)
            self.assertEqual(streams(path)['streams'][0]['height'], 720)
            again = await self.call(client, 'retry_download', **retry)
            self.assertEqual(again['attempt'], 2)
            self.assertEqual(again['status'], 'completed')
            self.assertEqual(self.site.requests['/low.mp4', False], 2)
            self.assertEqual(len(list((self.root/'files').glob('**/*.mp4'))), 1)
