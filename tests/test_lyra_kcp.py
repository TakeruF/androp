# SPDX-License-Identifier: GPL-3.0-only
"""KCP wire fixtures, routing policy and real UDP loopback, never a phone."""
import asyncio
import ipaddress
from pathlib import Path
import socket
import struct
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from network_routes import LANAddress
from vendor_lan import LinkLocal
import lyra_kcp as kcp

LAN = LANAddress('en0', '192.168.1.8', ipaddress.ip_network('192.168.1.0/24'))
IP6 = LinkLocal('en0', 'fe80::8', 12)
OPEN = b'\x09\x04\x00\x0c\x12' + bytes(7)


def segment(seq, payload=b'', *, cmd=81, frag=0, una=0, window=128):
    return (struct.pack('<IBBHIIII', 0x12345678, cmd, frag, window, 0x76543210,
                        seq, una, len(payload)) + payload)


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_current_selected_link_with_numeric_unicast(self):
        with patch('vendor_lan.interfaces', return_value=[LAN, IP6]):
            self.assertEqual(await kcp._route('192.168.1.3', 4096, 'en0', 0),
                             (LAN, ('192.168.1.3', 4096)))
            for peer in ('fe80::3', 'fe80::3%en0', 'fe80::3%12'):
                self.assertEqual(await kcp._route(peer, 4096, 'en0', 12),
                                 (IP6, ('fe80::3', 4096, 0, 12)))
            for host, port, interface, scope in (
                    ('192.168.1.8', 4096, 'en0', 0), ('192.168.2.8', 4096, 'en0', 0),
                    ('192.168.1.0', 4096, 'en0', 0), ('192.168.1.255', 4096, 'en0', 0),
                    ('192.168.1.3', 4096, 'en1', 0), ('192.168.1.3', 4096, 'en0', 12),
                    ('192.168.1.3', 65536, 'en0', 0), ('192.168.1.3', 53, 'en0', 0),
                    ('127.0.0.1', 4096, 'en0', 0), ('phone.local', 4096, 'en0', 0),
                    ('fe80::3', 4096, 'en0', 0), ('fe80::3%en1', 4096, 'en0', 12),
                    ('fe80::8', 4096, 'en0', 12), ('fe80::3', 4096, 'en0', 13),
                    ('ff02::fb', 4096, 'en0', 12), ('2001:db8::1', 4096, 'en0', 12)):
                with self.subTest(host=host, interface=interface, port=port, scope=scope):
                    with self.assertRaises(ValueError):
                        await kcp._route(host, port, interface, scope)

    async def test_revalidate_before_any_socket_or_stream(self):
        with patch('vendor_lan.interfaces', return_value=[]), patch('lyra_kcp._bound') as bound:
            for action in (kcp.LyraKCP.connect, kcp.open_stream):
                with self.assertRaises(ValueError):
                    await action('192.168.1.3', 4096, 'en0')
            with self.assertRaises(ValueError):
                await kcp.LyraListener.open('en0', LAN.address)
            bound.assert_not_called()

    def test_bound_udp_and_tcp_fail_closed_on_binding_error(self):
        for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
            with (patch('socket.socket') as create,
                  patch('network_routes.bind_interface', side_effect=OSError) as bind):
                with self.assertRaises(OSError):
                    kcp._bound(LAN, kind)
                bind.assert_called_once_with(create.return_value, 'en0')
                create.return_value.close.assert_called_once_with()
                create.return_value.bind.assert_not_called()
            with patch('socket.socket') as create:
                kcp._bound(IP6, kind)
                create.return_value.bind.assert_called_once_with(('fe80::8', 0, 0, 12))

    async def test_tcp_writer_uses_bound_socket_and_closes_if_connect_cancelled(self):
        loop = asyncio.get_running_loop()
        writer = Mock()
        with (patch('vendor_lan.interfaces', return_value=[LAN]), patch('lyra_kcp._bound') as bound,
              patch.object(loop, 'sock_connect', new_callable=AsyncMock) as connect,
              patch('asyncio.open_connection', return_value=(None, writer)) as stream):
            self.assertIs(await kcp.open_stream('192.168.1.3', 4096, 'en0'), writer)
            bound.assert_called_once_with(LAN, socket.SOCK_STREAM)
            connect.assert_awaited_once_with(bound.return_value, ('192.168.1.3', 4096))
            stream.assert_awaited_once_with(sock=bound.return_value)
            connect.side_effect = asyncio.CancelledError
            with self.assertRaises(asyncio.CancelledError):
                await kcp.open_stream('192.168.1.3', 4096, 'en0')
            bound.return_value.close.assert_called_once_with()

    async def test_listener_ignores_unrelated_traffic_before_claiming_port(self):
        with patch('vendor_lan.interfaces', return_value=[LAN]), patch('lyra_kcp._bound'):
            listener = await kcp.LyraListener.open('en0', LAN.address)
            peer = ('192.168.1.3', 51001)
            self.assertTrue(listener._opening(segment(0, OPEN), peer))
            for packet in (b'', b'\0', segment(0, b'unrelated'), segment(1, OPEN),
                           segment(0, OPEN, una=1), segment(0, OPEN) + b'x',
                           segment(0, cmd=82), segment(0, OPEN)[::-1]):
                self.assertFalse(listener._opening(packet, peer))
            for host in (LAN.address, '127.0.0.1', '192.168.2.3', '8.8.8.8'):
                self.assertFalse(listener._opening(segment(0, OPEN), (host, 51001)))
            listener.close()


class KCPTests(unittest.IsolatedAsyncioTestCase):
    def udp(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(sock.close)
        sock.bind(('127.0.0.1', 0))
        sock.setblocking(False)
        return sock

    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()
        self.peer = self.udp()
        client = self.udp()
        self.peer.connect(client.getsockname())
        client.connect(self.peer.getsockname())
        self.channel = kcp.LyraKCP(client)
        self.addCleanup(self.channel.close)

    async def wire(self):
        return await asyncio.wait_for(self.loop.sock_recv(self.peer, 65535), 2)

    async def test_fragment_boundaries_ack_echo_and_cumulative_ack(self):
        message = b'x' * 1100 + b'end'
        await self.channel.send(message)
        first, last = await self.wire(), await self.wire()
        self.assertEqual(first[:8], bytes.fromhex('7856341251018000'))
        self.assertEqual(first[12:], segment(0, message[:1100], frag=1)[12:])
        self.assertEqual(last[:8], bytes.fromhex('7856341251008000'))
        self.assertEqual(last[12:], segment(1, b'end')[12:])
        self.peer.send(segment(0, b'OK', una=2))
        await asyncio.wait_for(self.channel.drain(), 1)
        self.assertEqual(await self.channel.receive(), b'OK')
        self.assertEqual(await self.wire(), segment(0, cmd=82, una=1, window=127))

    async def test_out_of_order_batched_duplicates_and_probe(self):
        self.peer.send(segment(1, b'b') * 2)
        self.peer.send(segment(0, b'a', frag=1) + segment(0, b'a', frag=1) + segment(2, b'c'))
        self.assertEqual(await asyncio.wait_for(self.channel.receive(), 1), b'ab')
        self.assertEqual(await asyncio.wait_for(self.channel.receive(), 1), b'c')
        for seq in (1, 1, 0, 0, 2):
            self.assertEqual((await self.wire())[12:16], struct.pack('<I', seq))
        self.peer.send(segment(0, cmd=83))
        self.assertEqual((await self.wire())[4], 84)

    async def test_only_missing_packet_retried_and_timeout_wakes_reader(self):
        with patch('lyra_kcp._RTO', .05), patch('lyra_kcp._ATTEMPTS', 2):
            await self.channel.send(b'first')
            await self.channel.send(b'second')
            await self.wire()
            await self.wire()
            self.peer.send(segment(1, cmd=82))
            retried = await self.wire()
            self.assertEqual(retried[24:], b'first')
            with self.assertRaises(TimeoutError) as error:
                await asyncio.wait_for(self.channel.receive(), 1)
            self.assertEqual(str(error.exception), 'lyra_kcp_ack')

    async def test_zero_window_probe_then_resume(self):
        self.channel._input(segment(0, cmd=84, window=0))
        with patch('lyra_kcp._RTO', .02):
            sending = asyncio.create_task(self.channel.send(b'abc'))
            self.assertEqual((await self.wire())[4], 83)
            self.assertFalse(sending.done())
            self.peer.send(segment(0, cmd=84))
            await asyncio.wait_for(sending, 1)
            self.assertEqual((await self.wire())[24:], b'abc')

    async def test_receive_window_bounds_queued_data_and_reopens_after_consumption(self):
        with patch('lyra_kcp._WINDOW', 2):
            self.peer.send(segment(0, b'a') + segment(1, b'b') + segment(2, b'c'))
            self.assertEqual(await self.wire(), segment(0, cmd=82, window=1, una=1))
            self.assertEqual(await self.wire(), segment(1, cmd=82, window=0, una=2))
            self.assertEqual((await self.wire())[4], 84)
            self.assertEqual(await self.channel.receive(), b'a')
            tell = await self.wire()
            self.assertEqual(tell[4:8], b'\x54\x00\x01\x00')
            self.peer.send(segment(2, b'c'))
            self.assertEqual(await self.channel.receive(), b'b')
            self.assertEqual(await asyncio.wait_for(self.channel.receive(), 1), b'c')

    async def test_close_cancels_pending_listener_without_leaking_port(self):
        sock = self.udp()
        listener = kcp.LyraListener(sock, LAN, set())
        pending = asyncio.create_task(listener.accept())
        await asyncio.sleep(0)
        listener.close()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(pending, 1)
        self.assertEqual(sock.fileno(), -1)

    async def test_changed_link_after_advertising_refuses_opening_without_ack(self):
        sock, remote = self.udp(), self.udp()
        listener = kcp.LyraListener(sock, LAN, set())
        self.addCleanup(listener.close)
        remote.sendto(segment(0, OPEN), sock.getsockname())
        moved = LANAddress('en1', LAN.address, LAN.network)
        with (patch('lyra_kcp._on_subnet', return_value=True),
              patch('lyra_kcp._route', return_value=(moved, remote.getsockname()))):
            with self.assertRaisesRegex(ConnectionError, 'lyra_link_changed'):
                await asyncio.wait_for(listener.accept(), 1)
        self.assertEqual(sock.fileno(), -1)
        with self.assertRaises(BlockingIOError):
            remote.recv(65535)

    async def test_invalid_length_sequence_and_fragment_rejected(self):
        for packet in (b'\0', segment(0, b'ab')[:-1], segment(0, b'x', cmd=82),
                       segment(0, b'x', frag=128), segment(0, cmd=82), segment(0, b'x', una=1)):
            with self.assertRaises(ValueError):
                self.channel._input(packet)
        self.peer.send(segment(0, b'x', frag=2) + segment(1, b'y'))
        with self.assertRaisesRegex(ConnectionError, 'lyra_kcp_input'):
            await asyncio.wait_for(self.channel.receive(), 1)

    async def test_close_unblocks_backpressure_and_pending_receive(self):
        self.channel._input(segment(0, cmd=84, window=0))
        sending = asyncio.create_task(self.channel.send(b'x'))
        receiving = asyncio.create_task(self.channel.receive())
        await asyncio.sleep(0)
        self.channel.close()
        self.channel.close()
        for task in (sending, receiving):
            with self.assertRaises(ConnectionError):
                await asyncio.wait_for(task, 1)

    async def test_max_message_loopback_via_public_connect_and_accept(self):
        # Override only endpoint policy in this test. Public LAN checks above
        # must always forbid loopback, even for the test app.
        server = self.udp()
        listener = kcp.LyraListener(server, LAN, set())
        self.addCleanup(listener.close)
        client = self.udp()
        with (patch('lyra_kcp._on_subnet', return_value=True),
              patch('lyra_kcp._bound', return_value=client),
              patch('lyra_kcp._route', side_effect=[(LAN, server.getsockname()), (LAN, client.getsockname())])):
            sender = await kcp.LyraKCP.connect('127.0.0.1', listener.port, 'en0')
            self.addCleanup(sender.close)
            await sender.send(OPEN)
            receiver, host = await asyncio.wait_for(listener.accept(), 1)
        self.assertEqual(host, '127.0.0.1')
        self.assertEqual(await receiver.receive(), OPEN)
        message = b'a' * 65535
        await receiver.send(message)
        self.assertEqual(await asyncio.wait_for(sender.receive(), 3), message)
        await asyncio.wait_for(receiver.drain(), 3)
        with self.assertRaises(ValueError):
            await sender.send(message + b'x')
        receiver.close()
        self.assertEqual(server.fileno(), -1)
        with self.assertRaises(ConnectionError):
            await listener.accept()
