# SPDX-License-Identifier: GPL-3.0-only
import asyncio
import base64
from contextlib import nullcontext
import hashlib
import ipaddress
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import dns.flags
import dns.message
import dns.rrset

from engine import Engine, bu
from lyra_control import ProtocolError
from lyra_discovery import candidates
from lyra_sender import send_selected


LINK = SimpleNamespace(address='192.168.1.2', network=ipaddress.ip_network('192.168.1.0/24'),
                       interface='en0')
NAME = 'Xiaomi Share'


def advertisement(*, medium=128, kind=1, instance='1234abcd', host='192.168.1.3',
                  interface='en0', port=5000, name=NAME, ttl=30, local_address=LINK.address):
    label = name.encode()
    appdata = (bytes([0, 0, kind]) + bytes.fromhex(instance) + b'\x01\x01\x80'
               + bytes([2, len(label)]) + label + b'\x0a\x03\x01' + port.to_bytes(2, 'big'))
    response = dns.message.Message(id=0)
    response.flags = dns.flags.QR
    response.answer.append(dns.rrset.from_text(
        f'{instance}._lyra-mdns._udp.local.', ttl, 'IN', 'TXT',
        f'"AppData={base64.b64encode(appdata).decode()}" "MediumType={medium}"'))
    link = SimpleNamespace(address=local_address, network=LINK.network, interface=interface)
    return list(candidates(response.to_wire(), (host, 5353), link, {local_address}))


class LyraFixture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = Engine()
        self.clock = Mock(return_value=100)
        self.events = self.enterContext(patch('engine.emit'))
        self.enterContext(patch('engine.time', SimpleNamespace(monotonic=self.clock)))

        async def observe(callback):
            self.observed = callback
            await asyncio.Future()

        self.enterContext(patch('engine.lyra_discovery.observe', observe))
        await self.engine.command({'command': 'scan', 'value': True})
        self.addAsyncCleanup(self.stop_scan)
        await asyncio.sleep(0)

    async def stop_scan(self):
        task = self.engine.lyra_task
        await self.engine.command({'command': 'scan', 'value': False})
        await asyncio.gather(task, return_exceptions=True)

    def discover(self, **fields):
        candidate, = advertisement(**fields)
        self.observed(candidate)
        return candidate

    def published(self):
        self.engine.publish_peers()
        self.assertEqual(self.events.call_args.args, ('peers',))
        return {p['id']: p for p in self.events.call_args.kwargs['peers']}

    def transfer_events(self):
        return [call.kwargs for call in self.events.call_args_list if call.args == ('transfer',)]


class LyraDeviceGroupsTests(LyraFixture):
    def test_routes_share_only_the_display_group_and_keep_the_legacy_phone_id(self):
        phone = self.discover()
        same_port = self.discover(medium=256)
        other_port = self.discover(port=6000)
        tablet = self.discover(kind=2)
        for kind in (0, 3, 5, 255):
            with self.subTest(kind=kind):
                self.assertEqual(advertisement(kind=kind), [])

        legacy = hashlib.sha256(b'1234abcd|\xc0\xa8\x01\x03|\x13\x88|en0|128|Xiaomi Share')
        self.assertEqual(phone.peer_id, 'lyra:' + legacy.hexdigest())
        published = self.published()
        self.assertEqual(set(published), {phone.peer_id, same_port.peer_id,
                                          other_port.peer_id, tablet.peer_id})
        self.assertEqual(len(published), 4)
        group = published[phone.peer_id]['lyra_group']
        tied = sorted((phone.peer_id, same_port.peer_id, other_port.peer_id))
        for endpoint, kind, medium, same_group in (
                (phone, 'phone', '128', True), (same_port, 'phone', '256', True),
                (other_port, 'phone', '128', True), (tablet, 'tablet', '128', False)):
            with self.subTest(kind=kind, medium=medium, port=endpoint.port):
                event = published[endpoint.peer_id]
                rank = tied.index(endpoint.peer_id) if same_group else 0
                self.assertEqual(event, {'id': endpoint.peer_id, 'name': NAME,
                                         'kind': kind, 'brand': 'Xiaomi',
                                         'lyra_group': event['lyra_group'], 'lyra_medium': medium,
                                         'lyra_rank': str(rank)})
                self.assertTrue(all(isinstance(v, str) for v in event.values()))
                self.assertEqual(event['lyra_group'] == group, same_group)
                self.assertRegex(event['lyra_group'], r'^[0-9a-f]{64}$')

    def test_group_requires_matching_device_evidence(self):
        base = self.discover()
        equivalent = self.discover(instance='1234ABCD', medium=256)
        separate = [self.discover(host='192.168.1.4'), self.discover(instance='1234abce'),
                    self.discover(interface='en1'), self.discover(name='Renamed'),
                    self.discover(name=NAME + '\u202e', medium=256, port=6000)]
        device = SimpleNamespace(address='ble-fixture')
        ad = SimpleNamespace(service_data={bu('3333'): b'112233445566-r--1-11-9',
                                           bu('3334'): NAME.encode()}, local_name=None)
        self.engine.discovered(device, ad)
        published = self.published()
        lyra = [p for p in published.values() if 'lyra_group' in p]
        self.assertEqual(len(lyra), 7)
        self.assertEqual(published[base.peer_id]['lyra_group'],
                         published[equivalent.peer_id]['lyra_group'])
        distinct = [published[c.peer_id]['lyra_group'] for c in [base, *separate]]
        self.assertEqual(len(set(distinct)), len(distinct))
        self.assertEqual(published[separate[-1].peer_id]['name'], NAME)
        ble, = [p for p in published.values() if 'lyra_group' not in p]
        self.assertEqual(ble['name'], NAME)
        self.assertNotIn('lyra_medium', ble)
        self.assertNotIn('lyra_rank', ble)

    async def test_send_uses_the_clicked_tablet_endpoint_and_keeps_its_medium(self):
        selected = self.discover(kind=2)
        preferred = self.discover(kind=2, medium=256, port=6000)
        group = self.published()[selected.peer_id]['lyra_group']
        sock = Mock()
        channel = Mock(negotiate=AsyncMock(), open_service=AsyncMock())
        express = Mock(send=AsyncMock())

        async def change_discovery(_medium, _stage):
            self.clock.return_value += 10
            self.discover(kind=2, medium=256, port=6001)
            self.assertNotIn(selected.peer_id, self.published())
            self.assertEqual(next(iter(self.engine.outgoing.values()))['peer_id'], selected.peer_id)

        channel.negotiate.side_effect = change_discovery
        with (tempfile.TemporaryDirectory() as folder,
              patch('lyra_sender.interfaces', return_value=[LINK]),
              patch('lyra_sender.lan_socket', return_value=nullcontext(sock)),
              patch('lyra_sender.Session', return_value=channel),
              patch('lyra_sender.Express', return_value=express),
              patch('lyra_sender.build_digest', return_value=b'fixture')):
            path = Path(folder) / 'test.txt'
            path.write_text('data')
            await self.engine.send(selected.peer_id, [str(path)])

        self.assertEqual(preferred.lyra_group, group)
        sock.connect.assert_called_once_with((selected.host, selected.port))
        channel.negotiate.assert_awaited_once()
        self.assertEqual(channel.negotiate.await_args.args[0], 128)
        channel.open_service.assert_awaited_once()
        express.send.assert_awaited_once()
        transfers = self.transfer_events()
        self.assertEqual([e['state'] for e in transfers], ['preparing', 'connecting', 'complete'])
        self.assertTrue(all(e['device_kind'] == 'tablet' and e['device_brand'] == 'Xiaomi'
                            and 'lyra_group' not in e and e['device_identifier'] is None
                            for e in transfers))

    async def test_expired_selection_never_falls_back_to_its_live_sibling(self):
        selected = self.discover(ttl=2)
        replacement = self.discover(port=6000, medium=256)
        published = self.published()
        group = published[selected.peer_id]['lyra_group']
        self.assertEqual(published[replacement.peer_id]['lyra_group'], group)

        def expire_while_preparing():
            self.clock.return_value = 102
            return [LINK]

        with (tempfile.TemporaryDirectory() as folder,
              patch('lyra_sender.interfaces', side_effect=expire_while_preparing),
              patch('lyra_sender.lan_socket') as lan_socket,
              patch('lyra_sender.build_digest', return_value=b'fixture'),
              patch('lyra_sender.send_selected', wraps=send_selected) as send):
            path = Path(folder) / 'test.txt'
            path.write_text('data')
            await self.engine.send(selected.peer_id, [str(path)])
            self.assertEqual([e['state'] for e in self.transfer_events()], ['preparing', 'failed'])
            self.assertEqual(set(self.published()), {replacement.peer_id})
            await self.engine.send(selected.peer_id, [str(path)])
            await self.engine.send(group, [str(path)])
            send.assert_awaited_once()
            self.assertIs(send.await_args.args[2], selected)
            lan_socket.assert_not_called()
        self.assertEqual([e['state'] for e in self.transfer_events()],
                         ['preparing', 'failed', 'failed', 'failed'])

    async def test_rejected_request_message_matches_device_kind_and_language(self):
        phone = self.discover()
        tablet = self.discover(kind=2)
        channel = Mock(negotiate=AsyncMock(), open_service=AsyncMock())
        express = Mock(send=AsyncMock(side_effect=ProtocolError('not_accepted')))
        with (tempfile.TemporaryDirectory() as folder,
              patch('lyra_sender.interfaces', return_value=[LINK]),
              patch('lyra_sender.lan_socket', return_value=nullcontext(Mock())),
              patch('lyra_sender.Session', return_value=channel),
              patch('lyra_sender.Express', return_value=express),
              patch('lyra_sender.build_digest', return_value=b'fixture')):
            path = Path(folder) / 'test.txt'
            path.write_text('data')
            for target, language, expected in (
                    (phone, 0, 'Phone did not accept the request.'),
                    (phone, 1, '手机未接受请求。'),
                    (tablet, 0, 'Tablet did not accept the request.'),
                    (tablet, 1, '平板未接受请求。')):
                with self.subTest(kind=target.kind, language=language):
                    with patch('engine.t', side_effect=lambda en, zh: (en, zh)[language]):
                        await self.engine.send(target.peer_id, [str(path)])
                    self.assertEqual(self.transfer_events()[-1]['detail'], expected)
