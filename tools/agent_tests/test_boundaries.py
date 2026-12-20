"""跨进程并发、文件身份、泄密和意图边界。"""
import asyncio
import json
import socket
from unittest import TestCase, mock

from mcp_types import ElicitResult

from link_agent.network import Network, public_ip, validate
from link_agent.runtime import Problem, Runtime

from .fixture import ROOT, streams
from .test_mcp import Harness


class Guard(TestCase):
    def test_address_policy(self):
        for ip in ('127.0.0.1', '169.254.169.254', '10.0.0.1', '100.64.0.1', '224.0.0.1', '0.0.0.0',
                   '192.168.1.1', '::1', '::ffff:127.0.0.1', 'fd00::1', 'fe80::1', 'ff02::1',
                   '64:ff9b::7f00:1', '2002:7f00:1::'):
            self.assertFalse(public_ip(ip), ip)
        for url in ['file:///c:/test', 'ftp://example.org/video', 'javascript:alert(1)',
                    'https://a:b@example.org/', 'http://localhost./x', 'http://metadata.internal/',
                    'http://2130706433/a', 'http://0x7f.0.0.1/', 'http://127.1/x', 'http://0177.0.0.1/',
                    'http://[::ffff:127.0.0.1]/x', 'https://example.org:8888/v', 'https://www.example.org\\@localhost',
                    'https://%31%32%37.0.0.1/', 'https://10.1.1.1/', 'http://[fe80::1%25x]/']:
            with self.subTest(url=url), self.assertRaises(Problem):
                validate(url)

    def test_mixed_dns_or_rebinding(self):
        def addr(ip):
            return socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 80)
        net = Network(Runtime(ROOT, ROOT, ()))
        target = validate('http://unit.example.org/video')
        with mock.patch('socket.getaddrinfo', return_value=[addr('1.1.1.1'), addr('10.0.0.2')]), \
                mock.patch('socket.socket') as sock, self.assertRaises(Problem):
            net.connection(target)
        sock.assert_not_called()
        with mock.patch('socket.getaddrinfo', side_effect=[[addr('1.1.1.1')], [addr('127.0.0.1')]]) as dns, \
                mock.patch('socket.socket') as sock:
            conn = net.connection(target)
            sock.return_value.connect.assert_called_once_with(('1.1.1.1', 80))
            self.assertEqual(dns.call_count, 1)
            conn.close()


class Boundaries(Harness):
    async def test_duplicate_cross_client_and_files(self):
        async with self.client() as a, self.client() as b:
            doc = await self.inspect(a, '/silent.mp4')
            choice = self.choice(doc)
            output = self.root / 'files' / '下载 - 直链媒体'
            output.mkdir(parents=True)
            old = output / '视频.mp4'
            old.write_bytes(b'unrelated')
            first, second = await asyncio.gather(self.call(a, 'start_download', **choice),
                                                 self.call(b, 'start_download', **choice))
            self.assertEqual(first['job_id'], second['job_id'])
            self.assertEqual({first['duplicate'], second['duplicate']}, {False, True})
            paths = await self.finished(a, first)
            self.assertEqual(paths[0].parent.name, '下载 - 直链媒体 (2)')
            self.assertEqual(self.site.requests['/silent.mp4', False], 1)
            self.assertEqual(old.read_bytes(), b'unrelated')
            canceled = await self.call(b, 'cancel_download', job_id=first['job_id'])
            self.assertEqual(canceled['status'], 'completed')
            self.assertEqual(streams(paths[0])['streams'][0]['height'], 360)

    async def test_expiry_wrong_choices_and_no_sensitive_outputs(self):
        async with self.client() as client:
            doc = await self.inspect(client, '/unsafe')
            self.assertNotIn('执行命令', json.dumps(doc, ensure_ascii=False))
            args = self.choice(doc)
            for changes in [dict(option_id='o00000000'), dict(item_id='m00000000'), dict(images=[1]),
                            dict(confirmed='true'), dict(confirmed=1), dict(path='../../unsafe'),
                            dict(headers={'Cookie': 'sample-secret'}), dict(url='https://unit.example.org/video')]:
                response = await self.call(client, 'start_download', **(args | changes))
                self.assertEqual(response['status'], 'error')
            self.execute('UPDATE offers SET expires=1')
            response = await self.call(client, 'start_download', **args)
            self.assertEqual(response['code'], 'expired')
            self.assertEqual(self.execute('SELECT count(*) FROM jobs'), [(0,)])
            self.assertFalse((self.root / 'files').exists())
            self.assertEqual(self.site.requests['/high.mp4', False], 0)
            for path in self.database.parent.glob('agent.db*'):
                data = path.read_bytes()
                self.assertNotIn(b'sample-secret', data)
                self.assertNotIn(b'127.0.0.1', data)

    async def test_refuse_non_media_private_and_login(self):
        async with self.client() as client:
            for route, error in [('/bad', 'blocked_url'), ('/private', 'blocked_url'), ('/empty', 'empty'),
                                 ('/locked', 'access'), ('/broken', 'media')]:
                out = await self.call(client, 'inspect_media', text=self.site.origin + route)
                self.assertEqual(out.get('code'), error, out)
            self.assertFalse((self.root / 'files').exists())

    async def test_mutation_never_downgrades(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            original = self.site.media['/high.mp4']
            try:
                self.site.media['/high.mp4'] = self.site.media['/low.mp4']
                job = await self.call(client, 'start_download', **self.choice(doc, height=1080))
                ended = await self.wait_job(client, job)
                self.assertEqual(ended['status'], 'failed')
                self.assertEqual(ended['code'], 'changed')
                self.assertFalse(ended['can_retry'])
                self.assertFalse(list((self.root / 'files').glob('**/*')))
                self.assertEqual(self.site.requests['/low.mp4', False], 0)
            finally:
                self.site.media['/high.mp4'] = original

    async def test_gallery_invalid_and_legacy_form(self):
        async def choose(ctx, params):
            field = params.requested_schema['properties']['choice']
            if field['type'] == 'array':
                return ElicitResult(action='accept', content={'choice': ['第 1 张', '第 3 张']})
            choices = field['enum']
            return ElicitResult(action='accept', content={'choice': choices[1], 'numbers': '1，3'})

        async with self.client(mode='legacy', elicitation_callback=choose) as client:
            doc = await self.inspect(client, '/pictures')
            choice = self.choice(doc, kind='gallery')
            for images in ([1, 4], [1, 1], [0], [False], ['1'], [], [1, -1]):
                r = await self.call(client, 'start_download', **choice, images=images)
                self.assertEqual(r['status'], 'error')
            self.assertFalse((self.root / 'files').exists())
            job = await self.call(client, 'choose_download', item_id=choice['item_id'],
                                  inspection_id=choice['inspection_id'])
            paths = await self.finished(client, job)
            self.assertEqual([p.name for p in paths], ['图片_01.png', '图片_03.png'])
            self.assertEqual((await self.call(client, 'start_download', **choice, images=[3, 1]))['job_id'],
                             job['job_id'])

    async def test_end_index_and_static_player(self):
        async with self.client() as client:
            text = f'{self.site.origin}/end.mp4 和 {self.site.origin}/player'
            result = await self.call(client, 'inspect_media', text=text)
            self.assertEqual(len(result['items']), 2)
            self.assertEqual([i['options'][0]['height'] for i in result['items']], [720, 720])
            self.assertEqual(self.site.requests['/end.mp4', False], 0)
