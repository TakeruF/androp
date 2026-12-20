# SPDX-License-Identifier: GPL-3.0-only
"""Native 9953 packet and loopback TLS tests. No Bluetooth or Wi-Fi association."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest

import aiohttp
from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'Sources'), str(ROOT / 'tests'), str(ROOT / 'scripts/research'),
                str(ROOT / 'scripts/research/native-union')]
import native_receive as native
import test_vivo_union_archive as archives
from engine import parse_wire, wire
from union_fixture_server import Session, tls

HOST = '127.0.0.1'
TASK = 'fixture-task'


def phone_packet(exchange, port, *, name='DIRECT-Z9-anDrop', password='lab-passphrase'):
    # Session has its own P-256 key and a codec independent of union_handoff.
    phone = Session()
    status = json.loads(exchange.status)
    packet = dict(key=phone.public, id='fixture-group', port=port, freq=2412)
    for field, value in dict(mac='02:11:22:33:44:55', ssid=name, psk=password).items():
        packet[field] = base64.b64encode(phone.crypt(status['key'], value.encode())).decode()
    return json.dumps(packet, separators=(',', ':')).encode()


class NativeExchangeTests(unittest.TestCase):
    def test_unwrapped_encrypted_fields_consume_one_ephemeral_key(self):
        receiver = native.Exchange()
        status = json.loads(receiver.status)
        self.assertEqual(status['state'], 0)
        self.assertRegex(status['mac'], r'^02(:[0-9a-f]{2}){5}$')
        self.assertNotEqual(status['key'], json.loads(native.Exchange().status)['key'])
        packet = phone_packet(receiver, 45555)
        self.assertNotIn(b'DIRECT-', packet)
        self.assertNotIn(b'lab-passphrase', packet)
        self.assertNotIn('sealed', json.loads(packet))
        group = receiver.consume(packet)
        self.assertEqual(group, native.Group('DIRECT-Z9-anDrop', 'lab-passphrase', 45555))
        self.assertNotIn(group.password, repr(group))
        with self.assertRaises(ValueError):
            receiver.consume(packet)

    def test_bad_offer_is_terminal(self):
        for case in ('port', 'ssid', 'password', 'duplicate', 'missing', 'oversized', 'envelope'):
            with self.subTest(case=case):
                receiver = native.Exchange()
                good = phone_packet(receiver, 45555)
                fields = json.loads(good)
                if case == 'port':
                    fields['port'] = True
                    bad = json.dumps(fields).encode()
                elif case == 'ssid':
                    bad = phone_packet(receiver, 45555, name='home')
                elif case == 'password':
                    bad = phone_packet(receiver, 45555, password='short')
                elif case == 'duplicate':
                    bad = b'{"port":45555,' + good[1:]
                elif case == 'missing':
                    del fields['key']
                    bad = json.dumps(fields).encode()
                elif case == 'oversized':
                    bad = good.ljust(513)
                else:
                    bad = b'{"sealed":"not-native"}'
                for packet in (bad, good):
                    with self.assertRaises(ValueError):
                        receiver.consume(packet)


class NativeReceiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.context, self.pin = tls(self.root, HOST)
        app = web.Application()
        app.router.add_get('/websocket', self.control)
        app.router.add_get('/download', self.download)
        app.router.add_get('/unexpected', self.unexpected)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, HOST, 0, ssl_context=self.context).start()
        self.port = runner.addresses[0][1]

    async def control(self, request):
        if self.case == 'ws_redirect':
            raise web.HTTPFound('/unexpected')
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if self.case == 'changed_certificate':
            # The existing WSS channel stays live. New HTTPS connections now
            # present a different certificate on the same host and port.
            tls(self.root, HOST)
            self.context.load_cert_chain(self.root / 'cert', self.root / 'key')
        hello = {'versions': [1]} if self.profile == 'vivo' else {'version': 1}
        await ws.send_str(wire('action', 0, 'versionNegotiation', hello))
        async for frame in ws:
            parsed = parse_wire(frame.data)
            self.frames.append(parsed)
            _, index, action, data = parsed
            if action == 'versionNegotiation':
                offer = wire('action', 1, 'sendRequest', self.offer)
                if self.profile == 'vivo':
                    await ws.send_bytes(offer.encode())
                else:
                    await ws.send_str(offer)
            elif action == 'status':
                if data.get('type') == 1:
                    await ws.send_str(wire('ack', 99 if self.case == 'wrong_ack' else index, 'status'))
                break
        return ws

    async def download(self, request):
        self.downloads.append(list(request.query.items()))
        if self.case == 'http_redirect':
            raise web.HTTPFound('/unexpected')
        data = b'anDropFixturX' if self.case == 'other_data' else b'anDropFixture'
        name = 'ANDROPFIXTURE.TXT' if self.case == 'wrong_name' else 'anDropFixture.txt'
        if self.profile == 'vivo':
            raw = archives.record('/storage/emulated/0/Download/' + name, data, b'946684800000')
        else:
            raw = archives.HonorUnionArchiveTests.honorshare([(name, data)])
        if self.case == 'oversized':
            raw = raw.ljust(65537, b'\x00')
        headers = {'Content-Encoding': 'gzip'} if self.case == 'encoded' else {}
        return web.Response(body=raw, headers=headers, content_type='application/zip')

    async def unexpected(self, request):
        self.redirected = True
        return web.Response()

    async def run_phone(self, profile, case='', **overrides):
        self.frames, self.downloads, self.progress = [], [], []
        self.profile, self.case, self.redirected = profile, case, False
        self.offer = dict(fileName='anDropFixture.txt', totalSize=13, fileCount=1)
        self.offer['taskId' if profile == 'vivo' else 'id'] = TASK
        self.offer.update(overrides)
        exchange = native.Exchange()
        group = exchange.consume(phone_packet(exchange, self.port))
        # Exercise both the pinned and the real first-contact WSS flows.
        pin = self.pin if profile == 'vivo' else None
        if case == 'wrong_pin':
            pin = bytes(32)
        await native.receive(HOST, group.port, HOST, profile, self.progress.append, pin=pin)

    async def test_honor_sender_id_with_base64_newline_is_not_task_id(self):
        sender = base64.encodebytes(b'ABCDEF012345').decode()
        self.assertTrue(sender.endswith('\n'))
        exchange = native.Exchange()
        packet = json.loads(phone_packet(exchange, self.port))
        packet['id'] = sender
        self.assertEqual(exchange.consume(json.dumps(packet).encode()).port, self.port)
        await self.run_phone('HONOR', senderId=sender)
        self.assertEqual(self.downloads, [[('taskId', TASK)]])
        self.assertEqual(self.progress, ['connected', 'request', 'verified', 'ack'])

    async def test_native_roundtrips_with_single_or_matching_ids(self):
        for profile in ('vivo', 'HONOR'):
            for identifiers in ({}, dict(taskId=TASK, id=TASK)):
                with self.subTest(profile=profile, identifiers=identifiers):
                    await self.run_phone(profile, **identifiers)
                    self.assertEqual(self.progress, ['connected', 'request', 'verified', 'ack'])
                    self.assertEqual(self.downloads, [[('taskId', TASK)]])
                    self.assertEqual(self.frames, [
                        ('ack', 0, 'versionNegotiation', dict(version=1, threadLimit=1)),
                        ('ack', 1, 'sendRequest', {}),
                        ('action', 100, 'status', dict(taskId=TASK, id=TASK, type=1, reason='ok'))])

    async def test_metadata_rejection_precedes_download(self):
        for invalid in (dict(fileName='other.txt'), dict(fileCount=True),
                        dict(fileCount=2), dict(totalSize=13.0), dict(totalSize=14)):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    await self.run_phone('vivo', **invalid)
                self.assertEqual(self.downloads, [])
                self.assertEqual(self.frames[-1][:3], ('action', 101, 'status'))
                self.assertEqual(self.frames[-1][3]['type'], 3)
                self.assertEqual(self.progress, ['connected', 'request'])

    async def test_conflicting_ids_get_no_offer_ack_or_download(self):
        for profile in ('vivo', 'HONOR'):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                await self.run_phone(profile, taskId='a', id='b')
            self.assertEqual(self.downloads, [])
            self.assertEqual([frame[2] for frame in self.frames], ['versionNegotiation'])

    async def test_wrong_content_with_valid_size_and_crc_gets_no_success(self):
        for profile in ('vivo', 'HONOR'):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                await self.run_phone(profile, 'other_data')
            self.assertEqual(self.downloads, [[('taskId', TASK)]])
            self.assertEqual(self.progress, ['connected', 'request'])
            self.assertNotIn('status', [frame[2] for frame in self.frames])

    async def test_archive_basename_must_match_even_on_case_insensitive_volumes(self):
        for profile in ('vivo', 'HONOR'):
            with self.subTest(profile=profile):
                with self.assertRaises(ValueError):
                    await self.run_phone(profile, 'wrong_name')
                self.assertEqual(self.downloads, [[('taskId', TASK)]])
                self.assertEqual(self.progress, ['connected', 'request'])
                self.assertNotIn('status', [frame[2] for frame in self.frames])

    async def test_no_oversized_or_encoded_response(self):
        for case in ('oversized', 'encoded'):
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    await self.run_phone('HONOR', case)
                self.assertEqual(self.progress, ['connected', 'request'])
                self.assertNotIn('status', [frame[2] for frame in self.frames])

    async def test_neither_channel_follows_redirects(self):
        for case in ('http_redirect', 'ws_redirect'):
            with self.subTest(case=case), self.assertRaises(ValueError):
                await self.run_phone('HONOR', case)
            self.assertFalse(self.redirected)
            self.assertNotIn('verified', self.progress)

    async def test_download_certificate_must_match_first_contact(self):
        with self.assertRaises(aiohttp.ServerFingerprintMismatch):
            await self.run_phone('HONOR', 'changed_certificate')
        self.assertEqual(self.downloads, [])
        self.assertEqual(self.progress, ['connected', 'request'])

    async def test_bad_initial_pin_stops_before_negotiation(self):
        with self.assertRaises(aiohttp.ServerFingerprintMismatch):
            await self.run_phone('vivo', 'wrong_pin')
        self.assertEqual((self.progress, self.frames, self.downloads), ([], [], []))

    async def test_wrong_final_ack_does_not_complete_transfer(self):
        with self.assertRaises(ValueError):
            await self.run_phone('HONOR', 'wrong_ack')
        self.assertEqual(self.progress, ['connected', 'request', 'verified'])
