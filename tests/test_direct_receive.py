# SPDX-License-Identifier: GPL-3.0-only
"""Single-use 9953/9954 handoff through ordinary receipt. No Wi-Fi or BLE."""
import asyncio
import base64
import hashlib
import io
import ipaddress
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from aiohttp import web, WSMsgType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import direct_receive as receiver
import engine
from network_routes import LANAddress
from test_vivo_pc import fixture_tls
from union_handoff import TrialGroup


def link(name, address):
    return LANAddress(name, address, ipaddress.ip_network(address + '/24', strict=False))


OLD = link('en0', '192.168.6.12')
NEW = link('en0', '192.168.49.2')
OWNER = '192.168.49.1'
LOCAL = link('lo0', '127.0.0.1')
SSID, SECRET = 'DIRECT-AB-0123456789', 'fedcba9876543210fedcba98'


def packet(status, port=9042):
    # The fixture encoder only accepts a lab MAC. Keep the actual ephemeral
    # receiver key and substitute the fixture address on the sender side.
    data = json.loads(status)
    data['mac'] = '02:00:00:00:00:42'
    digest = hashlib.sha256(base64.b64decode(data['key'])).hexdigest()
    group = TrialGroup('abcdef0123456789', '02:00:00:00:00:43', port, 2412, SSID, SECRET)
    return group.encode('vivo', json.dumps(data).encode(), digest)


class HandoffTests(unittest.IsolatedAsyncioTestCase):
    def test_one_use_and_redacted_credentials(self):
        key = receiver.Exchange()
        raw = packet(key.status)
        result = key.consume(raw)
        self.assertEqual((result.ssid, result.password, result.port), (SSID, SECRET, 9042))
        for field in (SECRET, SSID):
            self.assertNotIn(field, repr(result))
            self.assertNotIn(field.encode(), raw)
        with self.assertRaises(ValueError):
            key.consume(raw)

    def test_invalid_handoffs_consume_key_and_hide_fields(self):
        for change in (dict(port=True), dict(port=1023), dict(port=65536), dict(freq=-1),
                       dict(id=''), dict(key='private'), dict(mac=''), dict(psk=''), dict(ssid=''),
                       dict(P=1), dict(G=True), dict(M=0), b'{"id":"private","id":"dup"}',
                       b'\xff', b'x' * 513, b'{"freq":NaN}', None):
            with self.subTest(change=change):
                key = receiver.Exchange()
                valid = packet(key.status)
                raw = (json.dumps(dict(json.loads(valid), **change)).encode()
                       if isinstance(change, dict) else change)
                with self.assertRaisesRegex(ValueError, '^Invalid phone handoff$'):
                    key.consume(raw)
                with self.assertRaises(ValueError):
                    key.consume(valid)

    def test_route_requires_new_private_and_unambiguous_dhcp_owner(self):
        with patch.object(receiver, '_lease') as lease, patch.object(receiver, 'interfaces') as links:
            for name in ('lo0', 'en0:1', '--help', None, 'en0\n'):
                with self.assertRaises(ValueError):
                    receiver._endpoint(name, [OLD])
            lease.assert_not_called()
            lease.return_value = NEW.address, OWNER, OWNER
            links.return_value = [NEW]
            self.assertEqual(receiver._endpoint('en0', [OLD]), (NEW, OWNER))
            self.assertIsNone(receiver._endpoint('en0', [NEW]))
            self.assertIsNone(receiver._endpoint('en0', [link('en1', '192.168.49.25')]))
            for address, gateway, host in ((NEW.address, OWNER, ''), ('', OWNER, OWNER),
                                           (NEW.address, OWNER, '192.168.49.3'),
                                           (NEW.address, '', '192.168.49.255'),
                                           (NEW.address, '', NEW.address), (NEW.address, '', '127.0.0.1'),
                                           ('192.168.49.10', OWNER, OWNER)):
                lease.return_value = address, gateway, host
                self.assertIsNone(receiver._endpoint('en0', [OLD]))
            lease.return_value = NEW.address, OWNER, OWNER
            links.return_value = [NEW, link('en1', '192.168.49.12')]
            self.assertIsNone(receiver._endpoint('en0', [OLD]))
            links.return_value = [link('en0', '192.0.2.17')]
            lease.return_value = '192.0.2.17', '192.0.2.5', '192.0.2.5'
            self.assertIsNone(receiver._endpoint('en0', [OLD]))

    async def test_socket_factory_rejects_other_hosts_ports_and_families_before_open(self):
        create, _ = receiver.client_options({'direct_route': (NEW, OWNER)}, OWNER, 9042)
        with patch.object(receiver.socket, 'socket') as open_socket:
            for family, addr in ((socket.AF_INET6, (OWNER, 9042)), (socket.AF_INET, (OWNER, 443)),
                                 (socket.AF_INET, ('127.0.0.1', 9042))):
                with self.assertRaises(ValueError):
                    create((family, socket.SOCK_STREAM, 0, '', addr))
            open_socket.assert_not_called()


class DirectReceiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events, self.downloads, self.contacts = [], [], []
        self.proposed, self.requested = asyncio.Event(), asyncio.Event()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dest = self.root / 'dest'
        self.dest.mkdir()
        self.enterContext(patch.object(engine, 'emit', self.emit))
        self.enterContext(patch.object(receiver, 'interfaces', return_value=[OLD]))
        self.endpoint = self.enterContext(patch.object(receiver, '_endpoint',
                                                       return_value=(LOCAL, LOCAL.address)))
        self.bind = self.enterContext(patch.object(receiver, 'bind_interface'))
        self.enterContext(patch.object(sys, '_androp_vendor_beta', False, create=True))
        self.app = engine.Engine()
        self.app.destination = str(self.dest)
        self.app._observe_enabled = True
        self.app.direct = receiver.DirectReceiver(self.app, self.emit)
        self.app.trusted_ids = {engine.sender_identifier('forged-device-id')}
        self.app.auto_accept_trusted = True
        self.app.direct.sync()
        self.initial = self.items('direct_status')[-1]

    def emit(self, event, **fields):
        self.events.append((event, fields))
        if event == 'direct_proposal':
            self.proposed.set()
        if event == 'transfer' and fields['state'] == 'request':
            self.requested.set()

    def items(self, event):
        return [fields for name, fields in self.events if name == event]

    async def asyncTearDown(self):
        if self.app.session:
            await self.app.command(dict(command='cancel', id=self.app.session['id']))
        self.assertFalse(self.app.busy)
        self.assertFalse(self.app.decisions)
        self.assertFalse(self.items('ble_notify'))
        self.assertFalse(self.items('error'))
        public = repr(self.items('transfer') + self.items('diagnostic'))
        for sensitive in (SECRET, SSID, self.initial['token'], self.initial['status'],
                          'forged-device-id', 'private-task', 'private sender', '127.0.0.1'):
            self.assertNotIn(sensitive, public)

    def offer(self, port=9042):
        raw = packet(base64.b64decode(self.initial['status']), port)
        return dict(command='direct_offer', token=self.initial['token'],
                    data=base64.b64encode(raw).decode())

    async def start(self, port=9042):
        obj = self.offer(port)
        self.job = asyncio.create_task(self.app.command(obj))
        await asyncio.wait_for(self.proposed.wait(), 2)
        proposal, = self.items('direct_proposal')
        self.assertEqual((proposal['group'], proposal['secret']), (SSID, SECRET))
        self.identifier = proposal['id']
        self.assertTrue(self.app.busy)
        self.assertFalse(self.contacts)
        self.endpoint.assert_not_called()
        await self.app.command(obj)
        self.assertEqual(len(self.items('direct_proposal')), 1)

    async def join(self, approved):
        await self.app.command(dict(command='direct_link', id=self.identifier,
                                    approved=approved, interface='en0'))

    async def finish(self):
        await asyncio.wait_for(asyncio.gather(self.job, return_exceptions=True), 4)
        if not self.job.cancelled():
            self.job.result()
        self.assertEqual(self.items('direct_release'), [dict(id=self.identifier)])
        self.assertFalse(self.app.busy)

    async def test_restricted_or_busy_receiver_revokes_old_offer(self):
        pending = Mock()
        pending.done.return_value = False
        for key, value in (('trusted_only', True), ('scan_enabled', False), ('huawei_enabled', False),
                           ('_observe_enabled', False), ('_observer_sleep', True), ('discovering', True),
                           ('_observer_handoffs', 1), ('lan_check', pending), ('trial', Mock(job=pending)),
                           ('outgoing', {'other': {}})):
            with self.subTest(key=key):
                self.initial = self.items('direct_status')[-1]
                obj = self.offer()
                with patch.object(self.app, key, value):
                    self.app.direct.sync()
                    self.assertEqual(self.items('direct_status')[-1], {})
                    await self.app.command(obj)
                self.app.direct.sync()
                self.assertNotEqual(self.items('direct_status')[-1]['token'], obj['token'])
                await self.app.command(obj)
                self.assertFalse(self.proposed.is_set())

    async def test_invalid_packet_rotates_status_without_exposing_content(self):
        obj = self.offer()
        await self.app.command(dict(obj, data=SECRET + '!!!'))
        await self.app.command(obj)
        self.assertFalse(self.proposed.is_set())
        self.assertEqual(self.items('diagnostic'), [dict(detail='direct_invalid', phase='discovery')])
        self.assertNotEqual(self.items('direct_status')[-1]['status'], self.initial['status'])

    async def test_no_prior_links_means_no_wifi_prompt(self):
        with patch.object(receiver, 'interfaces', return_value=[]):
            await self.app.command(self.offer())
        self.assertFalse(self.proposed.is_set())
        self.endpoint.assert_not_called()
        self.assertEqual(self.items('diagnostic'), [dict(detail='direct_route_failed', phase='discovery')])
        self.assertNotEqual(self.items('direct_status')[-1]['token'], self.initial['token'])

    async def test_stale_link_and_non_boolean_consent_do_not_connect(self):
        await self.start()
        await self.app.command(dict(command='direct_link', approved=True, id='old', interface='en0'))
        await self.join(1)
        await self.finish()
        self.endpoint.assert_not_called()
        self.assertFalse(self.items('transfer'))

    async def test_hold_receiver_until_wifi_cleanup(self):
        await self.start()
        await self.app.command(dict(command='direct_prepare', id=self.identifier))
        await self.join(False)
        for _ in range(20):
            if self.items('direct_release'):
                break
            await asyncio.sleep(.01)
        self.assertTrue(self.items('direct_release'))
        await self.app.command(dict(command='direct_finished', id='stale'))
        self.assertTrue(self.app.busy)
        self.assertFalse(self.job.done())
        self.assertFalse(self.items('direct_status')[-1])
        await self.app.command(dict(command='direct_finished', id=self.identifier))
        await self.finish()
        self.assertNotEqual(self.items('direct_status')[-1]['status'], self.initial['status'])

    async def test_join_expiry_releases_and_ignores_late_consent(self):
        original = asyncio.wait_for

        async def accelerated(future, timeout):
            return await original(future, 0 if timeout == 45 else timeout)

        with patch.object(receiver.asyncio, 'wait_for', accelerated):
            await self.app.command(self.offer())
        self.identifier = self.items('direct_proposal')[0]['id']
        self.assertEqual(self.items('direct_release'), [dict(id=self.identifier)])
        await self.join(True)
        self.endpoint.assert_not_called()
        self.assertNotEqual(self.items('direct_status')[-1]['token'], self.initial['token'])

    async def test_cancel_while_waiting_for_join(self):
        await self.start()
        await self.app.command(dict(command='cancel', id=self.identifier))
        await self.finish()
        await self.join(True)
        self.endpoint.assert_not_called()
        self.assertFalse(self.items('transfer'))

    async def test_revoke_visibility_cancels_join_without_vivo_observer(self):
        await self.start()
        await self.app.command(dict(command='configure', trusted_only=True))
        await self.finish()
        self.endpoint.assert_not_called()
        self.assertEqual(self.items('direct_status')[-1], {})

    async def phone(self, case='ok'):
        """A loopback phone using a private temporary certificate and ZIP."""
        cert = fixture_tls(self.root)[0]
        if case == 'changed_cert':
            second = fixture_tls(self.root)[0]
            handshakes = 0

            def choose(sock, *_):
                nonlocal handshakes
                handshakes += 1
                if handshakes > 1:
                    sock.context = second

            cert.set_servername_callback(choose)
        self.replies = []
        self.streaming = asyncio.Event()
        self.stop_stream = asyncio.Event()
        self.body = b'Direct receipt\n'
        self.name = '受信.txt'
        metadata = dict(id='private-task', senderId='forged-device-id', senderName='private sender',
                        fileCount=1, fileName=self.name, totalSize=len(self.body))
        metadata.update({'count': dict(fileCount=True), 'path': dict(fileName='../unsafe.txt'),
                         'ambiguous': dict(taskId='different')}.get(case, {}))

        async def websocket(request):
            self.contacts.append(request.path)
            if case == 'redirect_control':
                raise web.HTTPFound('/redirected')
            ws = web.WebSocketResponse()
            ws.set_cookie('private', 'control')
            await ws.prepare(request)
            await ws.send_str(engine.wire('action', 0, 'versionNegotiation', dict(versions=[1])))
            self.replies.append(engine.parse_wire(await ws.receive_str()))
            offer = engine.wire('action', 1, 'sendRequest', metadata)
            if case == 'duplicate':
                offer = offer.replace('"fileCount":', '"fileCount":2,"fileCount":')
            await ws.send_str(offer)
            async for message in ws:
                if message.type == WSMsgType.TEXT:
                    reply = engine.parse_wire(message.data)
                    self.replies.append(reply)
                    if reply[2] == 'status':
                        await ws.send_str(engine.wire('ack', reply[1], 'status'))
                        break
            return ws

        async def download(request):
            self.contacts.append(request.path)
            self.downloads.append((dict(request.query), request.headers.get('Accept-Encoding'),
                                   request.headers.get('Cookie')))
            if case == 'redirect_download':
                raise web.HTTPFound('/redirected')
            data = io.BytesIO()
            name = {'numbered': '0/' + self.name, 'renamed': 'other.txt',
                    'subfolder': 'other/' + self.name}.get(case, self.name)
            with zipfile.ZipFile(data, 'w') as archive:
                archive.writestr(name, self.body)
            if case == 'interrupt':
                response = web.StreamResponse()
                await response.prepare(request)
                await response.write(data.getvalue()[:12])
                self.streaming.set()
                await self.stop_stream.wait()
                return response
            return web.Response(body=data.getvalue(), content_type='application/zip')

        async def redirected(request):
            self.contacts.append(request.path)
            return web.Response(status=401)

        server = web.Application()
        server.router.add_get('/websocket', websocket)
        server.router.add_get('/download', download)
        server.router.add_get('/redirected', redirected)
        runner = web.AppRunner(server, access_log=None, shutdown_timeout=1)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, LOCAL.address, 0, ssl_context=cert).start()
        await self.start(runner.addresses[0][1])
        await self.join(True)

    async def prompt(self, case='ok'):
        await self.phone(case)
        await asyncio.wait_for(self.requested.wait(), 3)
        await self.app.command(dict(command='decision', id='stale', accept=True))
        self.assertEqual(self.contacts, ['/websocket'])
        self.assertFalse(self.downloads)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertIn(self.identifier, self.app.decisions)
        self.assertNotIn('device_identifier', self.app.session)
        self.assertEqual(self.replies[0][:3], ('ack', 0, 'versionNegotiation'))
        self.assertEqual(self.items('transfer')[-1]['name'], self.name)

    async def decide(self, value):
        await self.app.command(dict(command='decision', id=self.identifier, accept=value))
        await self.finish()

    def assert_rejected(self, state='failed'):
        self.assertFalse(list(self.dest.iterdir()))
        self.assertEqual(self.items('transfer')[-1]['state'], state)
        self.assertNotIn('/redirected', self.contacts)

    async def test_two_distinct_approvals_before_first_download_and_receipt(self):
        await self.prompt()
        await self.decide(True)
        self.assertEqual(self.downloads, [({'taskId': 'private-task'}, 'identity', None)])
        self.assertEqual(self.contacts, ['/websocket', '/download'])
        self.assertEqual(self.items('transfer')[-1]['state'], 'complete', self.items('diagnostic')[-3:])
        self.assertEqual((self.dest / self.name).read_bytes(), self.body)
        self.assertEqual(self.replies[-1][:3], ('action', 100, 'status'))
        self.assertEqual(self.replies[-1][3]['type'], 1)
        self.assertGreaterEqual(self.bind.call_count, 2)
        self.assertTrue(all(call.args[1] == 'lo0' for call in self.bind.call_args_list))
        self.assertNotEqual(self.items('direct_status')[-1]['token'], self.initial['token'])

    async def test_decline_never_downloads_even_with_known_sender_id(self):
        await self.prompt()
        await self.decide(False)
        self.assert_rejected('declined')
        self.assertFalse(self.downloads)
        self.assertEqual(self.replies[-1][3]['type'], 3)

    async def test_truthy_string_is_not_approval(self):
        await self.prompt()
        await self.decide('false')
        self.assert_rejected('declined')
        self.assertFalse(self.downloads)

    async def test_cancel_while_confirming_files(self):
        await self.prompt()
        await self.app.command(dict(command='cancel', id=self.identifier))
        await self.finish()
        self.assert_rejected('cancelled')
        self.assertFalse(self.downloads)

    async def test_cancel_incomplete_archive_removes_temporary_files(self):
        await self.prompt('interrupt')
        try:
            await self.app.command(dict(command='decision', id=self.identifier, accept=True))
            await asyncio.wait_for(self.streaming.wait(), 2)
            await asyncio.wait_for(self.app.command(dict(command='cancel', id=self.identifier)), 3)
            await self.finish()
        finally:
            self.stop_stream.set()
        self.assert_rejected('cancelled')
        self.assertEqual(len(self.downloads), 1)

    async def test_approval_expiry_and_late_decision_do_not_start_download(self):
        original = asyncio.wait_for

        async def accelerated(future, timeout):
            return await original(future, 0 if timeout == 28 else timeout)

        with patch.object(engine.asyncio, 'wait_for', accelerated):
            await self.phone()
            await self.finish()
        self.assertTrue(self.requested.is_set())
        await self.app.command(dict(command='decision', id=self.identifier, accept=True))
        self.assert_rejected('declined')
        self.assertFalse(self.downloads)

    async def test_visibility_revoked_while_confirming_files(self):
        await self.prompt()
        await self.app.command(dict(command='configure', trusted_only=True))
        await self.decide(True)
        self.assert_rejected('cancelled')
        self.assertFalse(self.downloads)

    async def test_new_dhcp_owner_after_approval_does_not_receive_get(self):
        await self.prompt()
        self.endpoint.return_value = None
        await self.decide(True)
        self.assert_rejected()
        self.assertFalse(self.downloads)

    async def test_changed_certificate_does_not_receive_get(self):
        await self.prompt('changed_cert')
        await self.decide(True)
        self.assert_rejected()
        self.assertFalse(self.downloads)

    async def test_changed_archive_name_not_saved(self):
        await self.prompt('renamed')
        await self.decide(True)
        self.assert_rejected()
        self.assertEqual(len(self.downloads), 1)

    async def test_zero_numbered_entry_with_identical_basename(self):
        await self.prompt('numbered')
        await self.decide(True)
        self.assertEqual(self.items('transfer')[-1]['state'], 'complete')
        self.assertEqual((self.dest / self.name).read_bytes(), self.body)

    async def test_unannounced_subfolder_not_accepted(self):
        await self.prompt('subfolder')
        await self.decide(True)
        self.assert_rejected()
        self.assertEqual(len(self.downloads), 1)

    async def test_download_redirect_not_followed(self):
        await self.prompt('redirect_download')
        await self.decide(True)
        self.assert_rejected()
        self.assertEqual(len(self.downloads), 1)

    async def invalid_offer(self, case):
        await self.phone(case)
        await self.finish()
        self.assert_rejected()
        self.assertFalse(self.downloads)
        self.assertFalse(self.requested.is_set())

    async def test_control_redirect_not_followed(self):
        await self.invalid_offer('redirect_control')

    async def test_duplicate_json_keys(self):
        await self.invalid_offer('duplicate')

    async def test_bool_is_not_file_count(self):
        await self.invalid_offer('count')

    async def test_conflicting_task_ids(self):
        await self.invalid_offer('ambiguous')

    async def test_unsafe_display_name(self):
        await self.invalid_offer('path')
