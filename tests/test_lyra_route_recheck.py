# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic interface changes between Lyra discovery, UDP and TCP on macOS."""
import asyncio
import ipaddress
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import lyra_kcp as kcp
import vendor_lan as lan
from network_routes import LANAddress


WIFI = LANAddress('en0', '192.168.23.10', ipaddress.ip_network('192.168.23.0/24'))
OTHER = LANAddress('en9', '192.168.23.11', WIFI.network)
ALIAS = LANAddress('en0', '192.168.23.12', ipaddress.ip_network('192.168.23.0/25'))
HOST = '192.168.23.127'
MDNS = (HOST, 5353)


class RouteRecheck(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.host, self.interface, self.scope = lan._lyra_route(MDNS, WIFI, [WIFI])
        self.links = self.enterContext(patch.object(lan, 'interfaces'))
        self.enterContext(patch.object(sys, 'platform', 'darwin'))
        self.create = self.enterContext(patch.object(socket, 'socket'))
        self.index = self.enterContext(patch.object(socket, 'if_nametoindex', return_value=7))
        # Stop after connect, before installing a reader or starting a stream.
        self.enterContext(patch.object(kcp.LyraKCP, '__init__', return_value=None))
        self.tcp = self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_connect'))
        self.enterContext(patch.object(asyncio, 'open_connection', return_value=(None, object())))

    async def test_second_interface_does_not_redirect_selected_udp_or_tcp(self):
        self.assertIsNone(lan._lyra_route(MDNS, WIFI, [WIFI, OTHER]))
        self.links.side_effect = [[OTHER, WIFI], [WIFI, OTHER]]
        await kcp.LyraKCP.connect(self.host, 41622, self.interface, self.scope)
        await kcp.open_stream(self.host, 41623, self.interface, self.scope)
        self.assertEqual(self.create.call_args_list, [
            call(socket.AF_INET, socket.SOCK_DGRAM), call(socket.AF_INET, socket.SOCK_STREAM)])
        self.assertEqual(self.index.call_args_list, [call('en0'), call('en0')])
        sock = self.create.return_value
        bound = [call.setblocking(False), call.setsockopt(socket.IPPROTO_IP, 25, 7),
                 call.bind((WIFI.address, 0))]
        self.assertEqual(sock.method_calls, bound + [call.connect((HOST, 41622))] + bound)
        self.tcp.assert_awaited_once_with(sock, (HOST, 41623))

    async def test_wifi_moves_off_subnet_between_control_and_data(self):
        moved = LANAddress('en0', '192.168.24.10', ipaddress.ip_network('192.168.24.0/24'))
        self.links.side_effect = [[WIFI], [OTHER, moved]]
        await kcp.LyraKCP.connect(self.host, 41622, self.interface, self.scope)
        with self.assertRaisesRegex(ValueError, 'lyra_off_link'):
            await kcp.open_stream(self.host, 41623, self.interface, self.scope)
        self.create.assert_called_once_with(socket.AF_INET, socket.SOCK_DGRAM)
        self.tcp.assert_not_awaited()

    async def test_selected_interface_disappears_after_snapshot(self):
        self.links.return_value = [OTHER, WIFI]
        self.index.side_effect = OSError('interface gone')
        for connect in (kcp.LyraKCP.connect, kcp.open_stream):
            with self.assertRaises(OSError):
                await connect(self.host, 41622, self.interface, self.scope)
        self.assertEqual(self.index.call_args_list, [call('en0'), call('en0')])
        self.assertEqual(self.create.return_value.close.call_count, 2)
        self.create.return_value.connect.assert_not_called()
        self.tcp.assert_not_awaited()

    async def test_recheck_all_matching_subnets_on_selected_interface(self):
        # .127 is a host on /24 but a broadcast on the newly added /25.
        self.assertIsNone(lan._lyra_route(MDNS, WIFI, [WIFI, ALIAS]))
        for links in ([WIFI, ALIAS], [ALIAS, WIFI], [OTHER], []):
            self.links.return_value = links
            for connect in (kcp.LyraKCP.connect, kcp.open_stream):
                with self.subTest(links=links, connect=connect.__name__):
                    with self.assertRaisesRegex(ValueError, 'lyra_off_link'):
                        await connect(self.host, 41622, self.interface, self.scope)
        self.create.assert_not_called()

    async def test_valid_alias_and_neighboring_host_remain_usable(self):
        self.links.return_value = [WIFI, ALIAS]
        peer = '192.168.23.126'
        self.assertEqual(await kcp._route(peer, 41622, 'en0', 0), (WIFI, (peer, 41622)))


if __name__ == '__main__':
    unittest.main()
