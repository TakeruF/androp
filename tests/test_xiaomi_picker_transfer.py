# SPDX-License-Identifier: GPL-3.0-only
"""Xiaomi beta picker to file receipt, entirely on a synthetic IPv4 LAN.

The phone-shaped mDNS reply is a fixture. The other end runs anDrop's
LyraReceiver and its normal Mac channel identity, NOT Xiaomi firmware.
The tests drive Engine commands, without the GUI or Finder bookmarks.
AF_UNIX pairs carry KCP and the file stream without opening IP sockets.
"""
import asyncio
from contextlib import nullcontext
from contextvars import ContextVar
from functools import partial
import hashlib
import ipaddress
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
import lyra_kcp as kcp
import lyra_receive as rx
import lyra_transfer as tx
import native_discovery
from network_routes import LANAddress
import vendor_lan

if __package__:
    from . import test_lyra_wlan as wlan
else:
    import test_lyra_wlan as wlan


NET = ipaddress.ip_network('192.168.23.0/24')
MAC = LANAddress('en7', '192.168.23.10', NET)
PHONE = LANAddress('en3', '192.168.23.20', NET)
OTHER = '192.168.23.30'
LABEL = '测试手机'
UDP_PORT, TCP_PORT = 41623, 45921


def announcement(port, *, device='01020304', ttl=120, share=True, medium=wlan.WLAN, kind=1):
    # The SRV port and A record intentionally point elsewhere. Only the
    # datagram source and this TXT's NetBus connection port belong together.
    host = wlan.name(b'unrelated', b'local')
    srv = wlan.record(wlan.INSTANCE, 33, bytes(4) + (5353).to_bytes(2, 'big') + host)
    address = wlan.record(host, 1, ipaddress.ip_address(OTHER).packed)
    fields = [wlan.label(LABEL.encode())]
    if share:
        fields.extend((wlan.BITMAP, wlan.SERVICE))
    if port is not None:
        fields.append(wlan.CONNECT[:3] + port.to_bytes(2, 'big'))
    txt = wlan.response(*fields, header=bytes([0, 0, kind]) + bytes.fromhex(device),
                        medium=(medium,), ttl=ttl, rrclass=0x8001)
    return wlan.packet(answers=[wlan.record()], additional=[srv, address, txt])


class Endpoint:
    """Give a connected local pair numeric addresses. Never dial a supplied IP."""
    def __init__(self, sock, local, peer):
        self.sock, self.local, self.peer = sock, local, peer
        self.sock.setblocking(False)
        self.connected = asyncio.Event()
        self.sent = 0

    def __getattr__(self, name):
        return getattr(self.sock, name)

    def getsockname(self):
        return self.local

    def getpeername(self):
        return self.peer

    def connect(self, address):
        if address != self.peer:
            raise AssertionError('wrong simulated destination')
        self.connected.set()

    def recvfrom(self, size):
        return self.sock.recv(size), self.peer

    def send(self, data):
        count = self.sock.send(data)
        self.sent += count
        return count

    def sendmsg(self, *args):
        # asyncio also uses vectored writes when flushing its stream buffer.
        count = self.sock.sendmsg(*args)
        self.sent += count
        return count


class XiaomiPickerTransfer(unittest.IsolatedAsyncioTestCase):
    medium = wlan.WLAN

    def pair(self, kind, port):
        left, right = socket.socketpair(socket.AF_UNIX, kind)
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        client, server = (MAC.address, 52001), (PHONE.address, port)
        return Endpoint(left, client, server), Endpoint(right, server, client)

    async def asyncSetUp(self):
        self.announcement = partial(announcement, medium=self.medium)
        self.enterContext(patch.object(sys, '_androp_xiaomi_beta', True, create=True))
        self.enterContext(patch.object(sys, '_androp_vendor_beta', False, create=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dest = self.root / 'received'
        self.dest.mkdir()
        self.source = self.root / '合成.bin'
        self.payload = bytes(range(256)) * (tx.CHUNK // 256) + b'!'
        self.source.write_bytes(self.payload)
        self.events, self.rows = [], []
        self.requested = asyncio.Event()
        for module in (engine, tx):
            self.enterContext(patch.object(module, 'emit', self.capture))
        self.mac, self.phone = engine.Engine(), engine.Engine()
        self.mac.native_discovery = native_discovery.NativeDiscovery(self.mac, self.capture, lyra_only=True)
        self.phone.lyra_receiver = rx.LyraReceiver(self.phone, self.capture)
        self.phone.destination, self.phone.name = str(self.dest), LABEL
        # Each engine's tasks (including to_thread) see only its own link.
        receiving = ContextVar('receiving', default=False)
        self.links = [MAC]
        self.enterContext(patch.object(vendor_lan, 'interfaces',
                                       lambda: [PHONE] if receiving.get() else self.links))
        self.enterContext(patch.object(rx, 'interfaces', return_value=[PHONE]))
        self.route = self.enterContext(patch.object(kcp, '_route', wraps=kcp._route))
        self.install_transports()
        self.install_mdns()
        # Stop the engines before restoring any network functions or closing
        # descriptors that may still have an event loop reader.
        self.addAsyncCleanup(self.shutdown)
        with patch.object(sys, 'platform', 'darwin'):
            token = receiving.set(True)
            try:
                await self.phone.command(dict(command='enabled', value=True))
            finally:
                receiving.reset(token)
            await self.mac.command(dict(command='enabled', value=True))
        await self.mac.command(dict(command='scan', value=True))
        await asyncio.wait_for(self.ready.wait(), 5)

    def install_transports(self):
        self.udp, listener = self.pair(socket.SOCK_DGRAM, UDP_PORT)
        self.tcp, accepted = self.pair(socket.SOCK_STREAM, TCP_PORT)
        sockets = {(PHONE, socket.SOCK_DGRAM): listener,
                   (MAC, socket.SOCK_DGRAM): self.udp, (MAC, socket.SOCK_STREAM): self.tcp}
        self.enterContext(patch.object(kcp, '_bound', lambda link, kind: sockets[link, kind]))
        loop = asyncio.get_running_loop()
        # Keep the real Express lane offer, peer checks and stream readers.
        server = Mock()
        server.getsockname.return_value = accepted.local
        self.enterContext(patch.object(rx, 'socket', socket=Mock(return_value=server)))
        self.enterContext(patch.object(rx, 'bind_interface'))

        async def accept(sock):
            self.assertIs(sock, server)
            await self.tcp.connected.wait()
            return accepted, accepted.peer

        self.enterContext(patch.object(loop, 'sock_accept', accept))

    def install_mdns(self):
        loop = asyncio.get_running_loop()
        self.listening, self.inbox = asyncio.Event(), asyncio.Queue()
        mdns, recvfrom = object(), loop.sock_recvfrom

        async def receive(sock, size):
            if sock is not mdns:
                return await recvfrom(sock, size)
            self.listening.set()
            return await self.inbox.get()

        self.enterContext(patch.object(loop, 'sock_recvfrom', receive))
        self.enterContext(patch.object(vendor_lan, 'listener', return_value=nullcontext(mdns)))
        self.enterContext(patch.object(vendor_lan, '_query_lyra'))
        self.ready = asyncio.Event()

        async def advertise(interface, address, port, device, name, callback):
            self.assertEqual((interface, address, name), (PHONE.interface, PHONE.address, LABEL))
            self.device = device
            self.reply = self.announcement(port, device=self.device)
            callback('lyra_advertising')
            self.ready.set()
            await asyncio.Future()

        self.enterContext(patch.object(rx, 'advertise', advertise))

    async def shutdown(self):
        for model in (self.mac, self.phone):
            await model.command(dict(command='enabled', value=False))
            jobs = list(model.jobs)
            for task in jobs:
                task.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)

    def capture(self, event, **data):
        if event == 'peers':
            self.rows = data['peers']
        elif event in ('transfer', 'diagnostic'):
            self.events.append((event, data))
            if event == 'transfer' and data['state'] == 'request':
                self.requested.set()

    async def inject(self, packet, host=PHONE.address, source_port=5353):
        # The next recvfrom is a barrier even for a packet that emits no row.
        await asyncio.wait_for(self.listening.wait(), 5)
        self.listening.clear()
        self.inbox.put_nowait((packet, (host, source_port)))
        await asyncio.wait_for(self.listening.wait(), 5)

    def transfers(self, direction):
        return [d for e, d in self.events if e == 'transfer' and d['direction'] == direction]

    def send(self, row):
        return self.mac.launch(self.mac.command(dict(
            command='send', request_id=uuid.uuid4().hex, peer=row['id'],
            peer_label=row['name'], paths=[str(self.source)], preserve_originals=False)))

    async def decide(self, row, accept):
        sending = self.send(row)
        async with asyncio.timeout(10):
            await self.requested.wait()
            request = self.transfers('receive')[-1]
            self.assertEqual((request['name'], request['total']), (self.source.name, len(self.payload)))
            self.assertEqual(self.transfers('send')[-1]['state'], 'waiting')
            self.assertTrue(self.udp.connected.is_set() and self.tcp.connected.is_set())
            self.assertEqual(self.tcp.sent, 0)
            self.assertEqual(list(self.dest.iterdir()), [])
            receiving = self.phone.session['task']
            await self.phone.command(dict(command='decision', id=request['id'], accept=accept))
            await asyncio.gather(sending, receiving)

    async def test_selected_handle_drives_channel_stream_and_receipt(self):
        await self.inject(self.announcement(42001), OTHER)
        other, = self.rows
        await self.inject(self.reply)
        selected, = [row for row in self.rows if row['id'] != other['id']]
        self.assertEqual(selected['name'], other['name'])
        self.assertEqual(selected['name'], LABEL)
        self.assertTrue(selected['id'].startswith('lyra:'))
        self.assertEqual(set(selected), {'id', 'name', 'brand', 'kind'})
        # The selected row is neither the first nor the last same-name peer.
        await self.inject(self.announcement(42003, device='05060708'), '192.168.23.40')
        await self.inject(self.announcement(42002, share=False), OTHER)
        self.assertEqual(len(self.rows), 3)
        self.assertIn(selected, self.rows)
        self.route.assert_not_awaited()

        # Observe decoded business messages only after real channel validation.
        messages, message = [], tx.Control.message
        at_receipt = []

        async def observe(control, tag, *args, **kwargs):
            body = await message(control, tag, *args, **kwargs)
            messages.append((tag, body.get(1)))
            if tag == 8:
                at_receipt.append((self.transfers('send')[-1]['state'],
                                   (self.dest / self.source.name).is_file()))
            return body

        # The selected advertisement controls sync; the service and proxy
        # still use the WLAN group.
        channel = tx.LyraChannel
        physical, logical, write_sdk = channel._physical, channel._logical, channel._write_sdk
        options = []

        async def sync(peer, kind, content, net=None):
            if kind == 1:
                fields = tx.fields(content)
                options.append(('sync', fields[3], fields[5]))
            return await physical(peer, kind, content, net)

        async def service(peer, expected):
            fields = await logical(peer, expected)
            if expected == 1:
                options.append(('service', fields[4], fields[6]))
            return fields

        async def proxy(peer, kind, payload):
            # PR #4's sender writes opcode 5 on the main channel. The guest
            # receiver decodes it in its own _proxy to also handle opcode 2.
            sent = await write_sdk(peer, kind, payload)
            if kind == 5:
                options.append(('proxy', tx.fields(payload)[3]))
            return sent

        with patch.object(tx.Control, 'message', observe), \
                patch.object(channel, '_physical', sync), \
                patch.object(channel, '_logical', service), \
                patch.object(channel, '_write_sdk', proxy):
            await self.decide(selected, True)
        advertised_medium = int(self.medium.split(b'=')[1])
        self.assertEqual(options, [('sync', advertised_medium, 128),
                                   ('service', 48, 128), ('proxy', 128)])
        outgoing = [c.args for c in self.route.await_args_list if c.args[2] == MAC.interface]
        self.assertEqual(outgoing, [(PHONE.address, UDP_PORT, MAC.interface, 0),
                                    (PHONE.address, TCP_PORT, MAC.interface, 0)])
        self.assertGreater(self.tcp.sent, len(self.payload))
        self.assertEqual(messages, [(1, 1), (2, 1), (7, 2), (8, 2)])
        self.assertEqual(at_receipt, [('confirming', True)])
        stages = {d.get('lan_step') for _, d in self.events if d.get('direction') == 'send'}
        self.assertTrue({'lyra_negotiate', 'lyra_key_agree', 'lyra_channel', 'lyra_express',
                         'receipt'} <= stages)
        self.assertIn('lan_lyra_dest_android', [d.get('detail') for _, d in self.events])
        sent = self.transfers('send')
        self.assertEqual([d['state'] for d in sent[-2:]], ['confirming', 'complete'])
        self.assertEqual(sent[-1]['completed'], len(self.payload))
        received = self.transfers('receive')[-1]
        self.assertEqual(received['state'], 'complete')
        saved, = self.dest.iterdir()
        self.assertEqual(saved.name, self.source.name)
        self.assertEqual(saved.read_bytes(), self.payload)
        self.assertEqual(received['files'], [dict(path=str(saved.resolve()), bytes=len(self.payload),
                                                  sha256=hashlib.sha256(self.payload).hexdigest())])

    async def test_declining_the_selected_offer_writes_no_file_bytes(self):
        await self.inject(self.reply)
        row, = self.rows
        await self.decide(row, False)
        for direction in ('send', 'receive'):
            states = [d['state'] for d in self.transfers(direction)]
            self.assertEqual(states[-1], 'declined')
            self.assertNotIn('transferring', states)
        self.assertEqual(self.tcp.sent, 0)
        self.assertEqual(list(self.dest.iterdir()), [])

    async def assert_stale(self, row):
        await asyncio.wait_for(self.send(row), 5)
        self.assertEqual([d['state'] for d in self.transfers('send')], ['failed'])
        self.assertTrue(any(d.get('lan_step') == 'lyra_kcp' and d.get('lan_outcome') == 'missing'
                            for _, d in self.events))
        self.route.assert_not_awaited()
        self.assertFalse(self.requested.is_set())
        self.assertEqual(self.tcp.sent, 0)

    async def test_no_cross_peer_port_or_retargeting_after_port_change(self):
        await self.inject(self.announcement(None))
        await self.inject(self.announcement(UDP_PORT, share=False), OTHER)
        self.assertEqual(self.rows, [])
        await self.inject(self.reply)
        old, = self.rows
        await self.inject(self.announcement(42003, device=self.device))
        await self.inject(self.announcement(UDP_PORT), OTHER)
        self.assertEqual(len(self.rows), 2)
        self.assertNotIn(old['id'], [row['id'] for row in self.rows])
        await self.assert_stale(old)

    async def test_expiry_at_picker_cap_without_another_peer_update(self):
        # Test the lifetime cap independently of exact-match withdrawals.
        with patch.object(native_discovery, 'time') as clock:
            clock.monotonic.return_value = 100
            await self.inject(self.reply)  # TXT TTL 120, picker cap 60
            row, = self.rows
            clock.monotonic.return_value = 159.999
            self.mac.publish_peers()
            self.assertEqual(self.rows, [row])
            clock.monotonic.return_value = 160
            await self.assert_stale(row)

    async def test_reopening_requires_new_selection_even_for_identical_reply(self):
        await self.inject(self.reply)
        old, = self.rows
        await self.mac.command(dict(command='scan', value=False))
        self.listening.clear()
        await self.mac.command(dict(command='scan', value=True))
        await self.inject(self.announcement(UDP_PORT, device=self.device, ttl=0))
        self.assertEqual(self.rows, [])
        await self.inject(self.reply)
        new, = self.rows
        self.assertNotEqual(new['id'], old['id'])
        await self.assert_stale(old)

    async def test_split_updates_cannot_extend_short_txt_lifetime(self):
        with patch.object(native_discovery, 'time') as clock:
            clock.monotonic.return_value = 100
            await self.inject(self.announcement(UDP_PORT, device=self.device, ttl=3))
            row, = self.rows
            clock.monotonic.return_value = 102
            await self.inject(self.announcement(None, device=self.device))
            await self.inject(self.announcement(UDP_PORT, share=False), OTHER)
            clock.monotonic.return_value = 103
            await self.assert_stale(row)

    async def test_selected_link_lost_before_dial_does_not_open_a_channel(self):
        await self.inject(self.reply)
        row, = self.rows
        self.links = []
        await asyncio.wait_for(self.send(row), 5)
        self.route.assert_awaited_once_with(PHONE.address, UDP_PORT, MAC.interface, 0)
        self.assertEqual(self.transfers('send')[-1]['state'], 'failed')
        self.assertFalse(self.udp.connected.is_set())
        self.assertFalse(self.requested.is_set())
        self.assertEqual(self.tcp.sent, 0)


class PrimaryWiFiPickerTransfer(XiaomiPickerTransfer):
    """Exercise the same selection, channel, decision and receipt with a 256 TXT."""
    medium = wlan.MEDIUM_256

    async def test_scan_requires_a_complete_on_link_offer_and_never_connects(self):
        for packet, host, port in (
            (self.reply, PHONE.address, 5354),
            (self.reply, MAC.address, 5353),
            (self.reply, '192.168.24.20', 5353),
            (self.reply, '192.168.23.255', 5353),
            (self.announcement(UDP_PORT, kind=14), PHONE.address, 5353),
            (self.announcement(UDP_PORT, medium=b'MediumType=512'), PHONE.address, 5353),
            (self.announcement(None), PHONE.address, 5353),
            (self.announcement(UDP_PORT, share=False), PHONE.address, 5353),
            (self.announcement(UDP_PORT, share=False, medium=wlan.WLAN), OTHER, 5353),
            (self.announcement(65535), PHONE.address, 5353),
            (self.announcement(UDP_PORT, ttl=0), PHONE.address, 5353),
        ):
            await self.inject(packet, host, port)
            self.assertEqual(self.rows, [])
        await self.inject(self.reply)
        self.assertEqual([row['name'] for row in self.rows], [LABEL])
        details = {d.get('detail') for event, d in self.events if event == 'diagnostic'}
        self.assertTrue({wlan.PORT_256, 'lan_lyra_share_wlan', 'lan_lyra_peer'} <= details)
        self.route.assert_not_awaited()
        self.assertFalse(self.udp.connected.is_set() or self.tcp.connected.is_set())
        self.assertFalse(self.requested.is_set())
        self.assertEqual(self.tcp.sent, 0)

    async def test_only_matching_medium_can_withdraw_selection(self):
        await self.inject(self.reply)
        row, = self.rows
        await self.inject(self.announcement(UDP_PORT, device=self.device, ttl=0, medium=wlan.WLAN))
        self.assertIsNotNone(self.mac.native_discovery.select(row['id']))
        await self.inject(self.announcement(UDP_PORT, device=self.device, ttl=0))
        await self.assert_stale(row)

    async def test_changed_medium_requires_reselection_even_at_the_same_port(self):
        await self.inject(self.announcement(UDP_PORT, device=self.device, medium=wlan.WLAN))
        old, = self.rows
        await self.inject(self.reply)
        current, = self.rows
        self.assertNotEqual(old['id'], current['id'])
        await self.assert_stale(old)
