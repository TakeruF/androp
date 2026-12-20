# SPDX-License-Identifier: GPL-3.0-only
"""Normal send/receive paths, without a peer, a radio or a live network."""
import asyncio
import errno
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import ClientConnectorError, ClientConnectorSSLError, ServerDisconnectedError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
import huawei_runtime

PRIVATE = '/Users/private-device/private.png 192.168.1.17:4321'


class FailureDiagnostics(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.events = self.enterContext(patch('engine.emit'))
        self.engine = engine.Engine()
        self.engine.discovering = True

    def diagnostics(self):
        events = [call.kwargs for call in self.events.call_args_list if call.args == ('diagnostic',)]
        self.assertNotIn('private', json.dumps(events))
        self.assertNotIn('192.168.', json.dumps(events))
        return events

    def test_bounded_codes_and_error_types(self):
        for number, kind in [(errno.EPERM, 'permission'), (errno.EACCES, 'permission'),
                             (errno.ECONNREFUSED, 'refused'), (errno.EHOSTUNREACH, 'unreachable'),
                             (errno.ENETUNREACH, 'unreachable'), (errno.ECONNRESET, 'disconnected'),
                             (errno.ECONNABORTED, 'disconnected'), (errno.EPIPE, 'disconnected'),
                             (errno.ETIMEDOUT, 'timeout'), (errno.EADDRINUSE, 'port_in_use'),
                             (errno.EADDRNOTAVAIL, 'address_unavailable'), (errno.ENETDOWN, 'network_down'),
                             (errno.ENOSPC, 'no_space'), (errno.EIO, 'io')]:
            with self.subTest(kind=kind, number=number):
                error = ClientConnectorError(None, OSError(number, PRIVATE))
                self.assertEqual(engine.transfer_failure_fields(error),
                                 {'error_type': 'ClientConnectorError', 'failure_kind': kind, 'errno': number})
        for error, kind in [(PermissionError(PRIVATE), 'permission'), (TimeoutError(PRIVATE), 'timeout'),
                            (ServerDisconnectedError(PRIVATE), 'disconnected'), (ValueError(PRIVATE), 'protocol')]:
            self.assertEqual(engine.transfer_failure_fields(error)['failure_kind'], kind)
        for number in (True, -65536, 65536, 1.1, [], {}, PRIVATE):
            self.assertEqual(engine.failure_codes(PRIVATE, number), {'error_type': 'OtherError', 'failure_kind': 'other'})
        self.assertEqual(engine.failure_codes({}, 70000), {'error_type': 'OtherError', 'failure_kind': 'other'})

    def test_tls_codes_do_not_turn_into_permission_errors(self):
        tls = ssl.SSLError(ssl.SSL_ERROR_SSL, PRIVATE)
        for error in (tls, ClientConnectorSSLError(None, tls)):
            fields = engine.transfer_failure_fields(error)
            self.assertEqual(fields['failure_kind'], 'tls')
            self.assertNotIn('errno', fields)

    def test_lan_deduplicates_and_does_not_stringify_exception(self):
        class PrivateError(Exception):
            def __str__(self):
                raise AssertionError('Do not stringify')
        error = PrivateError(PRIVATE)
        error.__cause__ = OSError(errno.EADDRINUSE, PRIVATE)
        trace = engine.LANTrace({'id': 'test', 'direction': 'send', 'state': 'preparing', 'peer': PRIVATE})
        for _ in range(100):
            trace('listener', 'failed', error=error)
            trace('receipt', 'closed')
        first, second = self.diagnostics()
        self.assertEqual((first['error_type'], first['failure_kind'], first['errno']),
                         ('OtherError', 'port_in_use', errno.EADDRINUSE))
        self.assertEqual(second['failure_kind'], 'disconnected')

    def test_beta_only_classification(self):
        with patch.object(sys, '_androp_vendor_beta', False):
            error = PermissionError(errno.EACCES, PRIVATE)
            self.assertEqual(engine.transfer_failure_fields(error), {'error_type': 'PermissionError', 'errno': errno.EACCES})
            self.assertNotIn('failure_kind', huawei_runtime.failure_fields(error))
            engine.LANTrace({'id': 'test'})('receipt', 'closed')
            self.assertNotIn('failure_kind', self.diagnostics()[0])

    def test_lan_rejection_is_not_mistaken_for_user_decline(self):
        send = engine.LANTrace({'id': 'local', 'direction': 'send'})
        send('wlan_reply', 'declined')
        send('receiver_offer', 'declined')
        engine.LANTrace({'id': 'receive', 'direction': 'receive'})('approval', 'declined')
        route, peer, local = self.diagnostics()
        self.assertEqual(route['failure_kind'], 'unreachable')
        self.assertEqual(peer['failure_kind'], 'peer_declined')
        self.assertNotIn('failure_kind', local)
        for kind, expected in [('no_space', 'no_space'), ('address_unavailable', 'address_unavailable'),
                               ('busy', 'busy'), (PRIVATE, 'other')]:
            error = engine.TransferError('localized text', failure_kind=kind)
            self.assertEqual(str(error), 'localized text')
            self.assertEqual(engine.transfer_failure_fields(error)['failure_kind'], expected)

    async def test_sandbox_access_failure_is_bound_only_to_new_send_requests(self):
        command = {'command': 'send', 'request_id': 'a' * 32, 'paths': [PRIVATE], 'peer': PRIVATE}
        with patch.dict(os.environ, {'ANDROP_SANDBOXED': '1'}), patch.object(self.engine, 'send') as send:
            await self.engine.command(command)
            await self.engine.command(dict(command, bookmarks=[]))
            await self.engine.command(dict(command, preserve_originals=PRIVATE))
            await self.engine.command(dict(command, request_id=PRIVATE))
            self.engine.outgoing[command['request_id']] = {'id': command['request_id']}
            await self.engine.command(command)
            send.assert_not_awaited()
        failures = self.diagnostics()
        self.assertEqual([event['failure_kind'] for event in failures], ['permission', 'permission', 'protocol'])
        for event in failures:
            self.assertEqual((event['detail'], event['phase'], event['transfer_id']),
                             ('send_failed', 'preparing', command['request_id']))

    async def test_invalid_write_keeps_unrelated_central_separate(self):
        self.engine.session = {'id': 'b' * 32, 'central': PRIVATE, 'direction': 'receive', 'state': 'verifying'}
        command = {'command': 'write', 'uuid': '9896', 'central': 'other', 'data': ''}
        await self.engine.command(command)
        self.assertIsNotNone(self.engine.session)
        await self.engine.command(dict(command, central=PRIVATE))
        self.assertIsNone(self.engine.session)
        ignored, failed = self.diagnostics()
        self.assertEqual(ignored, {'detail': 'ignored_unrelated_invalid_write'})
        self.assertEqual((failed['detail'], failed['phase'], failed['transfer_id'], failed['failure_kind']),
                         ('receive_failed', 'verifying', 'b' * 32, 'protocol'))

    async def test_receive_retry_keeps_terminal_and_transient_errors_distinct(self):
        refused = ClientConnectorError(None, OSError(errno.ECONNREFUSED, PRIVATE))
        operation = AsyncMock(side_effect=[refused, PermissionError(errno.EACCES, PRIVATE)])
        record = Mock()
        with patch('engine.asyncio.sleep', new_callable=AsyncMock), self.assertRaises(PermissionError):
            await engine.connect_receive_channel(operation, record)
        self.assertEqual(operation.await_count, 2)
        errors = [call.kwargs for call in record.call_args_list if call.args == ('receive_connect_interrupted',)]
        self.assertEqual([entry['failure_kind'] for entry in errors], ['refused', 'permission'])
        self.assertNotIn(PRIVATE, json.dumps(errors))

    async def test_normal_sender_failure_preserves_step_and_session(self):
        session = {'id': 'local', 'direction': 'send', 'peer': PRIVATE}
        with patch('engine.prepare_send', side_effect=PermissionError(errno.EACCES, PRIVATE)):
            await self.engine.send_selected(session, SimpleNamespace(address=PRIVATE), 'fake', [PRIVATE],
                                            preserve_originals=False, checked_profile=False)
        trace, failed = self.diagnostics()
        self.assertEqual((trace['lan_step'], trace['failure_kind']), ('prepare', 'permission'))
        self.assertEqual((failed['detail'], failed['phase'], failed['transfer_id'], failed['failure_kind']),
                         ('send_failed', 'preparing', 'local', 'permission'))

    async def test_huawei_worker_keeps_original_cause_without_exporting_failure_text(self):
        worker = huawei_runtime.protocol('huawei-transfer-probe')
        runtime = self.engine.huawei
        runtime.peers['huawei:test'] = {'id': 'huawei:test', 'host': '192.168.1.17', 'port': 4321,
                                       'last': time.monotonic(), 'name': PRIVATE, 'brand': 'Huawei', 'kind': 'phone'}
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'private.txt'
            source.write_bytes(b'a')
            for error, kind in [(ValueError('DFile send deadline ' + PRIVATE), 'timeout'),
                                (ValueError('byte data connection closed ' + PRIVATE), 'disconnected'),
                                (ConnectionRefusedError(errno.ECONNREFUSED, PRIVATE), 'refused'),
                                (ValueError('unsupported ' + PRIVATE), 'protocol')]:
                state = dict(worker.failure_state(error), stage='auth_opening')
                self.assertNotIn(PRIVATE, json.dumps(state))
                def launch(command, **kwargs):
                    Path(command[command.index('--output') + 1]).write_text(json.dumps(state))
                    return SimpleNamespace(pid=99999999, stdin=None, stdout=None, poll=lambda: 0, wait=lambda timeout: 0)
                self.events.reset_mock()
                with patch('huawei_runtime.subprocess.Popen', side_effect=launch):
                    await self.engine.send('huawei:test', [str(source)], PRIVATE)
                failed, = self.diagnostics()
                self.assertEqual((failed['detail'], failed['phase'], failed['failure_kind'], failed['error_type']),
                                 ('huawei_send_failed', 'huawei_opening', kind, type(error).__name__))
                self.assertEqual(failed.get('errno'), getattr(error, 'errno', None))

    def test_huawei_malformed_worker_and_local_protocol_failure(self):
        state = {'status': 'incomplete', 'error_type': PRIVATE, 'error_reason': [PRIVATE], 'errno': True}
        self.assertEqual(huawei_runtime.failure_fields(ValueError(PRIVATE), state),
                         {'error_type': 'OtherError', 'failure_kind': 'other'})
        self.assertEqual(huawei_runtime.failure_fields(ValueError('byte data deadline'))['failure_kind'], 'timeout')
        self.assertEqual(huawei_runtime.failure_fields(subprocess.TimeoutExpired(PRIVATE, 5))['failure_kind'], 'timeout')
        self.assertEqual(huawei_runtime.failure_fields(ValueError(), {'status': 'receiver_declined_or_cancelled'})['failure_kind'],
                         'peer_declined')

    async def test_huawei_listener_outage_reported_once_per_failure(self):
        runtime = self.engine.huawei
        for result, kind in [([], 'address_unavailable'), (OSError(errno.EADDRINUSE, PRIVATE), 'port_in_use')]:
            self.events.reset_mock()
            with patch('huawei_runtime.interfaces', side_effect=[result] * 3), \
                 patch('huawei_runtime.asyncio.sleep', side_effect=[None, None, asyncio.CancelledError()]), \
                 self.assertRaises(asyncio.CancelledError):
                await runtime.run()
            event, = self.diagnostics()
            self.assertEqual((event['detail'], event['phase'], event['failure_kind']),
                             ('huawei_runtime_stopped', 'discovery', kind))

    async def test_huawei_early_connection_loss_closes_listener(self):
        process = Mock()
        process.peer_address.side_effect = ConnectionAbortedError(errno.ECONNABORTED, PRIVATE)
        children = Mock()
        await self.engine.huawei.receive(process, children)
        children.close.assert_called_once()
        event, = self.diagnostics()
        self.assertEqual((event['detail'], event['phase'], event['failure_kind']),
                         ('huawei_incoming_rejected', 'connect', 'disconnected'))
