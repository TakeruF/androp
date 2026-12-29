# SPDX-License-Identifier: GPL-3.0-only
"""Ordinary vivo receive flow with synthetic UDP, local socket pairs and loopback TCP."""
import asyncio
import base64
import errno
import ipaddress
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import vivo_native as native
import vivo_request
from network_routes import LANAddress
from test_vivo_connbase import fixture, SUITE
from vivo_discovery import classify_picker_reply, classify_vivo_ssdp, pc_search_packet

IP = '192.168.88.32'
SOURCE = (IP, 2200)
LINK = LANAddress('en0', '192.168.88.7', ipaddress.ip_network('192.168.88.0/24'))
QUERY = (b'M-SEARCH * HTTP/1.1\r\nopenId:private-account\r\ndeviceId:abc123\r\n'
         b'Service:com.vivo.share.CONNECT_PC\r\n\r\n')
SHARE = 'com.vivo.share.CONNECT_PC'


def mobile_reply(kind='mobile', services=SHARE, **fields):
    data = dict(deviceId='abc123', deviceName='携帯', deviceType=kind, port=10179, version=4,
                serviceRecord=services, openId='private-account', pcCustomizedData='private-token')
    data.update(fields)
    encoded = base64.b64encode(json.dumps(data, separators=(',', ':')).encode())
    return b'RESPONSE * HTTP/1.1\r\nDATE:2026-12-19\r\ncompatGsonStr:' + encoded + b'\r\n'


class NativeVivo(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine = SimpleNamespace(name='anDrop 测试', busy=False, trusted_only=False, publish_peers=Mock())
        self.events = []
        self.app = native.VivoReceiver(engine, lambda event, **fields: self.events.append((event, fields)))
        self.clock = self.enterContext(patch.object(native, 'time'))
        self.clock.monotonic.return_value = 100.0
        self.interfaces = self.enterContext(patch.object(native, 'interfaces', return_value=[LINK]))
        self.udp = Mock()
        self.udp.sendto.side_effect = lambda data, addr: len(data)
        self.app.sync(enabled=True)
        self.app._udp = self.udp
        self.bind = self.enterContext(patch.object(native, 'bind_interface'))

    def observe(self, packet=QUERY, sender=SOURCE):
        self.app._observe(packet, sender, LINK, [LINK])

    def token(self):
        return self.app._queries[IP].token

    def codes(self):
        return [event['code'] for name, event in self.events if name == 'vivo_progress']

    def listener_codes(self):
        return [event['code'] for name, event in self.events if name == 'vivo_listener']

    def assert_safe(self):
        text = json.dumps([item for name, item in self.events if name != 'vivo_candidates'], ensure_ascii=False)
        for private in ('abc123', IP, LINK.address, 'private', '8080', '携帯', self.app.engine.name):
            self.assertNotIn(private, text)

    def control(self):
        # Restrict socket factory substitution to the native module. The
        # interpreter, event loop and test stream still use real sockets.
        self.server = Mock()
        api = self.enterContext(patch.object(native, 'socket', wraps=socket))
        api.socket.return_value = self.server
        self.accept = self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_accept', new_callable=AsyncMock))

    def peer(self, frame, host=IP):
        reader, sender = socket.socketpair()
        self.addCleanup(reader.close)
        self.addCleanup(sender.close)
        reader.setblocking(False)
        sender.sendall(frame)
        sender.shutdown(socket.SHUT_WR)

        class Peer:
            def __getattr__(self, key):
                return getattr(reader, key)

            def getsockname(self):
                return LINK.address, 10191

        return (Peer(), (host, 29381)), sender

    async def test_supported_request_writes_one_direct_reply_only_after_selection(self):
        self.control()
        unrelated, wrong_sender = self.peer(b'', '192.168.88.55')
        selected, actual_sender = self.peer(fixture(extra_info='{"port":"8080","private":"unused"}'))
        self.accept.side_effect = [unrelated, selected]
        self.observe()
        token = self.token()
        self.assertRegex(token, r'^[0-9a-f]{32}$')
        self.assertEqual(self.events[-1], ('vivo_candidates', {'candidates': [{'id': token, 'address': IP}]}))
        self.udp.sendto.assert_not_called()
        self.server.bind.assert_not_called()
        await self.app.accept(token)
        self.assertEqual(self.codes(), ['waiting', 'request_port'])
        self.bind.assert_called_once_with(self.server, 'en0')
        self.server.bind.assert_called_once_with((LINK.address, 10191))
        self.server.close.assert_called_once()
        self.udp.sendto.assert_called_once()
        packet, dest = self.udp.sendto.call_args.args
        self.assertEqual(dest, SOURCE)
        self.assertEqual(classify_vivo_ssdp(packet), 'pc_share')
        fields = json.loads(base64.b64decode(packet.split(b'compatGsonStr:')[1]))
        self.assertRegex(fields['deviceId'], r'^02[0-9a-f]{10}$')
        self.assertEqual(fields['deviceName'], self.app.engine.name)
        self.assertEqual((fields['openId'], fields['account']), ('', ''))
        self.assertEqual((fields['serviceRecord'], fields['port']), ('com.vivo.share.CONNECT_PC', 10191))
        # No PC acceptance, HTTP, download or other TCP payload is sent.
        self.assertEqual(actual_sender.recv(16), b'')
        self.assertEqual(wrong_sender.recv(16), b'')
        self.assert_safe()

    async def test_initial_messages_are_authorization_neutral(self):
        self.control()
        for frame, expected in (
                (fixture(), 'request_no_port'), (fixture(target_id='private'), 'mismatch'),
                (fixture(bytes=[3]), 'invalid'), (fixture(service_id=SUITE), 'invalid'),
                (fixture(extra_info='{"port":false}'), 'invalid'), (b'short', 'invalid')):
            self.observe()
            self.accept.return_value, sender = self.peer(frame)
            await self.app.accept(self.token())
            self.assertEqual(self.codes()[-2:], ['waiting', expected])
            self.assertEqual(sender.recv(1), b'')
        self.assert_safe()

    async def test_once_only_offer_authorization_echoes_only_our_ephemeral_pc_id(self):
        self.control()
        receive = self.enterContext(patch('vivo_receive.receive_share', new_callable=AsyncMock))
        for extra, port in [('', None), ('{"port":"8080","ipAddress":"203.0.113.5"}', 8080),
                            ('{"port":8081,"ipArr":["203.0.113.5"]}', 8081), ('{"port":"8084"}', 8084)]:
            self.events.clear()
            self.observe()
            self.accept.return_value, sender = self.peer(fixture(extra_info=extra))
            await self.app.accept(self.token(), allow_offer=True)
            self.assertEqual(self.codes()[-2:], ['waiting', 'connecting'])
            receive.assert_awaited_once_with(self.app.engine, self.app.emit, LINK, IP,
                                             request=native.ShareRequest(port),
                                             on_refused=ANY)
            details = [item['detail'] for event, item in self.events if event == 'diagnostic']
            self.assertIn('vivo_native_waiting', details)
            self.assertIn('vivo_native_connecting', details)
            self.assertEqual('vivo_native_alternate_port' in details, port in (8081, 8084))
            self.assertNotIn('203.0.113.5', str(self.events))
            self.assertNotIn(str(port or 8080), str(details))
            receive.reset_mock()
            packet = self.udp.sendto.call_args.args[0]
            identity = json.loads(base64.b64decode(packet.split(b'compatGsonStr:')[1]))
            frame = sender.recv(1024)
            self.assertEqual(frame[:10], b'PAY_LOAD_1')
            self.assertEqual(int.from_bytes(frame[10:14], 'big'), len(frame) - 14)
            response = json.loads(frame[14:])
            self.assertEqual(response, dict(account='', open_Id='', channel=1, id=87654321, type='1',
                service_id='com.vivo.share.CONNECT_PC', deviceName=identity['deviceName'],
                target_id=identity['deviceId'], bytes=[3]))
            self.assertEqual(sender.recv(1), b'')
        self.assert_safe()

    async def test_control_answer_waits_for_transfer_or_first_refused_connection(self):
        self.control()
        for refused in (False, True):
            self.observe()
            self.accept.return_value, phone = self.peer(fixture())
            phone.setblocking(False)

            async def receive(*args, on_refused, **kwargs):
                with self.assertRaises(BlockingIOError):
                    phone.recv(1024)
                if refused:
                    await on_refused()
                    await on_refused()
                await asyncio.sleep(.01)
                if not refused:
                    with self.assertRaises(BlockingIOError):
                        phone.recv(1024)
                return True

            with patch('vivo_receive.receive_share', receive):
                await self.app.accept(self.token(), allow_offer=True)
            phone.settimeout(1)
            self.assertEqual(json.loads(phone.recv(2048)[14:])['bytes'], [3])
            self.assertEqual(phone.recv(1), b'')

    async def test_two_consecutive_openings_reuse_tcp_after_mac_closes_first(self):
        # socketpair does not exercise TCP TIME_WAIT. Stand in for the phone on
        # the same loopback address, keeping its socket open until the Mac closes.
        host = '127.0.0.1'
        link = LANAddress('lo0', host, ipaddress.ip_network('127.0.0.0/8'))
        with socket.socket() as free:
            free.bind((host, 0))
            endpoint = free.getsockname()
        self.enterContext(patch.object(native, '_CONTROL', endpoint[1]))
        self.enterContext(patch.object(native, '_link', return_value=link))
        self.enterContext(patch.object(native, '_source', side_effect=lambda ip, *_: ip == host))
        self.interfaces.return_value = [link]
        receive = self.enterContext(patch('vivo_receive.receive_share', new_callable=AsyncMock))

        def connect_when_advertised(packet, target):
            self.assertEqual(target, (host, 2200))
            phone.connect(endpoint)
            phone.sendall(fixture())
            return len(packet)

        self.udp.sendto.side_effect = connect_when_advertised
        for _ in range(2):
            with socket.socket() as phone:
                phone.settimeout(2)
                self.app._observe(QUERY, (host, 2200), link, [link])
                async with asyncio.timeout(3):
                    await self.app.accept(self.app._queries[host].token, allow_offer=True)
                self.assertEqual(self.codes()[-2:], ['waiting', 'connecting'])
                with phone.makefile('rb') as stream:
                    ack = stream.read()
                self.assertEqual(json.loads(ack[14:])['bytes'], [3])
        self.assertEqual(receive.await_count, 2)
        # An active listener still owns its port. No discovery reply in that case.
        with socket.socket() as owner:
            owner.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            owner.bind(endpoint)
            owner.listen(1)
            self.app._observe(QUERY, (host, 2200), link, [link])
            await self.app.accept(self.app._queries[host].token, allow_offer=True)
            self.assertEqual(self.codes()[-1], 'port_busy')
        self.assertEqual(self.udp.sendto.call_count, 2)

    async def test_an_opening_cannot_redirect_or_authorize_itself(self):
        self.control()
        receive = self.enterContext(patch('vivo_receive.receive_share', new_callable=AsyncMock))
        for frame, permission, outcome in (
                (fixture(extra_info='{"port":443}'), True, 'unsupported_port'),
                (fixture(extra_info='{"port":"8085"}'), True, 'unsupported_port'),
                (fixture(extra_info='{"port":8079}'), True, 'unsupported_port'),
                (fixture(extra_info='{"port":8082,"port":8083}'), True, 'invalid'),
                (fixture(extra_info='{"port":"8081"}', target_id='123abc'), True, 'mismatch'),
                (fixture(extra_info='{"port":"8082"}', service_id=SUITE), True, 'invalid'),
                (fixture(target_id='123abc'), True, 'mismatch'),
                (fixture(bytes=[3]), True, 'invalid'),
                (fixture(service_id=SUITE), True, 'invalid'),
                (fixture(), 'true', 'request_no_port')):
            self.observe()
            self.accept.return_value, sender = self.peer(frame)
            await self.app.accept(self.token(), allow_offer=permission)
            self.assertEqual(self.codes()[-1], outcome)
            self.assertEqual(sender.recv(1), b'')
        receive.assert_not_awaited()
        self.assert_safe()

    async def test_selection_expires_and_cannot_follow_rotated_identity(self):
        self.observe()
        token = self.token()
        self.observe()
        self.assertEqual(self.token(), token)
        self.observe(QUERY.replace(b'abc123', b'123abc'))
        replacement = self.token()
        self.assertNotEqual(token, replacement)
        await self.app.accept(token)
        self.clock.monotonic.return_value += native._TTL
        await self.app.accept(replacement)
        self.assertEqual(self.codes(), ['expired', 'expired'])
        self.udp.sendto.assert_not_called()
        self.assertFalse(self.app._queries)

    async def test_query_is_limited_to_share_on_a_single_private_link(self):
        for host in ['0.0.0.0', LINK.address, '192.168.88.0', '192.168.88.255', '192.168.89.1', 'fd00::1']:
            self.observe(sender=(host, 2200))
        self.observe(sender=(IP, 1))
        self.observe(QUERY.replace(b'CONNECT_PC', b'OTHER'))
        self.observe(QUERY + b'x')
        self.assertEqual(self.events, [])
        for interface, address, mask in [('utun4', IP, LINK.network), ('bridge0', IP, LINK.network),
                ('en0', '203.0.113.5', ipaddress.ip_network('203.0.113.0/24'))]:
            self.assertIsNone(native._link([LANAddress(interface, address, mask)]))
        self.assertIsNone(native._link([LINK, LANAddress('en1', '192.168.88.4', LINK.network)]))
        for suffix in range(30, 50):
            self.observe(sender=(f'192.168.88.{suffix}', 2200))
        self.assertEqual(len(self.app._queries), native._MAX_CANDIDATES)
        self.udp.sendto.assert_not_called()
        self.assert_safe()

    async def test_changed_route_and_conflicts_do_not_leak_name(self):
        self.control()
        self.observe()
        self.interfaces.return_value = []
        await self.app.accept(self.token())
        self.assertEqual(self.codes(), ['expired'])
        self.interfaces.return_value = [LINK]
        for exc, code in ((OSError(errno.EADDRINUSE, 'private'), 'port_busy'),
                          (PermissionError('private'), 'permission')):
            self.observe()
            self.server.bind.side_effect = exc
            await self.app.accept(self.token())
            self.assertEqual(self.codes()[-1], code)
        self.udp.sendto.assert_not_called()
        self.assert_safe()

    async def test_prompts_cannot_start_when_disabled_trusted_only_or_busy(self):
        for key in ['trusted_only', 'busy']:
            self.observe()
            token = self.token()
            setattr(self.app.engine, key, True)
            self.app.sync(enabled=True)
            self.observe()
            await self.app.accept(token)
            self.assertFalse(self.app._queries)
            setattr(self.app.engine, key, False)
            self.app.sync(enabled=True)
        self.app.sync(enabled=False)
        self.observe()
        self.assertFalse(self.app._queries)
        self.udp.sendto.assert_not_called()

    async def test_cancel_waiting_disposes_server_and_refuses_concurrent_request(self):
        self.control()
        self.observe()
        reached = asyncio.Event()
        async def wait(server):
            reached.set()
            await asyncio.Future()
        self.accept.side_effect = wait
        token = self.token()
        task = asyncio.create_task(self.app.accept(token))
        async with asyncio.timeout(3):
            await reached.wait()
            await self.app.accept(token)
            self.app.sync(enabled=False)
            await task
        self.assertEqual(self.codes(), ['waiting', 'stopped'])
        self.assertFalse(self.app._queries)
        self.udp.sendto.assert_called_once()
        self.server.close.assert_called_once()

    async def test_timeout_and_replay(self):
        self.control()
        self.observe()
        token = self.token()
        self.accept.side_effect = TimeoutError
        await self.app.accept(token)
        await self.app.accept(token)
        self.assertEqual(self.codes(), ['waiting', 'timeout', 'expired'])
        self.udp.sendto.assert_called_once()
        self.server.close.assert_called_once()

    async def test_pc_suite_hold_releases_receive_and_picker_before_ack(self):
        import engine
        model = engine.Engine()
        opened = asyncio.Queue()
        records = []

        async def listen(epoch=None):
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(('127.0.0.1', 0))
                opened.put_nowait((epoch, sock.getsockname()))
                try:
                    await asyncio.Future()
                finally:
                    await asyncio.sleep(0)
                    records.append('close')

        def record(event, **fields):
            if event == 'vivo_released':
                records.append(fields['token'])

        self.enterContext(patch.object(engine, 'emit', side_effect=record))
        self.enterContext(patch.object(model.vivo, '_watch', listen))
        self.enterContext(patch.object(model.vivo, '_search', listen))
        await model.command(dict(command='vivo_hold', value=True))
        await model.command(dict(command='enabled', value=True))
        await model.command(dict(command='configure', destination='/tmp'))
        for value in (0, None, 'false'):
            await model.command(dict(command='vivo_hold', value=value, release='invalid'))
        self.assertFalse(model.vivo.enabled)
        task = asyncio.create_task(model.vivo.run())
        epochs = []
        try:
            async with asyncio.timeout(3):
                for token in ('receive', 'picker1', 'picker2'):
                    if token == 'picker1':
                        await model.command(dict(command='scan', value=True))
                        self.assertIsNone(model._vivo_search())
                    await model.command(dict(command='vivo_hold', value=False))
                    epoch, address = await opened.get()
                    epochs.append(epoch)
                    await model.command(dict(command='vivo_hold', value=True, release=token))
                    self.assertEqual(records[-2:], ['close', token])
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as owner:
                        owner.bind(address)
                    self.assertTrue(opened.empty())
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertIsNone(epochs[0])
        self.assertGreater(epochs[2], epochs[1])
        self.assertNotIn('invalid', records)

    async def test_engine_dispatch_and_receive_lifecycle(self):
        import engine
        events = []
        self.enterContext(patch.object(engine, 'emit', side_effect=lambda event, **fields: events.append((event, fields))))
        model = engine.Engine()
        self.assertFalse(model.vivo.enabled)
        # Never launch the actual engine workers, radio, or UDP listener.
        await model.command(dict(command='enabled', value=True))
        self.assertFalse(model.vivo.enabled)
        await model.command(dict(command='configure', destination='/tmp'))
        self.assertTrue(model.vivo.enabled)
        for command in ('scan', 'observer_sleep'):
            await model.command(dict(command=command, value=True))
            self.assertFalse(model.vivo.enabled)
            await model.command(dict(command=command, value=False))
            self.assertTrue(model.vivo.enabled)
        await model.command(dict(command='configure', trusted_only=True))
        self.assertFalse(model.vivo.enabled)
        await model.command(dict(command='configure', destination='/tmp', trusted_only=False))
        self.assertTrue(model.vivo.enabled)
        model.session = {'id': 'busy'}
        model.read_state()
        self.assertFalse(model.vivo.enabled)
        model.session = None
        model.read_state()
        self.assertTrue(model.vivo.enabled)
        self.control()
        model.vivo._udp = self.udp
        model.vivo._observe(QUERY, SOURCE, LINK, [LINK])
        candidates = events[-1][1]['candidates']
        self.accept.return_value, sender = self.peer(fixture())
        await model.command(dict(command='vivo_accept', id=candidates[0]['id']))
        self.accept.assert_not_called()
        with patch('vivo_receive.receive_share', new=AsyncMock(return_value=False)) as offer:
            await model.command(dict(command='vivo_accept', id=candidates[0]['id'], allow_offer=True))
            offer.assert_awaited_once()
        self.assertEqual(sender.recv(1), b'')
        self.assertIn(('vivo_progress', {'code': 'connecting'}), events)
        self.assertFalse(any(event in ('transfer', 'error') for event, fields in events))
        self.assertIsNone(model.session)
        self.assertFalse(model.outgoing)
        await model.command(dict(command='enabled', value=False))
        self.assertFalse(model.vivo.enabled)

    async def test_watch_problem_is_coalesced(self):
        self.app._watch_failed('port_busy')
        self.clock.monotonic.return_value += 60
        self.app._watch_failed('port_busy')
        self.app._watch_failed('permission')
        self.assertEqual([fields['detail'] for event, fields in self.events if event == 'diagnostic'],
                         ['vivo_native_port_busy', 'vivo_native_permission'])
        self.assertEqual(self.listener_codes(), ['port_busy', 'permission'])
        self.assertEqual(self.codes(), [])

    async def test_watch_retries_missing_route_and_bind_failures_then_receives(self):
        self.app._udp = None
        self.interfaces.side_effect = [[], [], [LINK], [LINK], [LINK]]
        listener = self.enterContext(patch.object(native, '_listener', side_effect=[
            OSError(errno.EADDRINUSE, 'private'), PermissionError('private'), self.udp]))
        # Record the backoff separately from the receive timeout. No wall
        # clock assumptions about how quickly the thread pool starts.
        retry = self.enterContext(patch.object(native, '_WATCH_RETRY'))
        retry.__len__.return_value = 3
        retry.__getitem__.return_value = 0.001
        waiting = asyncio.Event()

        async def receive(sock, size):
            self.assertIs(sock, self.udp)
            if not self.app._queries:
                return QUERY, SOURCE
            waiting.set()
            await asyncio.Future()

        self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_recvfrom', side_effect=receive))
        run = asyncio.create_task(self.app.run())
        try:
            async with asyncio.timeout(3):
                await waiting.wait()
            self.assertEqual([c.args[0] for c in retry.__getitem__.call_args_list], [0, 1, 2, 2])
            self.assertEqual(listener.call_count, 3)
            self.assertEqual(self.interfaces.call_count, 5)
            self.assertIs(self.app._udp, self.udp)
            self.assertEqual(self.listener_codes(), ['unavailable', 'port_busy', 'permission', 'ready'])
            self.assertEqual([fields['detail'] for event, fields in self.events if event == 'diagnostic'],
                             ['vivo_native_unavailable', 'vivo_native_port_busy', 'vivo_native_permission',
                              'vivo_native_ready', 'vivo_native_query'])
            self.assertEqual(self.app._queries[IP].expires, self.clock.monotonic() + 15)
            self.assertEqual(self.codes(), [])
            self.udp.sendto.assert_not_called()
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        self.udp.close.assert_called_once()
        self.assert_safe()

    async def test_watch_rebinds_changed_route_without_retry_delay_or_old_selection(self):
        self.app._udp = None
        self.enterContext(patch.object(native, '_WATCH_RETRY', (60,)))
        self.enterContext(patch.object(native, '_LINK_REFRESH', 2))
        new = LANAddress('en1', '192.168.88.8', LINK.network)
        self.interfaces.side_effect = [[LINK], [new], [new]]
        old_socket, new_socket = self.udp, Mock()
        listener = self.enterContext(patch.object(native, '_listener', side_effect=[old_socket, new_socket]))
        previous = []
        ready = asyncio.Event()

        async def receive(sock, size):
            if sock is old_socket:
                if not self.app._queries:
                    return QUERY, SOURCE
                previous.append(self.token())
                self.clock.monotonic.return_value += 2
                raise TimeoutError
            if not self.app._queries:
                self.assertTrue(old_socket.close.called)
                return QUERY, SOURCE
            ready.set()
            await asyncio.Future()

        self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_recvfrom', side_effect=receive))
        run = asyncio.create_task(self.app.run())
        try:
            async with asyncio.timeout(3):
                await ready.wait()
            self.assertEqual([c.args[0] for c in listener.call_args_list], [LINK, new])
            self.assertEqual(self.listener_codes(), ['ready', 'ready'])
            self.assertEqual(self.app._queries[IP].link, new)
            self.assertNotEqual(self.token(), previous[0])
            self.assertEqual([len(item['candidates']) for event, item in self.events
                              if event == 'vivo_candidates'], [1, 0, 1])
            await self.app.accept(previous[0])
            self.assertEqual(self.codes(), ['expired'])
            old_socket.sendto.assert_not_called()
            new_socket.sendto.assert_not_called()
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        self.assertIsNone(self.app._udp)
        self.assert_safe()

    async def test_watch_wake_interrupts_backoff_and_picker_error_does_not_change_listener(self):
        self.app._udp = None
        self.enterContext(patch.object(native, '_WATCH_RETRY', (60,)))
        self.interfaces.side_effect = [[], [LINK], [LINK]]
        listener = self.enterContext(patch.object(native, '_listener', side_effect=[
            OSError(errno.EADDRINUSE, 'private'), self.udp]))
        signals = asyncio.Queue()
        self.app.engine.scan_diagnostic = signals.put_nowait

        async def pending(*_):
            signals.put_nowait('listening')
            await asyncio.Future()

        self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_recvfrom', side_effect=pending))
        run = asyncio.create_task(self.app.run())
        try:
            async with asyncio.timeout(3):
                while not self.listener_codes():
                    await asyncio.sleep(0)
                self.assertEqual(self.listener_codes(), ['unavailable'])
                self.app._searching = lambda: 1
                self.app.sync(enabled=False)
                self.assertEqual(await signals.get(), 'lan_vivo_port_busy')
                self.assertEqual(await signals.get(), 'lan_vivo_search_failed')
                self.assertEqual(self.listener_codes(), ['unavailable'])
                self.app._searching = lambda: None
                self.app.sync(enabled=True)
                self.assertEqual(await signals.get(), 'listening')
            self.assertEqual(listener.call_count, 2)
            self.assertEqual(self.listener_codes(), ['unavailable', 'ready'])
            self.assertEqual(self.codes(), [])
            self.udp.sendto.assert_not_called()
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        self.assert_safe()

    def test_picker_classifies_connected_services_without_treating_a_pc_as_a_phone(self):
        for family in ('mobile', 'pad'):
            for services, suffix in ((SHARE, 'share_only'), (SUITE, 'pcsuite'),
                                     (SHARE + '--' + SUITE, 'pc_share')):
                self.assertEqual(classify_picker_reply(mobile_reply(family, services)), family + '_' + suffix)
        good = mobile_reply()
        for packet in (QUERY, mobile_reply('pc'), mobile_reply(services='X' + SHARE),
                       mobile_reply(services=''), mobile_reply(services=SHARE + '--' + SHARE),
                       mobile_reply(services=SHARE + '--'), good + good, good[:-1], b'\xff', b'x' * 4097):
            self.assertIsNone(classify_picker_reply(packet))
        for invalid in ('abc123', '', '02abcde1234\n', '11aabbccddee', None):
            with self.assertRaises(ValueError):
                pc_search_packet(invalid)

    async def test_picker_closing_before_probe_cancels_it_and_returns_to_receive(self):
        self.enterContext(patch.object(native, '_PROBE_DELAY', 5))
        self.app._udp = None
        generation = 1
        seen = []
        self.app.engine.scan_diagnostic = seen.append
        self.app._searching = lambda: generation
        self.app.sync(enabled=False)
        sockets = [Mock(), Mock(), Mock()]
        for sock in sockets:
            sock.sendto.side_effect = lambda data, addr: len(data)
        listener = self.enterContext(patch.object(native, '_listener', side_effect=sockets))
        waiting = asyncio.Queue()
        invalid = mobile_reply('pad', SUITE)
        replies = iter([(invalid, (IP, 2201)), (invalid, ('192.168.87.4', 2200)),
                        (invalid, (LINK.address, 2200)), (QUERY, SOURCE), (mobile_reply(), SOURCE)])

        async def receive(sock, size):
            if sock == sockets[0]:
                datagram = next(replies, None)
                if datagram is not None:
                    return datagram
            waiting.put_nowait(sock)
            await asyncio.Future()

        self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_recvfrom', side_effect=receive))
        run = asyncio.create_task(self.app.run())
        try:
            async with asyncio.timeout(3):
                packets = []
                for i, sock in enumerate(sockets[:2]):
                    self.assertIs(await waiting.get(), sock)
                    self.app.sync(enabled=False)
                    self.assertEqual(listener.call_count, i + 1)
                    self.assertFalse(self.app._queries)
                    self.assertIsNone(self.app._udp)
                    sock.sendto.assert_called_once()
                    packet, target = sock.sendto.call_args.args
                    self.assertEqual(target, ('239.255.255.250', 2200))
                    self.assertRegex(packet, rb'^M-SEARCH \* HTTP/1\.1\r\nopenId:\r\ndeviceId:02[0-9a-f]{10}'
                                             rb'\r\nService:com\.vivo\.pcsuite\.SERVICE--com\.vivo\.share\.CONNECT_PC\r\n\r\n$')
                    packets.append(packet)
                    generation = 2 if i == 0 else None
                    self.app.sync(enabled=generation is None)
                self.assertNotEqual(*packets)
                self.assertIs(await waiting.get(), sockets[2])
                self.assertTrue(all(sock.close.called for sock in sockets[:2]))
                sockets[2].sendto.assert_not_called()
                self.assertEqual(seen, ['lan_vivo_search', 'lan_vivo_mobile_share_only', 'lan_vivo_search'])
                self.assert_safe()
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)

    def open_picker(self, receive):
        self.app._udp = None
        self.generation = 1
        self.seen = []
        self.app.engine.scan_diagnostic = self.seen.append
        self.app._searching = lambda: self.generation
        self.app.sync(enabled=False)
        self.enterContext(patch.object(native, '_PROBE_DELAY', 0.01))
        self.enterContext(patch.object(native, '_listener', return_value=self.udp))
        self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_recvfrom', side_effect=receive))

    async def picker_responses(self, *responses, after_probe=False):
        pending = iter(responses)

        async def receive(sock, size):
            if after_probe and self.udp.sendto.call_count == 1:
                await asyncio.Future()
            if reply := next(pending, None):
                return reply
            raise TimeoutError

        self.open_picker(receive)
        await self.app._search(1)
        return self.app.rows()

    def record_target(self, *, phone=IP, **fields):
        identity = native.picker_reply(mobile_reply(services=SUITE, **fields))[2]
        pc_id = self.udp.sendto.call_args_list[0].args[0].split(b'deviceId:')[1].split(b'\r\n')[0].decode()
        self.app._record_target(identity, phone, LINK, self.generation, pc_id)

    async def test_picker_permission_failure_reports_cause_without_selectable_candidates(self):
        self.open_picker(AsyncMock())
        signals = asyncio.Queue()
        self.app.engine.scan_diagnostic = signals.put_nowait
        with patch.object(native, '_listener', side_effect=PermissionError('private')):
            run = asyncio.create_task(self.app.run())
            try:
                self.assertEqual(await asyncio.wait_for(signals.get(), 2), 'lan_vivo_denied')
                self.assertEqual(await asyncio.wait_for(signals.get(), 2), 'lan_vivo_search_failed')
                self.assertEqual(self.app.rows(), [])
                self.udp.sendto.assert_not_called()
                self.assert_safe()
            finally:
                run.cancel()
                await asyncio.gather(run, return_exceptions=True)

    async def test_suite_picker_rows_are_temporary_not_trusted_or_routable_from_payload(self):
        packet = mobile_reply(services=SUITE, ip='192.168.88.100', address='10.0.0.3')
        row, = await self.picker_responses((packet, SOURCE), (packet, SOURCE))
        self.assertRegex(row['id'], r'^vivo:[a-f0-9]{32}\Z')
        self.assertEqual(row, dict(id=row['id'], address=IP, name='携帯', kind='phone', brand='vivo'))
        self.app.engine.publish_peers.assert_called_once()
        self.assertFalse(self.app._queries)
        self.assertFalse(self.events)
        target = self.app.select(row['id'])
        query = self.udp.sendto.call_args_list[0].args[0]
        self.assertEqual(query, pc_search_packet(target.pc_id))
        self.assertEqual((target.sender, target.phone, target.link), ('abc123', IP, LINK))
        self.assertNotIn(IP, repr(target))
        self.assertIsNone(self.app.select(IP))
        self.assertIsNone(self.app.select('abc123'))
        self.clock.monotonic.return_value += 4
        self.record_target()
        self.assertEqual(self.app.rows(), [row])
        self.assertTrue(await self.app.valid_target(target))
        monitor = self.app._target_monitor
        self.assertTrue(self.app.take(target))
        self.assertFalse(self.app.take(target))
        self.assertFalse(await self.app.valid_target(target))
        self.record_target()
        self.record_target(phone='192.168.88.33', deviceId='ABC123')
        self.record_target(deviceId='bbbbbb')
        self.assertFalse(self.app.rows())
        self.assertIsNone(self.app._target_monitor)
        await asyncio.sleep(0)
        self.assertTrue(monitor.done())
        self.generation += 1
        self.app.sync(enabled=False)
        self.record_target()
        fresh, = self.app.rows()
        self.assertNotEqual(fresh['id'], row['id'])
        self.assertIsNone(self.app.select(row['id']))
        self.assert_safe()

    async def test_picker_compat_probe_keeps_identity_and_uses_only_the_observed_route(self):
        sender = '00aAbBcC1234'
        packet = mobile_reply(services=SUITE + '--com.private.LanExtra', exposed='probe',
                              version=5, port=45221, deviceId=sender, deviceName='  ',
                              ip='192.168.88.100', address='10.0.0.3')
        row, = await self.picker_responses((packet, SOURCE), (packet, SOURCE), after_probe=True)
        self.assertEqual(row, dict(id=row['id'], address=IP, brand='vivo', kind='phone', name='vivo'))
        self.assertRegex(row['id'], r'^vivo:[a-f0-9]{32}\Z')
        self.app.engine.publish_peers.assert_called_once()
        target = self.app.select(row['id'])
        self.assertEqual((target.phone, target.sender, target.link), (IP, sender, LINK))
        self.assertIsNone(self.app.select(sender))
        self.assertEqual(self.udp.sendto.call_args_list[0].args[0], pc_search_packet(target.pc_id))
        self.assertTrue(await self.app.valid_target(target))
        # Observe the connect attempt without making a network connection.
        with patch.object(vivo_request, 'socket') as api, \
                patch.object(vivo_request, 'bind_interface') as bind, \
                patch.object(asyncio.get_running_loop(), 'sock_connect', side_effect=ConnectionRefusedError) as connect:
            with self.assertRaises(ConnectionRefusedError):
                await vivo_request._connect(target)
            sock = api.socket.return_value
            bind.assert_called_once_with(sock, LINK.interface)
            sock.bind.assert_called_once_with((LINK.address, 0))
            connect.assert_awaited_once_with(sock, (IP, 10191))
        self.assertTrue(self.app.take(target))
        self.assertFalse(self.app.take(target))
        self.assertEqual(self.seen[:2], ['lan_vivo_search', 'lan_vivo_probe'])
        for suffix in ('mobile_pcsuite', 'probe_reply', 'compat_services', 'compat_id',
                       'compat_port', 'compat_version', 'compat_name', 'candidates_1'):
            self.assertEqual(self.seen.count('lan_vivo_' + suffix), 1, self.seen)
        self.assertFalse(self.events)
        for private in (sender, sender.lower(), row['id'], target.pc_id, IP, LINK.address,
                        '192.168.88.100', '10.0.0.3', '45221', 'private', SUITE):
            self.assertNotIn(private, repr(self.seen))

    async def test_picker_mixed_probe_rows_exclude_invalid_ids_share_only_and_pcs(self):
        name = '测试 👩\u200d💻'
        good = mobile_reply(services=SUITE, exposed='probe', deviceName=name)
        invalid = mobile_reply(services=SUITE, exposed='probe', deviceId='private\nID')
        responses = [
            (invalid, ('192.168.88.40', 2200)),
            (mobile_reply('pc', SUITE, deviceId='def123'), ('192.168.88.41', 2200)),
            (good, SOURCE),
            (mobile_reply(services=SHARE, deviceId='def456'), ('192.168.88.42', 2200)),
            (invalid, ('192.168.88.40', 2200)),
            (good, SOURCE),
        ]
        row, = await self.picker_responses(*responses, after_probe=True)
        self.assertEqual((row['name'], row['address']), (name, IP))
        self.assertEqual(self.app.select(row['id']).sender, 'abc123')
        self.app.engine.publish_peers.assert_called_once()
        for suffix in ('mobile_pcsuite', 'mobile_share_only', 'probe_reply', 'drop_id',
                       'compat_name', 'candidates_1'):
            self.assertEqual(self.seen.count('lan_vivo_' + suffix), 1, self.seen)
        self.assertFalse(self.events)
        for private in ('abc123', 'def123', 'def456', '测试', 'private', '192.168.', row['id']):
            self.assertNotIn(private, repr(self.seen))

    async def test_picker_extra_share_service_withdraws_handle_until_matching_suite_probe(self):
        fields = dict(deviceId='AbCdEf123456', deviceName='测试手机')
        probe = mobile_reply(services=SUITE, exposed='probe', **fields)
        notice = mobile_reply(services=SHARE + '--com.other.extra', exposed='exposed', **fields)
        snapshots = []
        self.app.engine.publish_peers.side_effect = lambda: snapshots.append(self.app.rows())
        current, = await self.picker_responses(
            (probe, SOURCE), (notice, SOURCE), (notice, SOURCE),
            (mobile_reply(services=SUITE, exposed='exposed', **fields), SOURCE),
            (probe, SOURCE), after_probe=True)
        initial, withdrawn, renewed = snapshots
        self.assertEqual(withdrawn, [])
        self.assertEqual(renewed, [current])
        self.assertNotEqual(initial[0]['id'], current['id'])
        self.assertIsNone(self.app.select(initial[0]['id']))
        self.assertEqual(self.app.select(current['id']).sender, fields['deviceId'])
        self.assertIn('lan_vivo_withdrawn', self.seen)
        self.assertIn('lan_vivo_mobile_share_only', self.seen)

    async def test_picker_excludes_wrong_source_unusable_profiles_and_conflicting_replies(self):
        packet = mobile_reply(services=SUITE)
        bad_sources = [(IP, 2201), ('10.0.0.1', 2200), (LINK.address, 2200),
                       ('192.168.88.0', 2200), ('192.168.88.255', 2200)]
        self.assertFalse(await self.picker_responses(*[(packet, source) for source in bad_sources],
                                                    (mobile_reply(), SOURCE),
                                                    (mobile_reply(services=SUITE, deviceId='A' * 129), SOURCE)))
        self.app.engine.publish_peers.assert_not_called()
        self.assertIsNone(self.app._target_monitor)
        self.assertIn('lan_vivo_candidates_0', self.seen)
        self.assertFalse(await self.picker_responses((packet, SOURCE), (mobile_reply(), SOURCE),
                                                    (packet, SOURCE)))
        self.assertEqual(self.app.engine.publish_peers.call_count, 2)
        self.assertIsNone(self.app._target_monitor)
        self.assertIn('lan_vivo_withdrawn', self.seen)
        self.assertIn('lan_vivo_drop_used', self.seen)

    async def test_picker_rejects_changed_identity_address_and_replay_in_same_epoch(self):
        await self.picker_responses()
        for change in (dict(deviceId='def456'), dict(deviceName='other'),
                       dict(phone='192.168.88.33'), dict(kind='pad')):
            with self.subTest(change=change):
                self.generation += 1
                self.app.sync(enabled=False)
                self.record_target()
                target = self.app.select(self.app.rows()[0]['id'])
                self.record_target(**change)
                self.record_target()
                self.assertFalse(self.app.rows())
                self.assertFalse(await self.app.valid_target(target))
                self.assertFalse(self.app.take(target))
                self.assertIsNone(self.app._target_monitor)

    async def test_picker_expiry_clears_rows_and_monitor_without_a_new_packet(self):
        self.enterContext(patch.object(native, '_TARGET_REFRESH', 0.01))
        row, = await self.picker_responses((mobile_reply(services=SUITE), SOURCE))
        monitor = self.app._target_monitor
        target = self.app.select(row['id'])
        self.clock.monotonic.return_value = target.expires
        async with asyncio.timeout(1):
            await monitor
        self.assertFalse(self.app.rows())
        self.assertIsNone(self.app.select(row['id']))
        self.assertIsNone(self.app._target_monitor)
        self.assertEqual(self.app.engine.publish_peers.call_count, 2)

    async def test_picker_invalidates_all_rows_on_network_change_or_shutdown_during_recheck(self):
        await self.picker_responses()
        other = LANAddress('en1', '192.168.88.8', LINK.network)
        for change in ('close', 'missing', 'ambiguous', 'changed', 'denied', 'busy', 'sleep', 'trusted'):
            with self.subTest(change=change):
                self.generation = (self.generation or 0) + 1
                self.app.sync(enabled=False)
                self.record_target()
                self.record_target(phone='192.168.88.33', deviceId='def456')
                self.assertEqual(len(self.app.rows()), 2)
                target = self.app.select(self.app.rows()[0]['id'])
                monitor = self.app._target_monitor

                def refresh():
                    if change == 'denied':
                        raise PermissionError()
                    if change == 'close':
                        self.generation = None
                    elif change in ('busy', 'sleep', 'trusted'):
                        key = dict(busy='busy', sleep='_observer_sleep', trusted='trusted_only')[change]
                        setattr(self.app.engine, key, True)
                    return dict(missing=[], ambiguous=[LINK, other], changed=[other]).get(change, [LINK])

                self.interfaces.side_effect = refresh
                self.assertFalse(await self.app.valid_target(target))
                self.assertFalse(self.app.take(target))
                self.assertFalse(self.app.rows())
                self.record_target()
                self.assertFalse(self.app.rows())
                await asyncio.sleep(0)
                self.assertTrue(monitor.done())
                self.app.engine.busy = self.app.engine.trusted_only = self.app.engine._observer_sleep = False
                self.app.sync(enabled=True)

    async def test_picker_limits_unverified_rows_per_epoch(self):
        await self.picker_responses()
        for i in range(native._MAX_CANDIDATES + 2):
            self.record_target(phone=f'192.168.88.{50 + i}', deviceId=f'{i:06x}')
        self.assertEqual(len(self.app.rows()), native._MAX_CANDIDATES)
        self.assertTrue(self.app.take(self.app.select(self.app.rows()[0]['id'])))
        self.record_target()
        self.assertEqual(len(self.app.rows()), native._MAX_CANDIDATES - 1)
        monitor = self.app._target_monitor
        self.generation = None
        self.app.sync(enabled=True)
        await asyncio.sleep(0)
        self.assertTrue(monitor.done())
        self.assertIsNone(self.app._target_monitor)
        self.assertFalse(self.app.rows() or self.app._used)

    async def test_picker_query_then_one_scan_only_notice_and_no_implicit_approval(self):
        early = iter([(mobile_reply('pad', SUITE), SOURCE)])
        probe = mobile_reply(exposed='probe')
        late = iter([(probe, (IP, 2201)), (probe, (LINK.address, 2200)),
                     (probe, ('10.0.0.1', 2200)), (mobile_reply('pc', exposed='probe'), SOURCE),
                     (mobile_reply(exposed='exposed'), SOURCE), (probe, SOURCE)])

        async def receive(sock, size):
            if self.udp.sendto.call_count == 1:
                if reply := next(early, None):
                    return reply
                await asyncio.Future()
            if reply := next(late, None):
                return reply
            self.generation = None
            return probe, SOURCE

        self.open_picker(receive)
        async with asyncio.timeout(2):
            await self.app._search(1)
        self.assertEqual(self.interfaces.call_count, 2)
        self.assertEqual(self.udp.sendto.call_count, 2)
        (query, dest), (notice, second_dest) = [call.args for call in self.udp.sendto.call_args_list]
        self.assertEqual(dest, ('239.255.255.250', 2200))
        self.assertEqual(second_dest, dest)
        pc_id = query.split(b'deviceId:')[1].split(b'\r\n')[0].decode()
        self.assertEqual(query, pc_search_packet(pc_id))
        fields = json.loads(base64.b64decode(notice.partition(b'compatGsonStr:')[2]))
        self.assertEqual(fields['deviceId'], pc_id)
        self.assertEqual(fields['deviceName'], 'anDrop')
        self.assertEqual((fields['serviceRecord'], fields['port']), ('ONLY_SCAN_EXPOSEDMSG', 0))
        self.assertEqual(self.seen, ['lan_vivo_search', 'lan_vivo_pad_pcsuite', 'lan_vivo_candidates_1',
                                     'lan_vivo_probe', 'lan_vivo_mobile_share_only', 'lan_vivo_drop_conflict',
                                     'lan_vivo_candidates_0', 'lan_vivo_probe_reply'])
        self.udp.close.assert_called_once()
        self.assertFalse(self.app._queries)
        self.assertFalse(self.events)

    async def test_picker_probe_rechecks_eligibility_after_refresh(self):
        async def receive(sock, size):
            await asyncio.Future()

        self.open_picker(receive)
        for condition in ('busy', 'trusted_only', '_observer_sleep', 'closed', 'new_epoch',
                          'new_address', 'ambiguous', 'missing', 'unavailable'):
            with self.subTest(condition=condition):
                self.generation = 1
                self.udp.reset_mock()
                self.seen.clear()
                self.interfaces.reset_mock()

                def refresh():
                    if self.interfaces.call_count == 1:
                        return [LINK]
                    other = LANAddress('en0', '192.168.88.8', LINK.network)
                    if condition == 'new_address':
                        return [other]
                    if condition == 'ambiguous':
                        return [LINK, other]
                    if condition == 'missing':
                        return []
                    if condition == 'unavailable':
                        raise PermissionError
                    if condition in ('closed', 'new_epoch'):
                        self.generation = None if condition == 'closed' else 2
                    else:
                        setattr(self.app.engine, condition, True)
                    return [LINK]

                self.interfaces.side_effect = refresh
                async with asyncio.timeout(2):
                    await self.app._search(1)
                self.udp.sendto.assert_called_once()
                self.udp.close.assert_called_once()
                failed = condition in ('new_address', 'ambiguous', 'missing', 'unavailable')
                self.assertEqual(self.seen, ['lan_vivo_search'] + (['lan_vivo_probe_failed'] if failed else []))
                self.app.engine.busy = self.app.engine.trusted_only = self.app.engine._observer_sleep = False

    async def test_picker_probe_send_failure_still_allows_service_discovery(self):
        async def receive(sock, size):
            if self.udp.sendto.call_count == 1:
                await asyncio.Future()
            if self.seen[-1] == 'lan_vivo_probe_failed':
                return mobile_reply(), SOURCE
            self.generation = None
            return QUERY, SOURCE

        self.open_picker(receive)
        for error in (False, True):
            self.generation = 1
            self.seen.clear()
            self.udp.reset_mock()

            def send(data, target):
                if self.udp.sendto.call_count == 1:
                    return len(data)
                if error:
                    raise PermissionError
                return 0

            self.udp.sendto.side_effect = send
            async with asyncio.timeout(2):
                await self.app._search(1)
            self.assertEqual(self.udp.sendto.call_count, 2)
            self.assertEqual(self.seen, ['lan_vivo_search', 'lan_vivo_probe_failed',
                                         'lan_vivo_mobile_share_only'])

    async def test_no_probe_if_query_failed_or_search_deadline_passed(self):
        async def receive(sock, size):
            await asyncio.Future()

        self.open_picker(receive)
        self.udp.sendto.side_effect = None
        self.udp.sendto.return_value = 0
        await self.app._search(1)
        self.assertEqual(self.seen, ['lan_vivo_search_failed'])
        self.udp.sendto.assert_called_once()

        self.udp.reset_mock()
        self.udp.sendto.side_effect = lambda data, addr: len(data)
        self.seen.clear()
        with patch.object(native, '_SEARCH_SECONDS', 0.01), patch.object(native, '_PROBE_DELAY', 5):
            async with asyncio.timeout(2):
                await self.app._search(1)
        self.assertEqual(self.seen, ['lan_vivo_search', 'lan_vivo_candidates_0'])
        self.udp.sendto.assert_called_once()
        self.udp.close.assert_called_once()

    async def test_probe_marker_is_an_observation_even_before_our_notice(self):
        async def receive(sock, size):
            if self.seen[-1] == 'lan_vivo_search':
                return mobile_reply(exposed='probe'), SOURCE
            self.generation = None
            return QUERY, SOURCE

        self.open_picker(receive)
        with patch.object(native, '_PROBE_DELAY', 5):
            async with asyncio.timeout(2):
                await self.app._search(1)
        self.assertEqual(self.seen, ['lan_vivo_search', 'lan_vivo_mobile_share_only', 'lan_vivo_probe_reply'])
        self.udp.sendto.assert_called_once()
        self.assertFalse(self.app._queries)
        self.assertFalse(self.events)

    async def test_picker_is_silent_without_an_eligible_private_link(self):
        self.app._udp = None
        self.app._searching = lambda: 2
        self.app.engine.scan_diagnostic = Mock()
        listener = self.enterContext(patch.object(native, '_listener'))
        for condition in ('busy', 'trusted_only', '_observer_sleep'):
            setattr(self.app.engine, condition, True)
            self.app.sync(enabled=False)
            await self.app._search(2)
            setattr(self.app.engine, condition, False)
        self.app.sync(enabled=False)
        await self.app._search(1)
        self.app.engine.scan_diagnostic.assert_not_called()
        self.interfaces.return_value = []
        await self.app._search(2)
        self.app.engine.scan_diagnostic.assert_called_once_with('lan_vivo_search_failed')
        listener.assert_not_called()

    async def test_idle_watch_stops_and_resumes_without_sending(self):
        self.app._udp = None
        self.app.sync(enabled=False)
        sockets = [Mock(), Mock()]
        waiting = asyncio.Event()
        listener = self.enterContext(patch.object(native, '_listener', side_effect=sockets))
        sent = set()
        async def receive(sock, size):
            if sock not in sent:
                sent.add(sock)
                return QUERY, SOURCE
            waiting.set()
            await asyncio.Future()
        self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_recvfrom', side_effect=receive))
        run = asyncio.create_task(self.app.run())
        try:
            async with asyncio.timeout(3):
                await asyncio.sleep(0)
                listener.assert_not_called()
                for sock in sockets:
                    self.app.sync(enabled=True)
                    await waiting.wait()
                    self.assertTrue(self.app._queries)
                    self.app.sync(enabled=False)
                    while not sock.close.called:
                        await asyncio.sleep(0)
                    waiting.clear()
                    self.assertFalse(self.app._queries)
                    sock.sendto.assert_not_called()
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        self.assertIsNone(self.app._udp)
        self.assertEqual(self.listener_codes(), ['ready', 'ready'])
        self.assert_safe()
