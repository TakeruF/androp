# SPDX-License-Identifier: GPL-3.0-only
import asyncio, base64, errno, ipaddress, json, socket, struct, sys, unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'Sources'))
from engine import Engine
from network_routes import LANAddress
import vendor_lan
from vendor_lan import LinkLocal, observe, vivo_search
from lyra_discovery import LYRA_PTR_QUERIES, LyraWLAN
from lyra_test_clock import advancing_clock

VIVO = (b'M-SEARCH * HTTP/1.1\r\nHOST:239.255.255.250:2200\r\n'
        b'MAN:"ssdp:discover"\r\nST:vivo_connect\r\nMX:5\r\n\r\n')
HONOR = bytes.fromhex('50010000bd01') + b'share_discover\xff050E00000000047F710101'
LYRA = bytes.fromhex('000000000001000000000000') + b'\x0a_lyra-mdns\x04_udp\x05local\x00\x00\x0c\x00\x01'
LAN = LANAddress('en0','192.168.1.2',ipaddress.IPv4Network('192.168.1.0/24'))
LINK = LinkLocal('en0', 'fe80::2', 12)
MDNS6 = 'ff02::fb'
MDNS4 = '224.0.0.251'
PEER6 = ('fe80::b%en0', 5353, 0, LINK.index)
PEER4 = ('192.168.1.3', 5353)
# A positive-TTL PTR response pointing back to the service at offset 12.
LYRA_REPLY = (bytes.fromhex('000084000000000100000000') + LYRA[12:]
              + struct.pack('!IH', 120, 7) + b'\x04test\xc0\x0c')

class VendorLANTests(unittest.IsolatedAsyncioTestCase):
    def test_active_link_local_interfaces_and_scope(self):
        snapshot = """en0: flags=8863<UP,BROADCAST,RUNNING,MULTICAST>
    inet 192.168.1.2 netmask 0xffffff00 broadcast 192.168.1.255
    inet6 fe80:0:0::2%en0 prefixlen 64 scopeid 0xc
    inet6 2001:db8::2 prefixlen 64
    inet6 fe80::8%en0 prefixlen 64 tentative
    inet6 fe80::9%en0 prefixlen 64 duplicated
    inet6 fe80::a%en0 prefixlen 64 detached
    inet6 fe80::b%en9 prefixlen 64
    inet6 invalid prefixlen 64
    status: active
en1: flags=8863<UP,RUNNING>
    inet6 fe80::3%en1 prefixlen 64
    status: inactive
en2: flags=8863<BROADCAST,RUNNING>
    inet6 fe80::4%en2 prefixlen 64
utun0: flags=8051<UP,RUNNING>
    inet6 fe80::5%utun0 prefixlen 64
bridge0: flags=8863<UP,RUNNING>
    inet6 fe80::6 prefixlen 64
en3: flags=8863<UP,RUNNING>
    inet6 fe80::7%en3 prefixlen 64
"""
        def index(name):
            if name == 'en3':
                raise OSError('interface disappeared')
            return {'en0': LINK.index, 'bridge0': 14}[name]
        with patch('vendor_lan.interface_snapshot', return_value=snapshot) as read, \
             patch('vendor_lan.socket.if_nametoindex', side_effect=index):
            self.assertEqual(vendor_lan.interfaces(), [LAN, LINK, LinkLocal('bridge0', 'fe80::6', 14)])
        read.assert_called_once_with()

    def test_ipv6_listener_joins_selected_interface_and_closes_on_error(self):
        membership = ipaddress.IPv6Address(MDNS6).packed + struct.pack('=I', LINK.index)
        with patch('vendor_lan.socket.socket') as factory, patch('vendor_lan.bind_interface') as bind4:
            sock = vendor_lan.listener(MDNS6, 5353, LINK)
            factory.assert_called_once_with(socket.AF_INET6, socket.SOCK_DGRAM)
            bind4.assert_not_called()
            sock.setsockopt.assert_any_call(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind.assert_called_once_with((MDNS6, 5353, 0, LINK.index))
            sock.setsockopt.assert_any_call(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, membership)
            sock.setblocking.assert_called_once_with(False)
            sock.close.assert_not_called()
            def reject(level, option, value):
                if level == socket.IPPROTO_IPV6 and option == socket.IPV6_JOIN_GROUP:
                    raise OSError('join failed')
            sock.setsockopt.side_effect = reject
            with self.assertRaises(OSError):
                vendor_lan.listener(MDNS6, 5353, LINK)
            sock.close.assert_called_once_with()

    def test_ipv6_accepts_only_remote_link_local_with_matching_index(self):
        local = {LINK.address, 'fe80::3', LAN.address}
        self.assertTrue(vendor_lan._on_link(PEER6, LINK, local))
        for source in (('fe80::b', 5353), ('fe80::b', 5353, 0, 0), ('fe80::b', 5353, 0, 13),
                       ('fe80::b%en1', 5353, 0, LINK.index),
                       *((value, 5353, 0, LINK.index) for value in (
                           'fe80:0:0::2%en0', 'fe80::3', '::1', '::', 'fd00::3', '2001:db8::3',
                           'ff02::fb', '::ffff:192.168.1.3', '192.168.1.3', 'malformed'))):
            with self.subTest(source=source):
                self.assertFalse(vendor_lan._on_link(source, LINK, local))
        self.assertFalse(vendor_lan._on_link(PEER6, LAN, local))

    def test_listener_count_is_bounded_even_with_address_aliases(self):
        aliases = [LANAddress('en0', '192.168.1.' + str(i), LAN.network) for i in range(2, 50)]
        targets = list(vendor_lan._targets([LAN, *aliases, LINK, LINK]))
        self.assertEqual(len(targets), 4 * len(vendor_lan.GROUPS) + 1)
        self.assertEqual({target[-1] for target in targets}, {*aliases[:4], LINK})

    async def observe_packets(self, links, packets, denied=(), **options):
        readers = {}
        def listen(group, port, link):
            if group in denied:
                raise PermissionError
            self.assertNotIn(group, readers)
            sock = Mock(packets=iter(packets.get(group, ())))
            readers[group] = sock
            return closing(sock)
        async def receive(sock, size):
            item = next(sock.packets, None)
            if isinstance(item, OSError):
                raise item
            if item is None:
                await asyncio.Future()
            return item
        with patch('vendor_lan.interfaces', return_value=links), \
             patch('vendor_lan.listener', side_effect=listen), \
             patch.object(asyncio.get_running_loop(), 'sock_recvfrom', side_effect=receive):
            codes = await observe(.05, **options)
        for sock in readers.values():
            sock.close.assert_called_once_with()
            sock.sendto.assert_not_called()
        return codes

    async def test_lyra_source_bound_queries_and_cleanup(self):
        for link, local, destination in (
            (LAN, (LAN.address, 5353), (MDNS4, 5353)),
            (LINK, (LINK.address, 5353, 0, LINK.index), (MDNS6, 5353, 0, LINK.index)),
        ):
            sock = Mock()
            with patch('vendor_lan._shared_udp', return_value=closing(sock)) as factory, \
                 patch.object(asyncio.get_running_loop(), 'sock_sendto') as send:
                await vendor_lan._query_lyra(link)
            factory.assert_called_once_with(link)
            sock.bind.assert_called_once_with(local)
            if link == LINK:
                sock.setsockopt.assert_any_call(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, LINK.index)
            else:
                sock.setsockopt.assert_any_call(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                                 socket.inet_aton(LAN.address))
            self.assertEqual([call.args for call in send.await_args_list],
                             [(sock, query, destination) for query in LYRA_PTR_QUERIES])
            sock.close.assert_called_once_with()

    async def test_queries_are_opt_in_bounded_and_only_on_listening_lyra_links(self):
        async def sleep(delay):
            # Let every scheduled search run before observation ends. Mocked
            # queries and their retry delay complete in the same turn.
            if delay != vendor_lan._LYRA_RETRY_SECONDS:
                await asyncio.sleep(0)

        with patch('vendor_lan._query_lyra') as query, \
             patch('vendor_lan.asyncio', Mock(wraps=asyncio, sleep=sleep)):
            await self.observe_packets([LAN, LINK], {}, on_lyra=Mock())
            await self.observe_packets([LAN, LINK], {}, active_lyra=1)
            await self.observe_packets([LAN, LINK], {}, active_lyra=True, families=['honor', 'vivo'])
            query.assert_not_awaited()
            await self.observe_packets([LAN, LINK], {}, active_lyra=True)
            self.assertCountEqual([call.args for call in query.await_args_list],
                                  [(LAN,), (LAN,), (LINK,), (LINK,)])
            query.reset_mock()
            await self.observe_packets([LAN, LINK], {}, denied=[MDNS4], active_lyra=True)
            self.assertEqual([call.args for call in query.await_args_list], [(LINK,), (LINK,)])

    async def test_query_failure_keeps_listener_alive_and_error_private(self):
        with patch('vendor_lan._query_lyra', side_effect=PermissionError('private endpoint')) as query:
            seen = await self.observe_packets([LAN], {MDNS4: [(LYRA_REPLY, PEER4)]},
                                              active_lyra=True, families=['lyra'])
        query.assert_awaited_once_with(LAN)
        self.assertEqual(seen, ['lan_lyra_advertisement', 'lan_lyra_partial_denied'])

    async def test_lyra_only_validated_on_link_refreshes_get_a_route(self):
        if __package__:
            from . import test_lyra_wlan as wlan
        else:
            import test_lyra_wlan as wlan
        record = wlan.response(wlan.BITMAP, wlan.CONNECT, wlan.label(b'private'), ttl=7)
        wire = wlan.packet(answers=[record])
        ambiguous = wlan.packet(answers=[record, wlan.response(wlan.BITMAP, wlan.CONNECT)])
        events, hints = [], []
        options = dict(families=['lyra'], on_lyra=lambda *args: hints.append(args), on_result=events.append)
        packets = {MDNS4: [(wire, PEER4), (wire, PEER4), (ambiguous, PEER4)],
                   MDNS6: [(wire, PEER6), (ambiguous, PEER6)]}
        result = await self.observe_packets([LAN, LINK], packets, **options)
        self.assertEqual(result, ['lan_lyra_ipv6_share_wlan', 'lan_lyra_share_wlan'])
        self.assertCountEqual(events, result)
        candidate = LyraWLAN(0x1234, 'private', 7, 3)
        self.assertCountEqual(hints, [(candidate, PEER4[0], 'en0', 0)] * 2
                              + [(candidate, 'fe80::b', 'en0', LINK.index)])
        hints.clear()
        rejected = {
            MDNS4: [(wire, (host, 5353)) for host in (
                LAN.address, '192.168.1.0', '192.168.1.255', '192.168.2.3', '127.0.0.1',
            )] + [(wire, (PEER4[0], 9999))],
            MDNS6: [(wire, ('fe80::b', 5353, 0, 99)), (wire, ('fe80::b', 23, 0, LINK.index))],
        }
        await self.observe_packets([LAN, LINK], rejected, **options)
        auto = LANAddress('en0', '169.254.1.2', ipaddress.IPv4Network('169.254.0.0/16'))
        await self.observe_packets([auto], {MDNS4: [(wire, ('169.254.1.3', 5353))]}, **options)
        self.assertFalse(hints)
        overlapping = LANAddress('en1', '192.168.1.8', LAN.network)
        self.assertIsNone(vendor_lan._lyra_route(PEER4, LAN, [LAN, overlapping]))
        broad = LANAddress('en0', LAN.address, ipaddress.IPv4Network('0.0.0.0/0'))
        self.assertIsNone(vendor_lan._lyra_route(PEER4, broad, [broad]))

    async def test_xiaomi_picker_rejections_are_fixed_deduplicated_and_on_link_only(self):
        if __package__:
            from . import test_lyra_wlan as wlan
        else:
            import test_lyra_wlan as wlan
        record = wlan.response(wlan.BITMAP, wlan.SERVICE, wlan.CONNECT, wlan.label(b'private'))
        wire = wlan.packet(answers=[record])
        conflict = wlan.packet(answers=[record, wlan.response(wlan.BITMAP, wlan.CONNECT)])
        off_link = wlan.packet(answers=[wlan.response(wlan.BITMAP, medium=(), owner=wlan.MI)])
        packets = {
            MDNS4: [(wire, (PEER4[0], 9999)), (wire, ('192.168.1.255', 5353)),
                    (conflict, PEER4), (off_link, ('192.168.2.9', 5353))] * 2,
            MDNS6: [(conflict, PEER6), (off_link, ('fe80::b', 5353, 0, 99))],
        }
        events, found = [], Mock()
        options = dict(families=['lyra'], on_lyra=found, on_result=events.append)
        with patch.object(sys, '_androp_xiaomi_beta', True, create=True), \
                patch('vendor_lan._query_lyra') as query, \
                advancing_clock():
            passive = await asyncio.wait_for(self.observe_packets([LAN, LINK], packets, **options), 1)
            query.assert_not_awaited()
            self.assertCountEqual(passive, ['lan_lyra_share_wlan', 'lan_lyra_ipv6_share_wlan',
                                            'lan_lyra_share_service'])
            events.clear()
            result = await asyncio.wait_for(
                self.observe_packets([LAN, LINK], packets, active_lyra=True, **options), 1)
        found.assert_not_called()
        self.assertCountEqual(events, result)
        self.assertCountEqual(result, [*passive, 'lan_lyra_listening', 'lan_lyra_search',
                                      'lan_lyra_txt_lyra', 'lan_lyra_source_port_other',
                                      'lan_lyra_ambiguous', 'lan_lyra_route_rejected'])

    async def test_picker_observes_lyra_once_on_link_and_does_not_expose_endpoints(self):
        if __package__:
            from . import test_lyra_apple as lyra
        else:
            import test_lyra_apple as lyra
        data = lyra.HEADER + lyra.BITMAP + lyra.CONNECT
        evidence = lyra.txt(b'AppData=' + base64.b64encode(data), b'MediumType=128')
        wire = lyra.packet(answers=[evidence])
        packets = {
            MDNS4: [(wire, PEER4), (wire, PEER4)],
            MDNS6: [(wire, PEER6), (wire, PEER6)]
        }
        events = []
        self.assertEqual(await self.observe_packets([LAN, LINK], packets, families=('lyra',),
                                                    on_result=events.append),
                         ['lan_lyra_ipv6_share_wlan', 'lan_lyra_share_wlan'])
        self.assertCountEqual(events, ['lan_lyra_ipv6_share_wlan', 'lan_lyra_share_wlan'])
        events.clear()
        rejected = {MDNS4: [(wire, (LAN.address, 5353)), (wire, ('192.168.2.1', 5353))],
                    MDNS6: [(wire, ('fe80::b', 5353, 0, 99))]}
        await self.observe_packets([LAN, LINK], rejected, families=('lyra',), on_result=events.append)
        self.assertEqual(events, [])
        await self.observe_packets([LAN], {MDNS4: [(wire, (PEER4[0], 9999))]},
                                   families=('lyra',), on_result=events.append)
        self.assertEqual(events, ['lan_lyra_share_bitmap'])
        with patch('vendor_lan.interfaces', side_effect=PermissionError('private')):
            await observe(.01, families=('lyra',), on_result=events.append)
        self.assertEqual(events[-1], 'lan_lyra_denied')

    async def test_ipv6_only_scopes_all_aliases_and_joins_once(self):
        alias = LinkLocal('en0', 'fe80::3', LINK.index)
        packets = {MDNS6: [(LYRA, ('fe80::3%en0', 5353, 0, LINK.index)),
                           (LYRA, ('fe80::b', 5353, 0, 13)), (LYRA_REPLY, PEER6)]}
        self.assertEqual(await self.observe_packets([LINK, alias], packets),
                         ['lan_honor_unavailable', 'lan_lyra_ipv6_advertisement', 'lan_vivo_unavailable'])

    async def test_lyra_remains_available_if_one_family_fails(self):
        packets = {MDNS4: [(LYRA, PEER4)], MDNS6: [(LYRA, PEER6)]}
        for denied, expected in (((), ['lan_lyra_ipv6_query', 'lan_lyra_query']),
                                 ((MDNS4,), ['lan_lyra_ipv6_query', 'lan_lyra_partial_denied']),
                                 ((MDNS6,), ['lan_lyra_partial_denied', 'lan_lyra_query']),
                                 ((MDNS4, MDNS6), ['lan_lyra_denied'])):
            with self.subTest(denied=denied):
                self.assertEqual(await self.observe_packets([LAN, LINK], packets, denied), expected)
        self.assertEqual(await self.observe_packets([LAN, LINK], {**packets, MDNS6: [OSError()]}),
                         ['lan_lyra_partial', 'lan_lyra_query'])

    async def test_silence_requires_healthy_listeners(self):
        self.assertEqual(await self.observe_packets([LAN, LINK], {}), [])
        for group in (MDNS4, MDNS6):
            self.assertEqual(await self.observe_packets([LAN, LINK], {}, [group]),
                             ['lan_lyra_partial_denied'])
            self.assertEqual(await self.observe_packets([LAN, LINK], {group: [PermissionError()]}),
                             ['lan_lyra_partial_denied'])
            self.assertEqual(await self.observe_packets([LAN, LINK], {
                group: [OSError(errno.EADDRINUSE, 'private address')]
            }), ['lan_lyra_partial_busy'])

    async def test_lost_listener_keeps_previous_packet_and_failure(self):
        result = await self.observe_packets([LAN], {MDNS4: [(LYRA, PEER4), PermissionError('private')]})
        self.assertEqual(result, ['lan_lyra_denied', 'lan_lyra_query'])

    async def test_port_conflict_and_interface_failure_remain_distinct(self):
        with patch('vendor_lan.interfaces', return_value=[LAN]):
            for error, code in [(OSError(errno.EADDRINUSE, 'private'), 'port_busy'),
                                (OSError(errno.ENETDOWN, 'private'), 'unavailable')]:
                with patch('vendor_lan.listener', side_effect=error):
                    self.assertEqual(await observe(0, families=['vivo']), ['lan_vivo_' + code])
        with patch('vendor_lan.interfaces', side_effect=PermissionError('private')):
            self.assertEqual(await observe(0, families=['honor']), ['lan_honor_denied'])

    async def test_one_blocked_ipv4_interface_does_not_hide_other(self):
        other = LANAddress('en1', '192.168.2.2', ipaddress.IPv4Network('192.168.2.0/24'))
        for error, expected in [(PermissionError(), 'partial_denied'),
                                (OSError(errno.EADDRINUSE, ''), 'partial_busy')]:
            sock = Mock()
            async def wait(*args):
                await asyncio.Future()
            with patch('vendor_lan.interfaces', return_value=[LAN, other]), \
                    patch('vendor_lan.listener', side_effect=[error, closing(sock)]), \
                    patch.object(asyncio.get_running_loop(), 'sock_recvfrom', side_effect=wait):
                self.assertEqual(await observe(.01, families=['vivo']), ['lan_vivo_' + expected])
            sock.close.assert_called_once_with()

    async def test_vivo_diagnostics_do_not_return_sender_fields(self):
        def response(record):
            obj = dict(deviceType='pc', deviceId='sample', deviceName='test', serviceRecord=record)
            return (b'RESPONSE * HTTP/1.1\r\nDATE:2026\r\ncompatGsonStr:'
                    + base64.b64encode(json.dumps(obj).encode()) + b'\r\n')
        query = (b'M-SEARCH * HTTP/1.1\nHost:239.255.255.250:2200\nMan:"ssdp:discover"\n'
                 b'MX:5\nST:vivo_connect\ndeviceId:test\nopenId:\nService:test\r\n')
        share = response('com.vivo.pcsuite.SERVICE--com.vivo.share.CONNECT_PC')
        android = (b'M-SEARCH * HTTP/1.1\r\nopenId:private\r\ndeviceId:abc123\r\n'
                   b'Service:com.vivo.share.CONNECT_PC\r\n\r\n')
        ordinary = response('com.vivo.pcsuite.SERVICE')
        for values, expected in (([query], ['lan_vivo_query']), ([ordinary], ['lan_vivo_advertisement']),
                                 ([android, android], ['lan_vivo_pc_share_query']),
                                 ([share, share], ['lan_vivo_pc_share'])):
            packets = {'239.255.255.250': [(value, PEER4) for value in values]}
            self.assertEqual(await self.observe_packets([LAN], packets), expected)

    async def test_distinct_apple_service_shapes_reach_diagnostics(self):
        if __package__:
            from . import test_honor_apple as honor, test_lyra_apple as lyra, test_vivo_apple as vivo
        else:
            import test_honor_apple as honor, test_lyra_apple as lyra, test_vivo_apple as vivo
        mi = lyra.packet(answers=[lyra.app(lyra.HEADER + lyra.CONNECT, owner=lyra.MI)])
        packets = {
            MDNS4: [(mi, PEER4)],
            MDNS6: [(mi, PEER6)],
            '239.255.255.250': [(vivo.response(vivo.payload('pad')), PEER4)],
            '238.238.238.240': [(honor.packet(honor.mac(), reply=True), PEER4)],
        }
        self.assertEqual(await self.observe_packets([LAN, LINK], packets), [
            'lan_honor_apple_response', 'lan_lyra_connect_info', 'lan_lyra_ipv6_connect_info',
            'lan_vivo_pad_pc_share'])

    async def test_cancel_cleans_up_all_readers(self):
        sockets, stopped = [], set()
        active = asyncio.Event()
        def listen(*args):
            sock = Mock()
            sockets.append(sock)
            return closing(sock)
        async def receive(sock, size):
            if sock is sockets[-1]:
                active.set()
            try:
                await asyncio.Future()
            finally:
                stopped.add(sock)
        with patch('vendor_lan.interfaces', return_value=[LAN, LINK]), \
             patch('vendor_lan.listener', side_effect=listen), \
             patch.object(asyncio.get_running_loop(), 'sock_recvfrom', side_effect=receive):
            task = asyncio.create_task(observe(60))
            await asyncio.wait_for(active.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(len(sockets), 4)
        self.assertEqual(stopped, set(sockets))
        for sock in sockets:
            sock.close.assert_called_once_with()

    def test_vivo_search(self):
        self.assertTrue(vivo_search(VIVO))
        for packet in [VIVO[:-1],VIVO.replace(b'2200',b'1900'),VIVO.replace(b'ST:vivo',b'ST:other'),
                       VIVO.replace(b'MX:',b'ST:other\r\nMX:'),VIVO.replace(b'5\r',b'bad\r')]:
            self.assertFalse(vivo_search(packet))

    async def test_listeners_are_scoped_and_closed(self):
        for source, expected in [('192.168.1.3',['lan_honor_query','lan_lyra_query','lan_vivo_query']),
                                 (LAN.address,[]), ('192.168.7.9',[])]:
            sockets=[]
            def listener(group, port, link):
                sock=Mock(port=port,first=True)
                sockets.append(sock)
                return closing(sock)
            async def receive(sock,size):
                if not sock.first:await asyncio.Future()
                sock.first=False
                return {2200:VIVO,5700:HONOR,5353:LYRA}[sock.port],(source,60000)
            with patch('vendor_lan.interfaces',return_value=[LAN]),patch('vendor_lan.listener',side_effect=listener),\
                 patch.object(asyncio.get_running_loop(),'sock_recvfrom',side_effect=receive):
                self.assertEqual(await observe(.03),expected)
            self.assertEqual(len(sockets),3)
            for sock in sockets:sock.close.assert_called_once()

    async def test_no_access(self):
        with patch('vendor_lan.interfaces',return_value=[LAN]),patch('vendor_lan.listener',side_effect=PermissionError):
            self.assertEqual(await observe(.02),['lan_honor_denied','lan_lyra_denied','lan_vivo_denied'])

    async def test_opt_in_only_one_job_and_no_peers(self):
        engine=Engine()
        with patch('vendor_lan.observe',new=AsyncMock(return_value=['lan_vivo_query'])) as scan,patch('engine.emit') as events:
            for _ in range(2):await engine.command({'command':'lan_check'})
            await engine.lan_check
            scan.assert_awaited_once_with()
            self.assertFalse(engine.peers or engine.devices)
            self.assertEqual([c.kwargs.get('detail') for c in events.call_args_list],
                             ['lan_vivo_query','lan_check_finished',None])
            events.assert_called_with('lan_result',codes=['lan_vivo_query'])
