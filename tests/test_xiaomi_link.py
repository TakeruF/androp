# SPDX-License-Identifier: GPL-3.0-only
"""Account beta child, using anonymous pipes and only the synthetic Lab service."""
import asyncio
import base64
from contextlib import asynccontextmanager, ExitStack, redirect_stderr
from datetime import datetime, timedelta, timezone
from functools import partial
import io
import json
import math
import os
from pathlib import Path
import selectors
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, call, patch
import zlib

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from multidict import CIMultiDict

if __package__:
    from .xiaomi_login_fixture import MockService, Response, MARKER, SECRET, b64, lab
else:
    from xiaomi_login_fixture import MockService, Response, MARKER, SECRET, b64, lab

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import xiaomi_link as link


def png(width=64, height=64):
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))
    header = struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header)
            + chunk(b'IDAT', zlib.compress((b'\x00' + b'\xff' * 64) * 64)) + chunk(b'IEND', b''))


def encode(obj):
    return json.dumps(obj, separators=(',', ':')).encode()


LINK = {'command': 'link', 'consent': True}
LOGIN_PAGE = lab.ACCOUNT + '/fe/service/login'
LOGIN_CALLBACK = 'https://sts-idm.api.io.mi.com/sts'
LOGIN_QR = lab.ACCOUNT + '/pass/qr/login?ticket=img%2B%2F%3D'
LOGIN_POLL = 'https://sgp.lp.account.xiaomi.com/lp/s?ticket=wait%3D'
ISSUER = lab.IDM + '/app' + lab.SERVICE + '/lv2Cert'
LEAF = lab.IDM + '/app' + lab.SERVICE + '/lyra/getCert'
ANONYMOUS_REQUESTS = [
    lab.ACCOUNT + '/pass/serviceLogin', lab.ACCOUNT + '/longPolling/loginUrl',
    LOGIN_QR, LOGIN_POLL, LOGIN_CALLBACK + '?ticket=fixture%2B%3D', ISSUER, LEAF]
RESET_NAMES = ('userId', 'cUserId', 'serviceToken', 'passToken')
PAST = 'Thu, 01 Jan 1970 00:00:00 GMT'
FUTURE = 'Fri, 01 Jan 2100 00:00:00 GMT'


class XiaomiLinkPipeTests(unittest.TestCase):
    def test_delayed_host_write_and_eof_share_one_input_deadline(self):
        command = encode(LINK) + b'\n'
        with (patch.object(link, 'time') as clock,
              patch.object(link.select, 'select', return_value=([7], [], [])) as wait,
              patch.object(link.os, 'read', side_effect=[command, b''])):
            # The host finishes verifying the child eight seconds after launch.
            clock.monotonic.side_effect = [100, 100, 108]
            self.assertEqual(link._read(7), command)
            self.assertEqual(wait.call_args_list, [call([7], [], [], 15), call([7], [], [], 7)])

    def test_complete_line_without_eof_times_out(self):
        with (patch.object(link, 'time') as clock,
              patch.object(link.select, 'select', side_effect=[([7], [], []), ([], [], [])]) as wait,
              patch.object(link.os, 'read', return_value=encode(LINK) + b'\n')):
            clock.monotonic.side_effect = [100, 100, 115]
            with self.assertRaises(TimeoutError):
                link._read(7)
            wait.assert_called_with([7], [], [], 0)

    def test_input_limit_includes_newline(self):
        limit = 4 * ((16384 + 2) // 3) + 128
        with patch.object(link.select, 'select', return_value=([7], [], [])):
            frame = b' ' * (limit - 1) + b'\n'
            with patch.object(link.os, 'read', side_effect=[frame, b'']):
                self.assertEqual(link._read(7), frame)
            with patch.object(link.os, 'read', return_value=b' ' + frame):
                with self.assertRaises(link.LinkError):
                    link._read(7)

    def test_output_deadline_stays_at_five_seconds(self):
        with (patch.object(link, 'time') as clock, patch.object(link, '_pipe', return_value=8),
              patch.object(link.select, 'select', return_value=([], [], [])) as wait):
            clock.monotonic.return_value = 100
            with self.assertRaises(TimeoutError):
                link._emit(event='valid')
            wait.assert_called_once_with([], [8], [], 5)


class TimerSelector(selectors.DefaultSelector):
    """Skip idle time while asyncio still schedules and cancels real tasks."""
    now = 0.0

    def select(self, timeout=None):
        if timeout is None:
            raise AssertionError('no pending timer for the synthetic reply')
        self.now += timeout
        return super().select(0)


class BetaService(MockService):
    """Synthetic server-selected URLs, independent of the Lab's fixed routes."""
    image_url = lab.ACCOUNT + '/longPolling/qr?ticket=img%2B%2F%3D'
    poll_url = lab.ACCOUNT + '/longPolling/login?ticket=wait%3D'

    def __init__(self, test):
        super().__init__(test)
        self.challenge.update(qr=self.image_url, lp=self.poll_url)
        self.status = 200
        self.cookie_scope = {}
        self.set_cookies = []
        self.sent_headers = CIMultiDict()
        self.cookie_jar = None
        self.delays = {}
        self.expected_exchange = None

    async def reply(self, url, response):
        # The request has already been accepted. Delay only the response.
        if delay := self.delays.get(str(url)):
            await asyncio.sleep(delay)
        return response

    @asynccontextmanager
    async def client(self, **options):
        async with super().client(**options):
            self.headers = CIMultiDict(options['headers'])
            self.request_class = options.get('request_class')
            self.cookie_jar = lab.aiohttp.CookieJar()
            yield self

    def login_pair(self, poll=LOGIN_POLL):
        self.image_url, self.poll_url = LOGIN_QR, poll
        self.challenge.update(qr=self.image_url, lp=self.poll_url)

    def anonymous_start(self):
        self.login_pair()
        self.initial.update(code=70016, result='error', desc='登录验证失败', description='登录验证失败',
                            captchaUrl=None, child=0, miDemo=0, pwd=0, securityStatus=0, callback=LOGIN_CALLBACK,
                            location=LOGIN_PAGE + '?opaque=fixture%252F&state=' + MARKER)
        self.set_cookies = [f'{name}=; Path=/; Expires={PAST}; HttpOnly' for name in RESET_NAMES]
        self.approved.update(location=LOGIN_CALLBACK + '?ticket=fixture%2B%3D')
        # The STS host and the certificate host are siblings.
        self.cookie_scope = {'domain': '.api.io.mi.com', 'path': '/'}

    @asynccontextmanager
    async def request(self, method, url, **options):
        if str(url) in (self.image_url, self.poll_url):
            self.test.assertEqual(method, 'GET')
            self.check_request(url, options)
            if self.request_class:
                self.request_class.sent(method, lab.URL(url, encoded=True))
            if str(url) == self.poll_url and self.invalid == 'http':
                raise ConnectionRefusedError(MARKER)
            if str(url) == self.poll_url and self.invalid == 'timeout':
                raise TimeoutError(MARKER)
            yield await self.reply(url, Response(self.image if str(url) == self.image_url else self.approved))
            return
        if str(url) == lab.ACCOUNT + '/pass/serviceLogin':
            self.test.assertEqual(method, 'GET')
            self.test.assertEqual(options['params'], {'sid': 'miconnect', '_json': 'true'})
            self.test.assertTrue({'headers', 'cookies', 'auth', 'data', 'json'}.isdisjoint(options))
        if str(url) == lab.ACCOUNT + '/longPolling/loginUrl':
            self.test.assertEqual(method, 'GET')
            self.test.assertTrue(set(RESET_NAMES).isdisjoint(self.cookie_jar.filter_cookies(lab.URL(url))))
            params = {key: self.initial[key] for key in ('sid', 'qs', 'callback', 'serviceParam', '_sign')}
            self.test.assertEqual(options['params'], dict(params, _qrsize='400', _locale='zh_CN', _hasLogo='false'))
        async with super().request(method, url, **options) as response:
            if str(url) == lab.ACCOUNT + '/pass/serviceLogin':
                response.request_info = SimpleNamespace(headers=self.sent_headers)
                response.headers = CIMultiDict()
                for field in self.set_cookies:
                    response.headers.add('Set-Cookie', field)
                    response.cookies.load(field)
                if self.cookie_jar is not None:
                    self.cookie_jar.update_cookies_from_headers(self.set_cookies, lab.URL(url))
            yield await self.reply(url, response)

    @asynccontextmanager
    async def get(self, url, **options):
        self.check_request(url, options)
        self.test.assertEqual(str(url), self.expected_exchange or self.approved['location'])
        response = Response(status=self.status)
        if self.redirect:
            response.headers['Location'] = self.redirect
        if self.invalid != 'no_cookie':
            response.cookies['miconnect_serviceToken'] = MARKER
            response.cookies['miconnect_serviceToken'].update(self.cookie_scope)
        yield await self.reply(url, response)


class XiaomiLinkTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_poll_must_dispatch_before_display_and_keeps_the_session_cookie(self):
        http = lab.aiohttp
        poll = lab.URL(LOGIN_POLL, encoded=True)

        async def attempt(client, stage, *, deadline, **kwargs):
            client.cookie_jar.update_cookies_from_headers(
                ['deviceId=synthetic; Domain=.account.xiaomi.com; Path=/; Secure'],
                lab.URL(lab.ACCOUNT + '/pass/serviceLogin'))
            await stage(png(), 120, poll_url=poll)
            self.assertEqual(order, [])
            with patch.object(client.connector, 'connect', AsyncMock(return_value=MagicMock())):
                await lab._request(client, poll, beta=True)

        async def send(request, connection):
            self.assertEqual(request.url, poll)
            self.assertIn('deviceId=synthetic', request.headers['Cookie'])
            self.assertEqual(order, [])
            if fail:
                raise http.ClientOSError(MARKER)
            order.append('dispatched')
            return response

        async def start(connection):
            order.append('waiting')
            raise http.ServerDisconnectedError(MARKER)

        for fail in (True, False):
            order = []
            response = MagicMock()
            response.start = start
            with (self.subTest(fail=fail), patch.object(lab, '_sign_in', attempt),
                  patch.object(http.ClientRequest, 'send', send),
                  self.assertRaisesRegex(lab.IdentityError, '^https_failed$')):
                await link._link(lambda **event: order.append(event['event']))
            self.assertEqual(order, [] if fail else ['dispatched', 'qr', 'waiting'])

    async def test_beta_session_does_not_replay_get_after_disconnect(self):
        # Exercise aiohttp's own retry loop. Never resolve or connect to a host.
        http = lab.aiohttp

        async def sign_in(client, show_qr, *, beta, **kwargs):
            endpoint = lab.URL('https://offline.invalid/' + stage)
            with patch.object(client.connector, 'connect', AsyncMock(return_value=MagicMock())):
                if stage == 'sts':
                    await lab._exchange(client, endpoint, beta=beta)
                else:
                    await lab._request(client, endpoint, beta=beta)

        for stage in ('poll', 'sts'):
            for error in (http.ServerDisconnectedError, http.ClientOSError):
                response = MagicMock()
                response.start = AsyncMock(side_effect=error())
                with (self.subTest(stage=stage, error=error.__name__),
                      patch.object(lab, '_sign_in', sign_in),
                      patch.object(http.ClientRequest, 'send', AsyncMock(return_value=response)) as send):
                    with self.assertRaisesRegex(lab.IdentityError, '^https_failed$'):
                        await link._link(self.fail)
                    self.assertEqual((send.await_count, response.start.await_count), (1, 1))


class XiaomiLinkTests(unittest.TestCase):
    def setUp(self):
        self.server = BetaService(self)
        self.server.image = png()
        self.client = self.enterContext(patch.object(lab.aiohttp, 'ClientSession', side_effect=self.server.client))
        self.assertFalse(hasattr(lab, '_write'))
        self.assertFalse(hasattr(lab, '_register'))
        self.enterContext(patch('socket.getaddrinfo', side_effect=AssertionError))
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError))

    def run_command(self, request, *, ok=False):
        data = request if isinstance(request, bytes) else encode(request) + b'\n'
        start = len(self.server.requests)
        approvals = []
        write = link._emit

        def emit(*, event, **fields):
            if event == 'approved':
                approvals.append(len(self.server.requests) - start)
            write(event=event, **fields)

        with ExitStack() as stack:
            def pipe():
                read_fd, write_fd = os.pipe()
                return (stack.enter_context(os.fdopen(read_fd, 'rb')),
                        stack.enter_context(os.fdopen(write_fd, 'wb')))
            source, writer = pipe()
            reader, sink = pipe()
            writer.write(data)
            writer.close()
            stderr = stack.enter_context(redirect_stderr(io.StringIO()))
            stack.enter_context(patch.object(sys, 'stdin', source))
            stack.enter_context(patch.object(sys, 'stdout', sink))
            stack.enter_context(patch.object(link, '_emit', emit))
            result = link.main()
            sink.close()
            raw = reader.read()
            self.assertFalse(stderr.getvalue())
            self.assertEqual(result, 0 if ok else 1)
            self.assertTrue(raw.endswith(b'\n') and MARKER.encode() not in raw and b64(SECRET).encode() not in raw)
            events = [json.loads(line) for line in raw.splitlines()]
            names = [e['event'] for e in events]
            if ok:
                self.assertEqual(names, ['qr', 'approved', 'registered'] if request == LINK else ['valid'])
            else:
                count = len(self.server.requests) - start
                progress = ['qr'] if count >= 4 else []
                if count >= 5:
                    progress.append('approved')
                self.assertEqual(names, progress + ['failed'])
                self.assertEqual(set(events[-1]), {'event', 'reason'})
                self.assertIn(events[-1]['reason'], {'invalid', 'expired', 'denied', 'qrLoginFailed',
                                                     'network', 'timeout', 'unavailable'})
            # The validated poll is request four. Notify the host before STS.
            self.assertEqual(approvals, [4] if 'approved' in names else [])
            if 'approved' in names:
                self.assertEqual(set(events[1]), {'event'})
            if 'qr' in names:
                self.assertEqual(set(events[0]), {'event', 'png', 'seconds'})
                self.assertTrue(base64.b64decode(events[0]['png'], validate=True) == png())
                seconds = events[0]['seconds']
                ttl = min(180, self.server.challenge['timeout'])
                self.assertTrue(type(seconds) is int and 0 < seconds <= ttl)
                if self.server.delays:
                    self.assertEqual(seconds, math.ceil(ttl - self.server.delays[self.server.image_url]))
            return events

    def record(self):
        events = self.run_command(LINK, ok=True)
        self.assertLessEqual(events[0]['seconds'], 120)
        self.assertEqual(set(events[-1]), {'event', 'record'})
        data = base64.b64decode(events[-1]['record'], validate=True)
        self.assertTrue(len(data) <= 16384 and b'\n' not in data and b'\r' not in data)
        self.assertTrue(all(token not in data for token in
                            (MARKER.encode(), b64(SECRET).encode(), b'serviceToken', b64(png()).encode())))
        return link.validate_record(data)

    def check(self, data, *, ok=False):
        return self.run_command({'command': 'check', 'record': b64(data)}, ok=ok)[-1]

    def test_link_and_offline_check(self):
        record = self.record()
        self.assertEqual(set(record), {'version', 'userID', 'deviceID', 'deviceType', 'privateKey',
                                       'issuer', 'certificate', 'expiresAt'})
        self.assertEqual((record['version'], record['userID'], record['deviceType']), (1, '123', 14))
        self.assertRegex(record['deviceID'], r'^androp-mac-[a-f0-9]{32}$')
        self.assertTrue(record['privateKey'].startswith('-----BEGIN PRIVATE KEY-----'))
        self.assertEqual(self.client.call_count, 2)
        for call in self.client.call_args_list:
            self.assertIn('anDrop (com.takeruf.anDrop; Mac; Darwin)', call.kwargs['headers']['User-Agent'])
            self.assertFalse(call.kwargs['auto_decompress'])
        self.client.reset_mock()
        self.assertEqual(self.check(encode(record), ok=True), {'event': 'valid'})
        self.client.assert_not_called()

    def test_no_consent_no_network_and_strict_command_framing(self):
        for bad in ({}, {'command': 'link'}, dict(LINK, consent=False), dict(LINK, consent=1),
                    dict(LINK, consent='true'), dict(LINK, deviceType=4), dict(LINK, cookie=MARKER),
                    {'command': 'check', 'record': '!!'}, {'command': 'check', 'record': 'e30=\n'},
                    {'command': 'check', 'record': 'e30=', 'consent': True},
                    b'{"command":"link","consent":false,"consent":true}\n',
                    encode(LINK), encode(LINK) + b'\n{}\n', encode(LINK) + b'\n\n',
                    b'\xff\n', b'\xef\xbb\xbf{}\n', b'[]\n', b''):
            self.assertEqual(len(self.run_command(bad)), 1)
        self.client.assert_not_called()

    def test_bad_records_never_connect_or_return_fields(self):
        record = self.record()
        other = self.record()
        self.assertNotEqual(record['deviceID'], other['deviceID'])
        self.client.reset_mock()
        raw = encode(record)
        cases = [b'\xff', raw + b'\n', b'\xef\xbb\xbf' + raw, raw + b' ' * 16384,
                 b'{"version":1,' + raw[1:], raw.replace(b'{', b'{\r', 1), b'[]',
                 encode(dict(record, session=MARKER)), encode({k: v for k, v in record.items() if k != 'issuer'})]
        for key, bad in [('version', True), ('version', 1.0), ('version', 2), ('deviceType', 14.0), ('deviceType', 21),
                         ('deviceType', 4), ('userID', 123), ('userID', '0'), ('userID', '0123'),
                         ('userID', '999'), ('userID', '１２３'), ('deviceID', 'androp-mac-' + 'A'*32),
                         ('deviceID', other['deviceID']), ('privateKey', other['privateKey']),
                         ('privateKey', record['privateKey'] + '\n'), ('certificate', other['certificate']),
                         ('certificate', record['certificate'] * 2), ('issuer', MARKER),
                         ('expiresAt', record['expiresAt'] - 1), ('expiresAt', float(record['expiresAt']))]:
            cases.append(encode(dict(record, **{key: bad})))
        for case in cases:
            self.assertEqual(self.check(case)['reason'], 'invalid')
            with self.assertRaises(link.LinkError) as error:
                link.validate_record(case)
            self.assertEqual(str(error.exception), 'invalid')
            self.assertIsNone(error.exception.__context__)
        self.client.assert_not_called()

    def test_issuer_deadline_and_signature_are_checked_on_restore(self):
        record = self.record()
        self.client.reset_mock()
        now = datetime.now(timezone.utc)
        for start, end, valid_signer, expected in [(-60, 10, True, 'valid'), (-60, -10, True, 'expired'),
                                                    (1, 10, True, 'invalid'), (-60, 10, False, 'invalid')]:
            signer = self.server.issuer if valid_signer else ec.generate_private_key(ec.SECP256R1())
            cert = (x509.CertificateBuilder().subject_name(self.server.name).issuer_name(self.server.name)
                    .public_key(self.server.issuer.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(now + timedelta(minutes=start)).not_valid_after(now + timedelta(minutes=end))
                    .sign(signer, hashes.SHA256()))
            record.update(issuer=cert.public_bytes(serialization.Encoding.PEM).decode(),
                          expiresAt=int(cert.not_valid_after_utc.timestamp()))
            event = self.check(encode(record), ok=expected == 'valid')
            self.assertEqual(event.get('reason', event['event']), expected)
        self.client.assert_not_called()

    def test_service_denial_and_failure_are_terminal_and_redacted(self):
        @asynccontextmanager
        async def refused(*args, **kwargs):
            yield Response(status=403)
        with patch.object(self.server, 'request', refused):
            self.assertEqual(self.run_command(LINK)[-1]['reason'], 'denied')
        for cause, expected in [('http', 'network'), ('no_cookie', 'invalid'), ('expired', 'expired'),
                                ('signature', 'invalid'), ('key', 'invalid'), ('subject', 'invalid'),
                                ('corrupt', 'invalid')]:
            self.server.invalid = cause
            self.assertEqual(self.run_command(LINK)[-1]['reason'], expected)
        self.server.invalid = None
        for obj in (self.server.initial, self.server.challenge, self.server.approved):
            self.server.requests.clear()
            with patch.dict(obj, code=1):
                self.assertEqual(self.run_command(LINK)[-1]['reason'], 'denied')
            self.assertFalse(any(lab.SERVICE in url for url in self.server.requests))
        for uid in ('0', '0123', '１２３', True, -1):
            self.server.requests.clear()
            with patch.dict(self.server.approved, userId=uid):
                self.run_command(LINK)
            self.assertFalse(any(url.startswith(lab.IDM) for url in self.server.requests))

    def test_generic_cookie_and_redirect_cannot_register(self):
        @asynccontextmanager
        async def generic(url, **options):
            self.server.check_request(url, options)
            result = Response()
            result.cookies['serviceToken'] = MARKER
            if scope:
                result.cookies['miconnect_serviceToken'] = MARKER
                result.cookies['miconnect_serviceToken'].update(scope)
            yield result
        with patch.object(self.server, 'get', generic):
            for scope in ({}, {'max-age': '0'}, {'path': '/other'}, {'domain': 'invalid.invalid'}):
                self.assertEqual(self.run_command(LINK)[-1]['reason'], 'invalid')
        self.server.redirect = '/finish'
        self.assertEqual(self.run_command(LINK)[-1]['reason'], 'invalid')
        self.assertFalse(any(lab.SERVICE in url or url.endswith('/finish') for url in self.server.requests))

    def test_signed_sts_can_issue_a_host_scoped_service_token(self):
        self.server.anonymous_start()

        @asynccontextmanager
        async def sts_cookie(url, **options):
            self.server.check_request(url, options)
            result = Response()
            result.cookies['serviceToken'] = MARKER
            result.cookies['serviceToken'].update(scope)
            yield result

        sts_scope = {'domain': 'sts-idm.api.io.mi.com', 'path': '/'}
        with patch.object(self.server, 'get', sts_cookie):
            for scope in ({**sts_scope, 'max-age': '0'}, {'max-age': '0'}, {**sts_scope, 'path': '/other'},
                          {**sts_scope, 'domain': '.api.io.mi.com'}, {**sts_scope, 'domain': 'invalid.invalid'}):
                with self.subTest(scope=scope):
                    self.assert_stops_at(5)
            # An omitted Domain or a leading dot resolves to the same host.
            for scope in (sts_scope, {'path': '/'}, {}, {**sts_scope, 'domain': '.sts-idm.api.io.mi.com'}):
                with self.subTest(scope=scope):
                    self.server.requests.clear()
                    self.record()
                    self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS)

    def test_server_selected_urls_and_deadline_seconds(self):
        for path, image_path, poll_leaf, seconds in [('/sts', '/qr', 'poll', 20),
                                                    ('/app/sts', '/longPolling/qr', 'lp', 600)]:
            self.server.image_url = lab.ACCOUNT + image_path + '?ticket=a%2B'
            self.server.poll_url = lab.ACCOUNT + '/longPolling/' + poll_leaf + '?ticket=b%3D'
            callback = lab.IDM + path + '?sid=miconnect&state=s%2B'
            self.server.initial.update(code=0, callback=callback, qs='', serviceParam='')
            self.server.approved.update(location=callback + '&ticket=a%2Fb%3D')
            self.server.challenge.update(timeout=seconds, qr=self.server.image_url, lp=self.server.poll_url)
            self.server.requests.clear()
            event = self.run_command(LINK, ok=True)[0]
            self.assertIn(event['seconds'], range(min(180, seconds) - 2, min(180, seconds) + 1))
            self.assertEqual(self.server.requests[:5], [
                lab.ACCOUNT + '/pass/serviceLogin', lab.ACCOUNT + '/longPolling/loginUrl',
                self.server.image_url, self.server.poll_url, self.server.approved['location']])

    def test_anonymous_prompt_only_starts_qr_and_never_fetches_login_page(self):
        self.server.anonymous_start()
        self.record()
        self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS)

    def test_qr_70036_is_distinct_and_terminal_only_during_sign_in(self):
        self.server.anonymous_start()
        error = dict(code=70036, desc=MARKER)
        for stage, count in ((self.server.challenge, 2), (self.server.approved, 4)):
            with patch.dict(stage, error, clear=True):
                self.assert_anonymous_failure(count, 'qrLoginFailed')
        for endpoint, count in ((ISSUER, 6), (LEAF, 7)):
            with self.certificate_reply(endpoint, lambda raw: Response(error)):
                self.assert_anonymous_failure(count, 'invalid')

    def test_sts_signature_preserves_opaque_ticket_and_exact_nonce(self):
        self.server.anonymous_start()
        for nonce, signature in ((9223372036854775807, '5SbjaoeZwbT03NdTfr0a16Cpov8%3D'),
                                 ('-9223372036854775808', 'FcZA%2FjolL%2BDR0K47wBAOVkm6z1M%3D')):
            self.server.requests.clear()
            self.server.approved['nonce'] = nonce
            self.server.expected_exchange = ANONYMOUS_REQUESTS[4] + '&clientSign=' + signature
            self.record()
            self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS[:4] +
                             [self.server.expected_exchange, ISSUER, LEAF])

    def test_invalid_or_ambiguous_sts_challenge_stops_before_approval(self):
        self.server.anonymous_start()
        for nonce in (None, True, 1.5, '0003', '1.0', '1 ', '1&sid=other', 1 << 63, -(1 << 63) - 1):
            with self.subTest(nonce=nonce), patch.dict(self.server.approved, nonce=nonce):
                self.assert_anonymous_failure(4, 'invalid')
        for key in ('clientSign', 'ClientSign'):
            with patch.dict(self.server.approved, nonce=1, location=ANONYMOUS_REQUESTS[4] + '&' + key + '=x'):
                self.assert_anonymous_failure(4, 'invalid')
        for status in (16, False, '0'):
            with patch.dict(self.server.approved, securityStatus=status):
                self.assert_anonymous_failure(4, 'denied')

    def assert_anonymous_failure(self, count, reason):
        self.server.requests.clear()
        self.assertEqual(self.run_command(LINK)[-1]['reason'], reason)
        self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS[:count])

    def timed_link(self, ttl, poll, *, image=.01, sts=0, issuer=0, leaf=0, timeout_at=None):
        self.server.anonymous_start()
        self.server.challenge['timeout'] = ttl
        self.server.delays = {LOGIN_QR: image, LOGIN_POLL: poll, self.server.approved['location']: sts,
                              ISSUER: issuer, LEAF: leaf}
        selector = TimerSelector()
        loop = asyncio.SelectorEventLoop(selector)
        loop.time = lambda: selector.now
        with (patch.object(asyncio, 'run', partial(asyncio.run, loop_factory=lambda: loop)),
              patch.object(lab, 'time', SimpleNamespace(time=loop.time))):
            if timeout_at is None:
                self.server.requests.clear()
                self.record()
                self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS)
            else:
                self.assert_anonymous_failure(timeout_at, 'timeout')
        return selector.now

    def test_timely_approval_allows_exchange_and_issuance_past_qr_deadline(self):
        # The old display timer cut the first case short at one second.
        for ttl, poll, sts, leaf in ((2, .5, 0, .7), (2, .5, 0, 1.6), (2, .5, 1.6, 0),
                                    (2, 1.98, 0, .7), (120, 118.4, 0, 2)):
            with self.subTest(ttl=ttl, poll=poll, sts=sts, leaf=leaf):
                elapsed = self.timed_link(ttl, poll, sts=sts, leaf=leaf)
                self.assertAlmostEqual(elapsed, .01 + poll + sts + leaf)

    def test_late_poll_never_promotes_or_exchanges_even_with_valid_reply(self):
        # Image fetch counts against the server TTL. A long TTL is capped at 180s.
        for ttl, image, poll in ((2, .01, 2.2), (3, 1.25, 1.75), (2, .25, 1.8), (600, .01, 181)):
            with self.subTest(ttl=ttl, image=image, poll=poll):
                elapsed = self.timed_link(ttl, poll, image=image, timeout_at=4)
                self.assertAlmostEqual(elapsed, min(ttl, 180))

    def test_poll_cannot_promote_after_sleep_or_pending_cancellation(self):
        self.server.anonymous_start()

        async def interrupted(url, response):
            nonlocal wall
            if str(url) == LOGIN_POLL:
                # Return a valid reply without yielding to the timer or cancellation.
                if cancel:
                    asyncio.current_task().cancel()
                else:
                    wall += self.server.challenge['timeout']
            return response

        for cancel in (False, True):
            wall = 0
            with (self.subTest(cancel=cancel), patch.object(self.server, 'reply', interrupted),
                  patch.object(lab, 'time', SimpleNamespace(time=lambda: wall))):
                if not cancel:
                    self.assert_anonymous_failure(4, 'timeout')
                    continue
                self.server.requests.clear()
                events = []
                with self.assertRaises(asyncio.CancelledError):
                    asyncio.run(link._link(lambda **frame: events.append(frame['event'])))
                self.assertEqual(events, ['qr'])
                self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS[:4])

    def test_exchange_and_issuance_share_one_deadline_without_retry(self):
        # The mock transport has no per-request timer. Exercise the outer bound.
        for sts, issuer, leaf, count in ((91, 0, 0, 5), (15, 20, 56, 7)):
            with self.subTest(count=count):
                elapsed = self.timed_link(120, 10, sts=sts, issuer=issuer, leaf=leaf, timeout_at=count)
                self.assertAlmostEqual(elapsed, .01 + 10 + 90)

    def test_deadline_wins_over_late_denial_or_malformed_response(self):
        self.server.anonymous_start()
        self.server.challenge['timeout'] = 2

        async def reply(url, response):
            nonlocal wall
            if len(self.server.requests) == count:
                wall += 240 if count <= 2 else 2 if count <= 4 else 90
                return replacement
            return response

        for count, replacement in ((1, Response(status=403)), (2, Response(b'{')),
                                   (3, Response(b'bad')), (4, Response(dict(code=0, approved=False))),
                                   (4, Response(dict(self.server.approved, userId=0))), (4, Response(b'{')),
                                   (5, Response(status=403)), (5, Response(status=503)),
                                   (6, Response(dict(code=0))), (7, Response(b'bad'))):
            wall = 0
            with (self.subTest(count=count, status=replacement.status),
                  patch.object(self.server, 'reply', reply),
                  patch.object(lab, 'time', SimpleNamespace(time=lambda: wall))):
                self.assert_anonymous_failure(count, 'timeout')

    def test_pending_cancel_stops_before_next_request_or_qr(self):
        self.server.anonymous_start()

        async def reply(url, response):
            if len(self.server.requests) == count:
                asyncio.current_task().cancel()
            return response

        for count in range(1, 8):
            events = []
            self.server.requests.clear()
            with (self.subTest(count=count), patch.object(self.server, 'reply', reply),
                  self.assertRaises(asyncio.CancelledError)):
                asyncio.run(link._link(lambda **frame: events.append(frame['event'])))
            self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS[:count])
            self.assertEqual(events, [] if count <= 3 else ['qr'] if count == 4 else ['qr', 'approved'])

    def test_qr_validation_cannot_publish_after_expiry_or_cancel(self):
        self.server.anonymous_start()
        check_png = link._check_png

        def interrupted(image):
            nonlocal wall
            check_png(image)
            if cancel:
                asyncio.current_task().cancel()
            else:
                wall += self.server.challenge['timeout']

        for cancel in (False, True):
            wall = 0
            events = []
            self.server.requests.clear()
            with (self.subTest(cancel=cancel), patch.object(link, '_check_png', interrupted),
                  patch.object(lab, 'time', SimpleNamespace(time=lambda: wall)),
                  self.assertRaises(asyncio.CancelledError if cancel else TimeoutError)):
                asyncio.run(link._link(lambda **frame: events.append(frame['event'])))
            self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS[:3])
            self.assertFalse(events)

    def test_registration_deadline_includes_synchronous_record_validation(self):
        self.server.anonymous_start()
        validate = link.validate_record
        wall = 0

        def slow_validation(data):
            nonlocal wall
            record = validate(data)
            wall += 90
            return record

        with (patch.object(link, 'validate_record', slow_validation),
              patch.object(lab, 'time', SimpleNamespace(time=lambda: wall))):
            self.assert_anonymous_failure(7, 'timeout')

    def test_refusal_and_additional_verification_never_emit_approval(self):
        self.server.anonymous_start()
        for changes in (dict(approved=False), dict(verifyUrl=MARKER)):
            with self.subTest(field=next(iter(changes))), patch.dict(self.server.approved, changes):
                self.assert_anonymous_failure(4, 'denied')

    def test_sts_failures_stop_before_issuance_and_preserve_reason(self):
        self.server.anonymous_start()
        for status, reason in ((401, 'denied'), (403, 'denied'), (429, 'network'), (503, 'network'),
                               (302, 'invalid'), (200, 'invalid')):
            with self.subTest(status=status):
                self.server.status = status
                self.server.redirect = '/finish' if status == 302 else None
                self.server.invalid = None if status == 302 else 'no_cookie'
                self.assert_anonymous_failure(5, reason)

    def certificate_reply(self, endpoint, transform):
        issue = self.server.issue

        def changed(url, options):
            response = issue(url, options)
            return transform(response.raw) if url == endpoint else response

        return patch.object(self.server, 'issue', changed)

    def test_plain_issuer_json_accepts_leading_json_whitespace(self):
        self.server.anonymous_start()
        for prefix in (b' ', b'\n', b'\t\r\n '):
            with self.subTest(prefix=prefix), self.certificate_reply(ISSUER, lambda raw: Response(prefix + raw)):
                self.server.requests.clear()
                self.record()
                self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS)

    def test_invalid_issuer_result_stops_before_device_certificate(self):
        self.server.anonymous_start()
        for fields in ({}, {'result': None}, {'result': []}, {'result': 0}, {'result': 'bad'},
                       {'result': {}}, {'result': {'cert': None}}, {'result': {'cert': []}}):
            with (self.subTest(fields=fields),
                  self.certificate_reply(ISSUER, lambda raw: Response(dict(code=0, **fields)))):
                self.assert_anonymous_failure(6, 'invalid')

    def test_unknown_certificate_code_is_not_a_confirmed_denial(self):
        self.server.anonymous_start()
        for endpoint, count in ((ISSUER, 6), (LEAF, 7)):
            for response, reason in ((Response(dict(code=987654321)), 'invalid'),
                                     (Response(dict(code=False)), 'invalid'), (Response(status=403), 'denied')):
                with (self.subTest(count=count, status=response.status),
                      self.certificate_reply(endpoint, lambda raw: response)):
                    self.assert_anonymous_failure(count, reason)

    def test_certificate_framing_and_authenticated_response_remain_strict(self):
        self.server.anonymous_start()
        for name, endpoint, transform, reason in (
                ('issuer unavailable', ISSUER, lambda raw: Response(status=503), 'network'),
                ('non-JSON whitespace', ISSUER, lambda raw: Response(b'\v' + raw), 'invalid'),
                ('duplicate key', ISSUER, lambda raw: Response(b' {"code":0,' + raw[1:]), 'invalid'),
                ('padded ciphertext', LEAF, lambda raw: Response(b' ' + raw), 'invalid')):
            with self.subTest(name=name), self.certificate_reply(endpoint, transform):
                self.assert_anonymous_failure(6 if endpoint == ISSUER else 7, reason)
        self.server.invalid = 'corrupt'
        self.assert_anonymous_failure(7, 'invalid')

    def test_idm_accepts_login_pair_only_in_beta(self):
        async def lab_sign_in():
            async with self.server.client(headers=lab._HEADERS, trust_env=False) as client:
                with self.assertRaisesRegex(lab.IdentityError, '^unapproved_endpoint$'):
                    await lab._sign_in(client, show)

        for label in ('sgp', 'c3', 'ak'):
            with self.subTest(label=label):
                poll = LOGIN_POLL.replace('sgp.', label + '.')
                self.server.login_pair(poll)
                self.server.requests.clear()
                self.record()
                self.assertEqual(self.server.requests[2:5], [LOGIN_QR, poll, self.server.approved['location']])

                show = AsyncMock()
                self.server.requests.clear()
                asyncio.run(lab_sign_in())
                show.assert_not_awaited()
                self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS[:2])

    def test_regional_login_poll_uses_only_the_server_selected_url(self):
        self.server.anonymous_start()
        for label in ('c3', 'ak'):
            poll = LOGIN_POLL.replace('sgp.', label + '.')
            self.server.login_pair(poll)
            with self.subTest(label=label):
                self.server.requests.clear()
                self.run_command(LINK, ok=True)
                expected = ANONYMOUS_REQUESTS.copy()
                expected[3] = poll
                self.assertEqual(self.server.requests, expected)

    def test_regional_poll_failure_never_retries_another_host(self):
        self.server.anonymous_start()
        for label in ('c3', 'ak'):
            poll = LOGIN_POLL.replace('sgp.', label + '.')
            self.server.login_pair(poll)
            for failure, reason in (('denied', 'denied'), ('timeout', 'timeout'), ('redirect', 'invalid')):
                async def reply(url, response):
                    if str(url) == poll:
                        if failure == 'timeout':
                            raise TimeoutError
                        if failure == 'denied':
                            return Response(status=403)
                        response.headers['Location'] = LOGIN_POLL
                    return response

                with self.subTest(label=label, failure=failure), patch.object(self.server, 'reply', reply):
                    self.server.requests.clear()
                    self.assertEqual(self.run_command(LINK)[-1]['reason'], reason)
                    self.assertEqual(self.server.requests, ANONYMOUS_REQUESTS[:3] + [poll])

    def test_regional_poll_rejects_wrong_role_authority_path_or_query(self):
        old_qr = self.server.image_url
        self.server.anonymous_start()
        for label in ('c3', 'ak'):
            poll = LOGIN_POLL.replace('sgp.', label + '.')
            for bad in (poll.replace('https:', 'http:'), poll.replace('://', '://user@'),
                        poll.replace('.com/', '.com:443/'), poll.replace('.com/', '.com.invalid/'),
                        poll.replace('://', '://other.'), poll.replace('/lp/s?', '/longPolling/login?'),
                        poll.partition('?')[0], poll + '&ticket=duplicate', poll + '#fragment'):
                with self.subTest(bad=bad), patch.dict(self.server.challenge, lp=bad):
                    self.assert_stops_at(2)
            with self.subTest(label=label), patch.dict(self.server.challenge, qr=old_qr, lp=poll):
                self.assert_stops_at(2)

    def test_login_routes_cannot_mix_or_swap_before_qr_fetch(self):
        old_qr, old_poll = self.server.image_url, self.server.poll_url
        same_host_poll = LOGIN_POLL.replace('sgp.lp.', '')
        remote_old_poll = old_poll.replace('account.', 'sgp.lp.account.')
        remote_qr = LOGIN_QR.replace('account.', 'sgp.lp.account.')
        for anonymous in (False, True):
            if anonymous:
                self.server.anonymous_start()
                with patch.dict(self.server.challenge, qr=old_qr, lp=old_poll):
                    self.assert_stops_at(2)
            for qr, lp in ((LOGIN_QR, old_poll), (old_qr, LOGIN_POLL), (LOGIN_POLL, LOGIN_QR),
                           (LOGIN_QR, same_host_poll), (old_qr, same_host_poll),
                           (LOGIN_QR, remote_old_poll), (old_qr, remote_old_poll),
                           (same_host_poll, remote_qr), (remote_qr, same_host_poll)):
                with (self.subTest(anonymous=anonymous, qr=qr, lp=lp),
                      patch.dict(self.server.challenge, qr=qr, lp=lp)):
                    self.assert_stops_at(2)

    def test_login_pair_requires_exact_https_hosts_paths_and_nonempty_queries(self):
        self.server.login_pair()
        for anonymous in (False, True):
            if anonymous:
                self.server.anonymous_start()
            for field, url, wrong_host in (
                    ('qr', LOGIN_QR, LOGIN_QR.replace('account.', 'sgp.lp.account.')),
                    ('lp', LOGIN_POLL, LOGIN_POLL.replace('sgp.', 'eu.'))):
                path = url.partition('?')[0]
                for bad in (path, path + '?', path + '?x=1&x=2', path + '?sid=other', path + '?x=%0a',
                            url.replace('https:', 'http:'), url.replace('://', '://other.'),
                            url.replace('.com/', '.com.invalid/'), url.replace('.com/', '.com:443/'),
                            url.replace('.com/', '.com/x/../'), url.replace('?', '/?'), wrong_host):
                    with (self.subTest(anonymous=anonymous, field=field, bad=bad),
                          patch.dict(self.server.challenge, {field: bad})):
                        self.assert_stops_at(2)

    def test_lab_does_not_use_beta_login_origin(self):
        self.server.anonymous_start()
        show = AsyncMock()
        with self.assertRaisesRegex(lab.IdentityError, '^unapproved_endpoint$'):
            asyncio.run(lab._sign_in(self.server, show))
        show.assert_not_awaited()
        self.assertEqual(self.server.requests, [lab.ACCOUNT + '/pass/serviceLogin'])

    def assert_stops_at(self, count):
        self.server.requests.clear()
        events = self.run_command(LINK)
        if count == 5:
            self.assertEqual(events[-1]['reason'], 'invalid')
        else:
            self.assertIn(events[-1]['reason'], {'invalid', 'denied'})
        self.assertEqual(len(self.server.requests), count)
        self.assertFalse(any(url.startswith(LOGIN_PAGE) or lab.SERVICE in url for url in self.server.requests))

    def test_anonymous_prompt_requires_exact_shape_and_no_other_action(self):
        self.server.anonymous_start()
        initial = self.server.initial
        for key in tuple(initial):
            with self.subTest(missing=key), patch.dict(initial):
                del initial[key]
                self.assert_stops_at(1)
        for key in ('child', 'miDemo', 'pwd', 'securityStatus'):
            for value in (1, -1, 0.0, False, '0', None):
                with self.subTest(key=key, value=value), patch.dict(initial, {key: value}):
                    self.assert_stops_at(1)
        for key, values in (
                ('code', [0, True, 70016.0, '70016', 70017]), ('result', ['ok', None]), ('sid', ['other']),
                ('qs', [None, 3]), ('serviceParam', [False, {}]), ('_sign', [None, '', '  ', 123]),
                ('success', [True, False, None]), ('error', [MARKER, False]), ('denied', [True, False]),
                ('notificationUrl', [MARKER, False, None]), ('captchaUrl', [MARKER, '']), ('verifyUrl', [MARKER]),
                ('unknown', [None]), ('desc', ['请先登录', '登录被拒绝', '请使用密码登录', '登录需要验证', '', 1]),
                ('description', ['Login required', '登录验证失败 ', 'Login denied', 'Incorrect username or password']),
                ('message', ['拒绝', 'access denied', 'ログインを拒否しました']), ('msg', ['captcha required']),
                ('callback', [lab.IDM + '/sts', LOGIN_CALLBACK + '?sid=miconnect', LOGIN_CALLBACK + '/',
                              LOGIN_CALLBACK.removesuffix('/sts') + '/app/sts', LOGIN_CALLBACK + '#fragment']),
                ('location', [None, LOGIN_PAGE, LOGIN_PAGE + '?', ' ' + initial['location'],
                              lab.IDM + '/sts?x=1', LOGIN_PAGE + '/?x=1', LOGIN_PAGE + '?x=1#fragment',
                              LOGIN_PAGE + '%2F?x=1', initial['location'].replace('/fe/', '/x/../fe/'),
                              initial['location'].replace('https:', 'http:'),
                              initial['location'].replace('.com/', '.com:443/'),
                              initial['location'].replace('.com/', '.com.invalid/'),
                              initial['location'].replace('://', '://user@')])):
            for value in values:
                with self.subTest(key=key, value=value), patch.dict(initial, {key: value}):
                    self.assert_stops_at(1)

    def test_only_a_fresh_anonymous_get_can_start_qr(self):
        self.server.anonymous_start()
        for header in ('cookie', 'AUTHORIZATION'):
            with self.subTest(header=header), patch.dict(self.server.sent_headers, {header: MARKER}):
                self.assert_stops_at(1)

        async def reused_session():
            async with self.server.client(headers=link._HEADERS, trust_env=False) as client:
                client.cookie_jar.update_cookies({'userId': MARKER}, lab.URL(lab.ACCOUNT))
                with self.assertRaisesRegex(lab.IdentityError, '^not_approved$'):
                    await lab._sign_in(client, AsyncMock(), beta=True)
        self.server.requests.clear()
        asyncio.run(reused_session())
        self.assertFalse(self.server.requests)

    def test_anonymous_login_requires_all_four_cookie_deletions(self):
        self.server.anonymous_start()
        resets = self.server.set_cookies
        for i, name in enumerate(RESET_NAMES):
            others = resets[:i] + resets[i + 1:]
            for fields in (others, others + [f'{name}={MARKER}'], others + [f'{name}=; Path=/'],
                           [f'{name}={MARKER}; Path=/longPolling'] + resets,
                           resets + [f'{name}={MARKER}; Max-Age=60']):
                with self.subTest(name=name), patch.object(self.server, 'set_cookies', fields):
                    self.assert_stops_at(1)
        for extra in ('ssecurity', 'miconnect_serviceToken', 'approved'):
            with patch.object(self.server, 'set_cookies', resets + [f'{extra}=; Max-Age=0']):
                self.assert_stops_at(1)
        with patch.object(self.server, 'set_cookies', []):
            self.assert_stops_at(1)

    def test_explicit_deletion_takes_precedence_over_expires(self):
        self.server.anonymous_start()
        for expiry in ('Max-Age=0', 'max-age=-1', f'Expires={FUTURE}; MAX-AGE=0',
                       'Expires=Thu, 01-Jan-1970 00:00:01 GMT'):
            self.server.set_cookies = [f'{name}=deleted; {expiry}; Path=/' for name in RESET_NAMES]
            with self.subTest(expiry=expiry):
                self.record()

    def test_live_or_ambiguous_cookie_expiry_never_starts_qr(self):
        self.server.anonymous_start()
        for expiry in (f'Expires={FUTURE}', 'Expires=invalid', 'Expires=Thu, 01 Jan 1970 00:00:00',
                       f'Expires={PAST} extra', 'Expires=Thu, 31 Feb 1970 00:00:00 GMT',
                       'Expires=Wed, 01 Jan 1970 00:00:00 GMT', f'Expires={PAST}; Expires={FUTURE}',
                       f'Expires={FUTURE}; Expires={PAST}', 'Max-Age=60; Max-Age=0',
                       'Max-Age=0; Max-Age=60', 'Max-Age=+0', 'Max-Age=0.0',
                       f'Expires={PAST}; Secure Max-Age=60', 'Max-Age=0; Path=/ Max-Age=1',
                       f'Expires={PAST}; Max-Age=', f'Expires={PAST}; Max-Age=bad',
                       f'Expires={PAST}; Max-Age=1', f'Max-Age=1; Expires={PAST}'):
            self.server.set_cookies[0] = f'userId={MARKER}; {expiry}'
            with self.subTest(expiry=expiry):
                self.assert_stops_at(1)
        self.server.set_cookies[0] = 'userId="value; Max-Age=0; ignored"'
        self.assert_stops_at(1)

    def test_expiry_must_predate_the_request(self):
        self.server.anonymous_start()
        with patch.object(lab, 'datetime') as clock:
            clock.now.return_value = datetime(1970, 1, 1, tzinfo=timezone.utc)
            self.assert_stops_at(1)

    def test_anonymous_response_requires_http_ok(self):
        self.server.anonymous_start()
        original = self.server.request

        @asynccontextmanager
        async def other_status(*args, **kwargs):
            async with original(*args, **kwargs) as response:
                response.status = status
                yield response

        with patch.object(self.server, 'request', other_status):
            for status in (201, 301, 302, 401, 403, 500):
                self.server.requests.clear()
                self.assertEqual(self.run_command(LINK),
                                 [dict(event='failed', reason='denied' if status in (401, 403) else 'network')])
                self.assertEqual(self.server.requests, [lab.ACCOUNT + '/pass/serviceLogin'])

    def test_cookie_deletions_are_not_allowed_on_other_responses(self):
        self.server.set_cookies = [f'{name}=; Max-Age=0' for name in RESET_NAMES]
        self.assert_stops_at(1)
        self.server.anonymous_start()
        original = self.server.request

        @asynccontextmanager
        async def later(*args, **kwargs):
            async with original(*args, **kwargs) as response:
                if len(self.server.requests) == count:
                    for field in self.server.set_cookies:
                        response.cookies.load(field)
                yield response

        with patch.object(self.server, 'request', later):
            for count in (2, 3):
                self.assert_stops_at(count)

    def test_anonymous_prompt_never_authorizes_a_later_stage(self):
        self.server.anonymous_start()
        for obj, count in ((self.server.challenge, 2), (self.server.approved, 4)):
            for changes in (self.server.initial, dict(code=70016), dict(code=False), dict(code='0'),
                            dict(result='error'), dict(denied=True), dict(success=False), dict(approved=False),
                            dict(notificationUrl=MARKER), dict(captchaUrl=MARKER), dict(verifyUrl=MARKER),
                            dict(verificationUrl=MARKER)):
                with patch.dict(obj, changes):
                    self.assert_stops_at(count)
            with patch.dict(obj):
                del obj['code']
                self.assert_stops_at(count)
        for field in ('userId', 'ssecurity', 'location'):
            with patch.dict(self.server.approved):
                del self.server.approved[field]
                self.assert_stops_at(4)

    def test_approval_material_before_display_stops_both_flows(self):
        for anonymous in (False, True):
            if anonymous:
                self.server.anonymous_start()
            for obj, count in ((self.server.initial, 1), (self.server.challenge, 2)):
                with patch.dict(obj, approved=True):
                    self.assert_stops_at(count)
                for field in ('ssecurity', 'userId', 'cUserId', 'serviceToken', 'miconnect_serviceToken', 'passToken'):
                    for value in (MARKER, None):
                        with self.subTest(anonymous=anonymous, count=count, field=field), patch.dict(obj, {field: value}):
                            self.assert_stops_at(count)
            with patch.dict(self.server.challenge, location=self.server.approved['location']):
                self.assert_stops_at(2)

    def test_no_redirect_or_approval_cookie_before_display(self):
        self.server.anonymous_start()
        original = self.server.request

        @asynccontextmanager
        async def mixed(*args, **kwargs):
            async with original(*args, **kwargs) as response:
                if len(self.server.requests) == count:
                    if redirect:
                        response.headers['Location'] = LOGIN_PAGE
                    else:
                        response.cookies['miconnect_serviceToken'] = MARKER
                yield response

        with patch.object(self.server, 'request', mixed):
            for redirect in (False, True):
                for count in ((1, 2, 3, 4) if redirect else (1, 2, 3)):
                    self.assert_stops_at(count)

    def test_callback_hosts_cannot_mix_and_cookie_must_cover_idm(self):
        with patch.dict(self.server.approved, location=LOGIN_CALLBACK + '?ticket=fixture'):
            self.assert_stops_at(4)
        with patch.dict(self.server.initial, callback=LOGIN_CALLBACK):
            self.assert_stops_at(1)
        self.server.anonymous_start()
        for exchange in (lab.IDM + '/sts', LOGIN_CALLBACK.removesuffix('/sts') + '/app/sts',
                         LOGIN_CALLBACK + '?sid=other', LOGIN_CALLBACK + '?ticket=a&ticket=b',
                         LOGIN_CALLBACK.replace('.com/', '.com.invalid/'), LOGIN_PAGE):
            with patch.dict(self.server.approved, location=exchange):
                self.assert_stops_at(4)
        for scope in ({}, {'domain': 'sts-idm.api.io.mi.com'}, {'domain': '.api.io.mi.com', 'path': '/sts'}):
            with patch.dict(self.server.cookie_scope, scope, clear=True):
                self.assert_stops_at(5)
        self.server.redirect = lab.IDM + '/sts'
        self.assert_stops_at(5)

    def test_login_challenge_cannot_substitute_for_approval(self):
        for stage, count in [(self.server.initial, 1), (self.server.challenge, 2), (self.server.approved, 4)]:
            for changes in (dict(code=False), dict(code='0'), dict(code=-1), dict(result='error'),
                            dict(success=False), dict(error=MARKER), dict(denied=True), dict(sid='other'),
                            dict(notificationUrl=MARKER), dict(captchaUrl=MARKER)):
                self.server.requests.clear()
                with patch.dict(stage, changes):
                    self.assertEqual(self.run_command(LINK)[-1]['reason'], 'denied')
                self.assertEqual(len(self.server.requests), count)
        for changes in (dict(_sign=''), dict(_sign='  '), dict(userId=123), dict(location=lab.IDM + '/sts')):
            self.server.requests.clear()
            with patch.dict(self.server.initial, changes):
                self.run_command(LINK)
            self.assertEqual(len(self.server.requests), 1)
        for stage in (self.server.challenge, self.server.approved):
            self.server.requests.clear()
            with patch.dict(stage):
                del stage['code']
                self.assertEqual(self.run_command(LINK)[-1]['reason'], 'denied')
            self.assertFalse(any(url.startswith(lab.IDM) for url in self.server.requests))

    def test_poll_failure_or_incomplete_approval_cannot_reach_idm(self):
        for changes in (dict(cUserId='bad;value'), dict(ssecurity=''), dict(userId=None), dict(location=None)):
            self.server.requests.clear()
            with patch.dict(self.server.approved, changes):
                self.run_command(LINK)
            self.assertEqual(len(self.server.requests), 4)
        for cause, reason in [('http', 'network'), ('timeout', 'timeout')]:
            self.server.requests.clear()
            self.server.invalid = cause
            self.assertEqual(self.run_command(LINK)[-1]['reason'], reason)
            self.assertEqual(len(self.server.requests), 4)

    def test_reject_ambiguous_urls_and_wrong_purpose_before_fetch(self):
        for obj, field, origin, path, count in [
                (self.server.initial, 'callback', lab.IDM, '/sts', 1),
                (self.server.challenge, 'qr', lab.ACCOUNT, '/longPolling/qr', 2),
                (self.server.challenge, 'lp', lab.ACCOUNT, '/longPolling/login', 2),
                (self.server.approved, 'location', lab.IDM, '/sts', 4)]:
            absolute = origin + path
            for bad in (path, '/' + absolute, absolute[6:], origin + ':443' + path,
                        origin + ':8443' + path, absolute.replace('://', '://user:pw@'),
                        origin + '.invalid' + path, origin + '/.' + path, origin + '/x/..' + path,
                        origin + '/' + path, origin + '/%2e%2e' + path, absolute + '%2f',
                        absolute + '#', absolute + ';x', absolute + '\\x', absolute + '\n',
                        absolute + '?x=%', absolute + '?x=%0d', absolute + '?x=%250a',
                        absolute + '?sid=other', absolute + '?x=1&x=2',
                        origin + '/longPolling/loginUrl', origin + '/longPolling/other',
                        origin + '/app' + lab.SERVICE + '/lv2Cert'):
                self.server.requests.clear()
                with patch.dict(obj, {field: bad}):
                    self.run_command(LINK)
                self.assertEqual(len(self.server.requests), count)
        for field, swapped in [('qr', self.server.poll_url), ('lp', self.server.image_url)]:
            self.server.requests.clear()
            with patch.dict(self.server.challenge, {field: swapped}):
                self.run_command(LINK)
            self.assertEqual(len(self.server.requests), 2)

    def test_callback_binding_and_no_redirect_even_with_specific_cookie(self):
        self.server.initial['callback'] = lab.IDM + '/sts?state=one'
        for tail in ('/app/sts?state=one', '/sts', '/sts?state=two', '/sts?state=one&state=two'):
            self.server.requests.clear()
            with patch.dict(self.server.approved, location=lab.IDM + tail):
                self.run_command(LINK)
            self.assertEqual(len(self.server.requests), 4)
        self.server.approved['location'] = lab.IDM + '/sts?state=one&ticket=fixture'
        for reason, statuses in (('invalid', (301, 302, 303, 307, 308)), ('denied', (401, 403)),
                                 ('network', (429, 500, 503))):
            for status in statuses:
                with self.subTest(status=status):
                    self.server.status = status
                    self.server.requests.clear()
                    self.assertEqual(self.run_command(LINK)[-1]['reason'], reason)
                    self.assertEqual(len(self.server.requests), 5)

    def test_path_origin_qr_and_timeout_limits(self):
        for obj, field, bad in [(self.server.initial, 'callback', lab.IDM + '/other'),
                                (self.server.challenge, 'qr', lab.ACCOUNT + '/pass/serviceLogin?qr=1'),
                                (self.server.challenge, 'lp', lab.ACCOUNT + '/longPolling/%70oll'),
                                (self.server.challenge, 'qr', 'http://account.xiaomi.com/qr'),
                                (self.server.approved, 'location', lab.IDM + '/other'),
                                (self.server.approved, 'location', lab.IDM + '@invalid.invalid/sts')]:
            self.server.requests.clear()
            with patch.dict(obj, {field: bad}):
                self.run_command(LINK)
            self.assertNotIn(bad, self.server.requests)
        for bad in (png(65535), png(0), png()[:-1], png() + b'extra', b'GIF89a', b'x' * (512*1024 + 1)):
            self.server.image = bad
            self.assertEqual(len(self.run_command(LINK)), 1)
        with patch.dict(self.server.challenge, timeout=0):
            self.assertEqual(len(self.run_command(LINK)), 1)
        self.client.side_effect = TimeoutError(MARKER)
        self.assertEqual(self.run_command(LINK)[-1]['reason'], 'timeout')
        self.client.side_effect = RuntimeError(MARKER)
        self.assertEqual(self.run_command(LINK)[-1]['reason'], 'unavailable')
