# SPDX-License-Identifier: GPL-3.0-only
"""vivo's opt-in opening, with a synthetic phone and localhost sockets only."""
import contextlib
import io
import ipaddress
from pathlib import Path
import socket
import struct
import sys
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

from test_vivo_connbase import fixture, SUITE
from network_routes import LANAddress
from vivo_connbase import read_opening

LAB = Path(__file__).resolve().parents[1] / 'scripts/research'
sys.path[:0] = [str(LAB / 'connect-lab'), str(LAB / 'vivo-lab')]
try:
    import listener
    import vivo_lab as lab
finally:
    del sys.path[:2]

LINK = LANAddress('en0', '192.168.8.1', ipaddress.IPv4Network('192.168.8.0/24'))
PHONE = '192.168.8.9'
QUERY = (b'M-SEARCH * HTTP/1.1\r\nopenId:\r\ndeviceId:abc123\r\n'
         b'Service:com.vivo.share.CONNECT_PC\r\n\r\n')


class OpeningTests(unittest.TestCase):
    def setUp(self):
        self.udp, self.server = Mock(), Mock()
        self.udp.recvfrom.return_value = (QUERY, (PHONE, 2200))
        self.udp.sendto.side_effect = lambda data, target: len(data)
        self.peer = MagicMock()
        self.peer.getsockname.return_value = (LINK.address, 10191)
        self.server.accept.return_value = self.peer, (PHONE, 54001)
        links = patch.object(lab, 'interfaces', return_value=[LINK])
        self.links = links.start()
        self.addCleanup(links.stop)

    def observe(self):
        return lab.observe(self.udp, PHONE, LINK, server=self.server)

    def feed(self, data):
        self.stream = io.BytesIO(data)
        self.peer.recv.side_effect = lambda n: self.stream.read(min(3, n))

    def test_no_tcp_listener_until_valid_query(self):
        self.udp.recvfrom.side_effect = [
            (QUERY, ('192.168.8.10', 2200)), (QUERY, (PHONE, 443)),
            (QUERY.replace(b'abc123', b'invalid'), (PHONE, 2200)),
            (QUERY.replace(b'share.CONNECT_PC', b'pcsuite.SERVICE'), (PHONE, 2200)),
            (QUERY + b'X', (PHONE, 2200)), TimeoutError()]
        self.assertEqual(self.observe(), 'no_query')
        self.server.listen.assert_not_called()
        self.udp.sendto.assert_not_called()

    def test_other_peer_never_consumes_the_single_opening(self):
        other = MagicMock()
        self.server.accept.side_effect = [(other, ('192.168.8.10', 56010)), self.server.accept.return_value]
        self.feed(fixture() + b'extra')
        self.assertEqual(self.observe(), 'request_no_port')
        self.assertEqual(self.stream.read(), b'extra')
        other.recv.assert_not_called()
        other.__exit__.assert_called_once()
        self.peer.__exit__.assert_called_once()
        self.peer.send.assert_not_called()
        self.peer.sendall.assert_not_called()
        self.udp.sendto.assert_called_once()
        self.server.listen.assert_called_once_with(1)

    def test_reply_does_not_prove_accept(self):
        self.server.accept.side_effect = TimeoutError
        self.assertEqual(self.observe(), 'no_tcp')

    def test_opening_trace_marks_header_body_and_parse_without_peer_content(self):
        for data, expected, tail in (
            (b'private', 'frame_incomplete', ['header', 'eof']),
            (b'?' * 14, 'frame_invalid', ['header', 'header_prefix']),
            (fixture(extra_info='{"port":0}'), 'frame_invalid', ['header', 'body', 'parse', 'body_port']),
            (fixture()[:-1], 'frame_incomplete', ['header', 'body', 'eof']),
            (fixture(target_id='secret'), 'sender_mismatch', ['header', 'body', 'parse']),
            (fixture(), 'request_no_port', ['header', 'body', 'parse']),
        ):
            self.feed(data)
            steps = []
            self.assertEqual(lab.observe(self.udp, PHONE, LINK, server=self.server, trace=steps.append),
                             expected)
            self.assertEqual(steps, ['wait_query', 'datagram', 'query', 'listen', 'send_reply',
                                     'reply_sent', 'accepted', *tail])
            self.peer.sendall.assert_not_called()

    def test_query_trace_reports_rejected_field_without_its_value(self):
        self.udp.recvfrom.side_effect = [(QUERY.replace(b'abc123', b'private'), (PHONE, 2200)), TimeoutError()]
        steps = []
        self.assertEqual(lab.observe(self.udp, PHONE, LINK, trace=steps.append), 'no_query')
        self.assertEqual(steps, ['wait_query', 'datagram', 'query_fields'])
        self.udp.sendto.assert_not_called()

    def test_only_pc_share_request_with_matching_id(self):
        for frame, code in [
            (fixture(extra_info='{"port":"443"}'), 'request_port'),
            (fixture(extra_info='{"port":0}'), 'frame_invalid'),
            (fixture(target_id='def456'), 'sender_mismatch'),
            (fixture(service_id=SUITE), 'other_frame'),
            (fixture(bytes=[1]), 'other_frame'),
            (fixture()[:-1], 'frame_incomplete'),
            (b'PAY_LOAD_1' + struct.pack('>I', 16385), 'frame_invalid'),
            (b'?' * 14, 'frame_invalid')]:
            with self.subTest(code=code), patch.object(socket, 'create_connection', side_effect=AssertionError):
                self.feed(frame)
                self.assertEqual(self.observe(), code)
        self.peer.connect.assert_not_called()
        self.peer.sendall.assert_not_called()

    def test_address_change_before_or_during_frame(self):
        self.peer.getsockname.return_value = ('192.168.8.2', 10191)
        self.assertEqual(self.observe(), 'link_changed')
        self.peer.recv.assert_not_called()
        self.peer.getsockname.return_value = (LINK.address, 10191)
        self.links.side_effect = [[LINK], [LINK], []]
        self.feed(fixture())
        self.assertEqual(self.observe(), 'link_changed')

    def test_no_deadline_extension_by_partial_reads_or_unrelated_peers(self):
        self.feed(fixture())
        with patch.object(time, 'monotonic', side_effect=[100, 101, 110]), self.assertRaises(TimeoutError):
            read_opening(self.peer, expected_id='abc123', deadline=110)
        self.assertEqual(self.peer.recv.call_count, 2)
        self.server.accept.return_value = MagicMock(), ('192.168.8.10', 56010)
        with patch.object(time, 'monotonic', side_effect=[100, 102, 130]):
            self.assertEqual(lab.receive_opening(self.server, PHONE, LINK, 'abc123'), 'no_tcp')
        self.server.settimeout.assert_called_once_with(28)

    def test_loopback_listener_is_ready_before_reply_and_closes_without_sending(self):
        loop = LANAddress('lo0', '127.0.0.1', ipaddress.IPv4Network('127.0.0.0/8'))
        phone = loop.address
        with socket.socket() as server, socket.socket() as client:
            server.bind((phone, 0))
            client.settimeout(2)
            def connect_when_replied(data, target):
                self.assertEqual(target, (phone, 2200))
                client.connect(server.getsockname())
                client.sendall(fixture())
                return len(data)
            self.udp.recvfrom.return_value = (QUERY, (phone, 2200))
            self.udp.sendto.side_effect = connect_when_replied
            with patch.object(lab, 'route', return_value=loop):
                self.assertEqual(lab.observe(self.udp, phone, loop, server=server), 'request_no_port')
            self.assertEqual(client.recv(1), b'')

    def test_only_explicit_open_command_and_no_sensitive_output(self):
        with patch.object(lab, 'run', return_value='request_no_port') as run:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(listener.run('open ' + PHONE), 'request_no_port')
                run.assert_called_once_with(PHONE, opening=True)
                run.return_value = PHONE
                self.assertEqual(listener.run('open ' + PHONE), 'failed')
                self.assertEqual(out.getvalue(), '')

    def test_default_only_reserves_port_and_opening_binds_selected_interface(self):
        for opening in (False, True):
            guard, udp = MagicMock(), MagicMock()
            guard.__enter__.return_value = guard
            udp.__enter__.return_value = udp
            udp.recvfrom.return_value = self.udp.recvfrom.return_value
            udp.sendto.side_effect = self.udp.sendto.side_effect
            guard.accept.side_effect = TimeoutError
            with patch.object(lab.socket, 'socket', side_effect=[guard, udp]), \
                    patch.object(lab, 'bind_interface') as bind, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(lab.run(PHONE, opening=opening),
                                 'no_tcp' if opening else 'query_received > reply_sent')
            guard.bind.assert_called_once_with((LINK.address, 10191))
            if opening:
                bind.assert_any_call(guard, LINK.interface)
                guard.listen.assert_called_once_with(1)
            else:
                guard.listen.assert_not_called()
                guard.accept.assert_not_called()
            guard.__exit__.assert_called_once()
