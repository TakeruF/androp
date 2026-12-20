# SPDX-License-Identifier: GPL-3.0-only
"""Only ephemeral local data. These tests never attach to a Bluetooth controller or device."""
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from scripts.research.union_fixture_server import Session
from union_handoff import IncomingTrial, TrialGroup

RESEARCH = Path(__file__).resolve().parents[1]/'scripts/research'
sys.path[:0] = [str(RESEARCH/'virtual-union'), str(RESEARCH/'virtual-p2p/device')]
import handoff_trial as lab
import mac_test as mac


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.peer = Session()
        self.der = base64.b64decode(self.peer.public)
        self.expected = hashlib.sha256(self.der).hexdigest()
        self.status = json.dumps(dict(key=self.peer.public, state=0, mac='02:00:00:00:00:42')).encode()
        self.config = dict(ssid='DIRECT-AB-'+'a'*10, psk='b'*24, port=35000, freq=2412)
        self.group = lab.group_info(json.dumps(self.config))

    def test_fields_roundtrip_and_commitment(self):
        for brand in lab.BRANDS:
            with self.subTest(brand=brand):
                self.verify_fields(brand)

    def verify_fields(self, brand):
        data = TrialGroup(**self.group).encode(brand, self.status, self.expected)
        self.assertLessEqual(len(data), 512)
        parsed = json.loads(data)
        self.assertEqual(set(parsed), set(self.group)|{'key'})
        public = parsed.pop('key')
        self.assertNotEqual(public, self.peer.public)
        for key in ('mac','ssid','psk'):
            self.assertNotIn(self.group[key].encode(), data)
            parsed[key] = self.peer.crypt(public, base64.b64decode(parsed[key])).decode()
        self.assertEqual(parsed, self.group)
        self.assertEqual(lab.commitment(parsed), lab.commitment(self.group))
        for key, value in dict(id='c'*16, ssid='DIRECT-AB-'+'d'*10, port=35001,
                               freq=2437, psk='f'*24).items():
            self.assertNotEqual(lab.commitment(dict(parsed, **{key: value})), lab.commitment(parsed))
        with self.assertRaises(ValueError):
            lab.commitment(dict(parsed, mac='00:00:00:00:00:00'))

    def test_reject_wrong_peer_before_any_offer(self):
        for brand in lab.BRANDS:
            for status, pin in [(self.status, '0'*64),
                                (self.status.replace(b'00:42',b'00:44'), self.expected),
                                (self.status.replace(b'"state": 0', b'"state": 1'), self.expected)]:
                with self.assertRaises(ValueError):
                    TrialGroup(**self.group).encode(brand, status, pin)

    def test_only_transient_groups(self):
        for key, bad in [('port', True),('freq', False),('port', 0),('port', 65536),
                         ('psk','x'*24),('ssid','home'),('extra','anything')]:
            with self.assertRaises(RuntimeError):
                lab.group_info(json.dumps(dict(self.config, **{key:bad})))

    def test_mac_writes_only_after_pinned_status(self):
        read = SimpleNamespace(uuid=bytes.fromhex('5499'), properties=2,
                               read_value=AsyncMock(return_value=self.status))
        write = SimpleNamespace(uuid=bytes.fromhex('5399'), properties=8, write_value=AsyncMock())
        service = SimpleNamespace(uuid=bytes.fromhex('5599'))
        peer = SimpleNamespace(request_mtu=AsyncMock(), discover_service=AsyncMock(return_value=[service]),
                               discover_characteristics=AsyncMock(return_value=[read, write]))
        for key in ('0'*64, 'non-hex', None, 'あ'*64):
            with self.assertRaises(ValueError):
                asyncio.run(lab.exchange(peer, 'HONOR', key, self.group, None))
        # OShare includes a keyless path. It is not a valid trial handoff,
        # even when the expected peer is known from the other channel.
        status = json.loads(self.status)
        del status['key']
        read.read_value.return_value = json.dumps(status).encode()
        for brand in lab.BRANDS:
            with self.subTest(brand=brand), self.assertRaises(ValueError):
                asyncio.run(lab.exchange(peer, brand, self.expected, self.group, None))
        read.read_value.return_value = self.status
        write.write_value.assert_not_awaited()
        with patch.object(lab.asyncio, 'sleep', new_callable=AsyncMock) as delay:
            asyncio.run(lab.exchange(peer, 'HONOR', self.expected, self.group, 'timeout'))
            delay.assert_awaited_once_with(5.6)
        write.write_value.assert_not_awaited()
        with patch('builtins.print'):
            asyncio.run(lab.exchange(peer, 'HONOR', self.expected, dict(self.group,port=34567),
                                     'commitment_mismatch'))
        write.write_value.assert_awaited_once()
        call = write.write_value.await_args
        self.assertEqual(call.kwargs, {'with_response': True})
        self.assertEqual(json.loads(call.args[0])['port'], 34568)

    def prepare(self, clock=lambda: 0):
        session = IncomingTrial(clock=clock)
        central = object()
        group = TrialGroup(**self.group)
        packet = group.encode('HONOR', session.status(central), session.key_hash)
        return session, central, group, packet

    def test_unsolicited_write_and_second_session_are_rejected(self):
        first, central, group, packet = self.prepare()
        for had_read in (True, False):
            second = IncomingTrial()
            self.assertNotEqual(first.key_hash, second.key_hash)
            if had_read:
                second.status(central)
            with self.assertRaises(ValueError):
                second.accept(central, packet, expected_digest=group.digest())
            with self.assertRaises(ValueError):
                second.status(central)

    def test_incoming_consumed_once(self):
        session, central, group, packet = self.prepare()
        with self.assertRaises(ValueError):
            session.status(central)
        self.assertEqual(group, session.accept(central, packet, expected_digest=group.digest()))
        with self.assertRaises(ValueError):
            session.accept(central, packet, expected_digest=group.digest())
        self.assertNotIn(group.psk, repr(group))
        self.assertNotIn(group.ssid, repr(group))

    def test_oshare_short_and_unkeyed_offers_consume_the_trial(self):
        # db.c.i and db.c.j in OShare 17.25.5 can emit 4 or 6 fields.
        # Reject either shape and prevent retry with an old status key.
        for keys in (('id', 'mac', 'freq', 'port'),
                     ('id', 'mac', 'freq', 'port', 'ssid', 'psk')):
            session, central, group, valid = self.prepare()
            short = json.dumps({k: getattr(group, k) for k in keys}).encode()
            with self.subTest(fields=len(keys)):
                for packet in (short, valid):
                    with self.assertRaises(ValueError):
                        session.accept(central, packet, expected_digest=group.digest())

    def test_incoming_mi_options_and_missing_zero_frequency(self):
        for change in (None, {'G': True}, {'P': 3}, {'M': -1}, {'transfer_mode': 1}, {'unsupported': 0}):
            session = IncomingTrial('Xiaomi')
            central = object()
            group = TrialGroup(**dict(self.group, freq=0))
            fields = json.loads(group.encode('Xiaomi', session.status(central), session.key_hash))
            fields.pop('freq')
            fields.update(G=1, M=1, P=2, transfer_mode=0)
            if change:
                fields.update(change)
                with self.subTest(change=change), self.assertRaises(ValueError):
                    session.accept(central, json.dumps(fields).encode(), expected_digest=group.digest())
            else:
                self.assertEqual(group, session.accept(central, json.dumps(fields).encode(),
                                                       expected_digest=group.digest()))

    def test_incoming_mi_extensions_are_profile_specific(self):
        session, central, group, packet = self.prepare()
        fields = dict(json.loads(packet), G=1, M=1, P=2, transfer_mode=0)
        with self.assertRaises(ValueError):
            session.accept(central, json.dumps(fields).encode(), expected_digest=group.digest())

    def test_incoming_session_bound_to_peer_and_deadline(self):
        for cause in ('expired', 'peer', 'commitment', 'closed'):
            now = [1]
            session, central, group, packet = self.prepare(lambda: now[0])
            if cause == 'expired':
                now[0] += 5
            if cause == 'closed':
                session.close()
            with self.subTest(cause=cause), self.assertRaises(ValueError):
                session.accept(object() if cause == 'peer' else central, packet,
                               expected_digest='0'*64 if cause == 'commitment' else group.digest())
            with self.assertRaises(ValueError):
                session.accept(central, packet, expected_digest=group.digest())

    def test_incoming_invalid_fields_rejected_and_consume_key(self):
        for change in (lambda data: data[:-1]+b',"port":35000}', lambda _: b'x'*513,
                       lambda raw: raw.replace(b'35000',b'35001'),
                       lambda raw: raw.replace(b'35000',b'true'),
                       lambda raw: raw.replace(b'"key":"',b'"key":"!!!'),
                       lambda raw: raw.replace(b'"psk":"',b'"psk":"AAAA'),
                       lambda raw: raw[:-1]+b',"unknown":0}'):
            session, central, group, packet = self.prepare()
            with self.assertRaises(ValueError):
                session.accept(central, change(packet), expected_digest=group.digest())
            with self.assertRaises(ValueError):
                session.accept(central, packet, expected_digest=group.digest())


class MacP2PTests(unittest.TestCase):
    def setUp(self):
        self.config = dict(ssid='DIRECT-AB-'+'a'*10, psk='b'*24, port=35000, host='192.168.49.1')

    def test_read_only_test_endpoint(self):
        self.assertEqual(mac.validate(json.dumps(self.config)), self.config)
        for field, value in [('ssid','ordinary network'),('port',False),('psk',''),('host','127.0.0.1'),
                             ('host','8.8.8.8'),('host','169.254.1.1'),('port',22)]:
            with self.assertRaises(RuntimeError):
                mac.validate(json.dumps(dict(self.config, **{field:value})))

    def test_tcp_echo_exact_length(self):
        for reply in (mac.FIXTURE, b'', mac.FIXTURE+b'!', b'a'*13):
            first, second = socket.socketpair()
            with first, second:
                second.sendall(reply)
                second.shutdown(socket.SHUT_WR)
                if reply == mac.FIXTURE:
                    mac.echo(first)
                else:
                    with self.assertRaisesRegex(RuntimeError, 'mismatch'):
                        mac.echo(first)
                self.assertEqual(second.recv(14), mac.FIXTURE)
                self.assertEqual(second.recv(1), b'')

    def test_restore_checks_original_lease_and_only_forgets_test_group(self):
        saved = ('192.168.1.5','192.168.1.1','192.168.1.1')
        with patch.object(mac,'capture') as run, patch.object(mac.time,'sleep'), \
             patch.object(mac,'lease',side_effect=[('10.0.0.5','10.0.0.1','10.0.0.1'),saved]), \
             patch.object(mac,'saved',side_effect=[True,False]):
            mac.restore('en0',saved,'original',self.config['ssid'])
        self.assertEqual([c.args for c in run.call_args_list],[
            (mac.SETUP,'-setairportnetwork','en0','original'),
            (mac.SETUP,'-removepreferredwirelessnetwork','en0',self.config['ssid'])])


if __name__ == '__main__':
    unittest.main()
