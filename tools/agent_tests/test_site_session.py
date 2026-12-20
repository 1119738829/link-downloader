"""离线、合成响应。检查标准请求行为和每一次跳转的信任边界。"""
import http.client
import io
import socket
from pathlib import Path
from unittest import TestCase, mock

from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import HTTPError

from link_agent.inspect import Inspector
from link_agent.runtime import Problem, Runtime
from link_agent.site_reader import Reader

WATCH = 'https://www.youtube.com/watch?v=AAAAAAAAAAA'
X_POST = 'https://x.com/i/api/graphql/sample-id/TweetResultByRestId'


class Transport:
    def __init__(self):
        self.responses = []
        self.sent = []

    def queue(self, code=200, headers=(), data=b'{}'):
        lines = [f'HTTP/1.1 {code} Response', f'Content-Length: {len(data)}', *headers, '', '']
        self.responses.append('\r\n'.join(lines).encode() + data)

    def connection(self, u):
        return self

    def request(self, method, target, body, headers):
        self.sent.append(headers)

    def getresponse(self):
        reply = http.client.HTTPResponse(self)
        reply.begin()
        return reply

    def makefile(self, mode):
        return io.BytesIO(self.responses.pop(0))

    def close(self):
        pass


class Session(TestCase):
    def setUp(self):
        self.insp = Inspector(Runtime(Path.cwd(), Path.cwd(), ()))
        self.wire = Transport()
        self.insp.net.connection = self.wire.connection

    def test_no_cookie_from_input_and_per_reader_lifetime(self):
        self.wire.queue(302, ['Location: /watch?v=BBBBBBBBBBB',
                              'Set-Cookie: visit=from_site; Path=/; Secure; HttpOnly',
                              'Set-Cookie: bad=domain; Domain=.com; Path=/',
                              'Set-Cookie: bad=sibling; Domain=music.youtube.com; Path=/'])
        self.wire.queue()
        self.wire.queue()
        self.wire.queue()
        with Reader(self.insp, 'YouTube') as reader:
            response = reader.urlopen(Request(WATCH, headers={
                'Cookie': 'bad=from_input', 'Authorization': 'ignored', 'Proxy-Authorization': 'ignored'}))
            self.assertNotIn('Set-Cookie', response.headers)
            self.assertEqual(self.wire.sent[1].get('Cookie'), 'visit=from_site')
            self.assertNotIn('Authorization', self.wire.sent[0])
            self.assertNotIn('Proxy-Authorization', self.wire.sent[0])
            reader.urlopen('https://music.youtube.com/watch?v=BBBBBBBBBBB')
        with Reader(self.insp, 'YouTube') as second:
            second.urlopen(WATCH)
        for i in (0, 2, 3):
            self.assertNotIn('Cookie', self.wire.sent[i])

    def test_scoped_api_headers_discarded_on_redirect(self):
        self.wire.queue(302, ['Location: https://media.example.org/file',
                              'Set-Cookie: x=only_x; Domain=.x.com; Path=/'])
        self.wire.queue()
        self.wire.queue()
        self.wire.queue()
        headers = {'Authorization': 'sample', 'x-guest-token': 'synthetic'}
        with Reader(self.insp, 'X') as reader:
            reader.urlopen(Request(X_POST, headers=headers))
            reader.urlopen(Request('https://x.com/other', headers=headers))
        with self.insp.net.open(X_POST, headers={**headers, 'Cookie': 'a=b'}):
            pass
        self.assertEqual(self.wire.sent[0]['Authorization'], 'sample')
        self.assertEqual(self.wire.sent[0]['X-Guest-Token'], 'synthetic')
        for h in self.wire.sent[1:]:
            self.assertNotIn('Authorization', h)
            self.assertNotIn('X-Guest-Token', h)
        self.assertNotIn('Cookie', self.wire.sent[1])
        self.assertNotIn('Cookie', self.wire.sent[3])

    def test_https_has_default_authority_and_checked_socket(self):
        net = Inspector(self.insp.runtime).net
        address = (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('1.1.1.1', 443))
        with mock.patch('socket.getaddrinfo', return_value=[address]) as dns, \
                mock.patch('socket.socket') as sock, mock.patch('ssl.create_default_context') as context:
            conn = net.connection(net.valid(WATCH))
            conn.request('GET', '/')
            sock.return_value.connect.assert_called_once_with(address[-1])
            secure = context.return_value.wrap_socket
            secure.assert_called_once_with(sock.return_value, server_hostname='www.youtube.com')
            self.assertIn(b'\r\nHost: www.youtube.com\r\n', secure.return_value.sendall.call_args.args[0])
            self.assertEqual(dns.call_count, 1)
            conn.close()

    def test_rejection_status_is_not_a_generic_parser_error(self):
        self.wire.queue(412, data=b'ignore this secret response')
        with Reader(self.insp, '哔哩哔哩') as reader, self.assertRaises(Problem) as caught:
            reader.urlopen('https://www.bilibili.com/video/BV1234567890')
        self.assertEqual(caught.exception.code, 'access')
        self.assertIn('412', str(caught.exception))
        self.assertNotIn('secret', str(caught.exception))

    def test_optional_media_denial_is_not_retried_or_confused_with_a_page(self):
        self.wire.queue(403)
        self.wire.queue(403)
        self.wire.queue(429)
        stream = Request('https://aweme.snssdk.com/aweme/v1/play/?ratio=1', headers={'Range': 'bytes=0-31'})
        with Reader(self.insp, '抖音') as reader:
            for _ in range(2):
                with self.assertRaises(HTTPError):
                    reader.urlopen(stream)
            self.assertEqual(len(self.wire.sent), 1)
            with self.assertRaises(Problem):
                reader.urlopen('https://www.douyin.com/video/123')
            with self.assertRaisesRegex(Problem, '429'):
                reader.urlopen(Request(stream.url + '2', headers=stream.headers))
