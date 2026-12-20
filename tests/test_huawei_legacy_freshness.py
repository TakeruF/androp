# SPDX-License-Identifier: GPL-3.0-only
"""Public Huawei Share discovery retries, with synthetic datagrams and time."""
import asyncio
import base64
import json
import sys
import unittest
from unittest.mock import Mock, patch

from test_huawei_discovery_legacy import Engine, HOST, LOCAL, mobile, runtime
from test_huawei_native_compat import record
from test_huawei_onehop import announce


def body(packet):
    return json.loads(packet.split(b'device_discover\xff', 1)[1][:-1])


class LegacyFreshness(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.clock = self.enterContext(patch.object(runtime, 'time')).monotonic
        self.clock.return_value = 10
        self.engine = Engine()
        self.engine.name = 'Mac A'
        self.share = self.engine.huawei
        self.share.enabled, self.share.local = True, LOCAL
        self.share.listener, self.share.port = object(), 12345
        self.share.identity, self.share.emit = 'fixture', Mock()

    def packets(self, host=HOST):
        return [base64.b64decode(c.kwargs['data']) for c in self.share.emit.call_args_list
                if c.args == ('huawei_datagram',) and c.kwargs['host'] == host]

    def retry(self, now):
        self.clock.return_value = now
        self.share._retry_legacy(now)

    def test_delayed_con_cannot_restore_old_name_after_hbn_reply(self):
        with patch.object(runtime.secrets, 'randbelow', return_value=750):
            self.share.datagram(record(mobile(serviceData='')))
        original = self.share.incoming_queries[HOST].copy()
        self.clock.return_value = 12  # Reply throttle elapsed, CON not yet due.
        self.engine.name = 'Mac B'
        self.share.sync_nearby_visibility()
        query = announce()
        self.share.datagram(record(query[:2] + b'\x00\x07' + query[4:]))
        self.assertNotIn(HOST, self.share._legacy_pending)
        self.clock.return_value = 12.75
        self.share.announce()

        replies = self.packets()
        rows = [body(p) for p in replies]
        self.assertEqual(len({(r['deviceId'], r['extendServiceData']) for r in rows}), 1)
        self.assertIn('summary:', rows[0]['extendServiceData'])
        self.assertEqual([r['devicename'] for r in rows], ['Mac A', 'Mac B'])
        self.assertEqual([p[:2] for p in replies], [b'\x40\x02', b'\x50\x02'])
        self.assertNotIn(HOST, self.share._legacy_pending)
        self.assertEqual(self.share.visible_peers(), [])
        self.assertEqual(self.share._incoming_candidates(HOST), [original])
        self.assertEqual(self.share._incoming_candidates(HOST), [])
        self.assertFalse(self.engine.trusted_ids or self.engine.decisions or self.engine.session)

    def test_enabling_publication_retires_only_the_con_for_the_answered_host(self):
        other = '192.168.30.4'
        tablet = dict(type=17, deviceId='tablet', wlanIp=other, coapUri=f'coap://{other}/device_discover')
        self.engine.scan_enabled = False
        with (patch.object(runtime.secrets, 'randbelow', return_value=0),
              patch.object(runtime.secrets, 'token_bytes', return_value=b'\xff\xff')):
            self.share.datagram(record(mobile(serviceData='')))
            self.share.datagram(record(mobile(**tablet), other))
        phone_con, = self.packets()
        tablet_con, = self.packets(other)
        query = self.share.incoming_queries[HOST].copy()
        routes = {key: peer.copy() for key, peer in self.share.peers.items()}
        self.assertEqual([p['kind'] for p in routes.values()], ['tablet'])

        self.engine.name, self.engine.scan_enabled = 'Mac B', True
        self.share.sync_nearby_visibility()
        self.clock.return_value = 11.999
        self.share.datagram(record(announce(**tablet), other))  # Still throttled.
        self.assertEqual(set(self.share._legacy_pending), {HOST, other})
        self.clock.return_value = 12  # First eligible NON and CON retry coincide.
        self.share.datagram(record(announce(serviceData='port:4444,')))
        self.assertEqual(set(self.share._legacy_pending), {other})
        self.share.announce()

        self.assertEqual([body(p)['devicename'] for p in self.packets()], ['Mac A', 'Mac B'])
        self.assertEqual([p[:2] for p in self.packets()], [b'\x40\x02', b'\x50\x02'])
        self.assertEqual(phone_con[2:4], tablet_con[2:4])
        self.assertEqual(self.packets(other), [tablet_con, tablet_con])
        self.assertFalse(self.share._legacy_pending)
        self.assertEqual(self.share.peers, routes)
        self.assertEqual(self.share._incoming_candidates(HOST), [query])
        self.assertEqual(self.share._incoming_candidates(HOST), [])

    def check_wake_reply(self, name):
        with (patch.object(self.engine, '_observer_sleep', True),
              patch.object(runtime.secrets, 'randbelow', return_value=1000)):
            self.share.datagram(record(mobile(serviceData='port:2468,')))
            self.clock.return_value = 11
            self.share.announce()
        self.engine.name = name
        self.share.sync_nearby_visibility()
        self.assertEqual(self.share._legacy_pending[HOST][0], 13)
        self.clock.return_value = 12
        self.share.datagram(record(announce(serviceData='port:4444,')))
        con, non = self.packets()
        old, new = body(con), body(non)
        self.assertNotIn('summary:', old.pop('extendServiceData'))
        self.assertIn('summary:', new.pop('extendServiceData'))
        self.assertEqual(old['devicename'], 'Mac A')
        self.assertEqual(old | {'devicename': name}, new)
        self.retry(13)
        self.assertEqual(self.packets(), [con, non])
        self.assertFalse(self.share._legacy_pending or self.share.incoming_queries)
        peer, = self.share.peers.values()
        self.assertEqual((peer['port'], peer['last']), (2468, 10))
        self.clock.return_value = 10 + runtime.PEER_LIFETIME
        self.assertEqual(self.share.visible_peers(), [])

    def test_wake_after_rename_does_not_replay_old_name_or_refresh_port(self):
        self.check_wake_reply('Mac B')

    def test_wake_retires_old_body_even_when_only_the_summary_changes(self):
        self.check_wake_reply('Mac A')

    def test_identical_public_body_keeps_original_con_despite_new_type_and_mid(self):
        with patch.object(runtime.secrets, 'token_bytes', side_effect=lambda n: b'\xff' * n):
            self.share.datagram(record(mobile(serviceData='')))
        pending = self.share._legacy_pending[HOST]
        self.clock.return_value = 12
        with patch.object(runtime.secrets, 'token_bytes', return_value=b'\0\0'):
            self.share.datagram(record(announce()))
        con, non = self.packets()
        self.assertEqual((con[:4], non[:4]), (b'\x40\x02\xff\xff', b'\x50\x02\0\0'))
        self.assertEqual(con[4:], non[4:])
        self.assertEqual(self.share._legacy_pending[HOST], pending)
        self.retry(pending[0])
        self.retry(pending[0] + 1)
        self.assertEqual(self.packets(), [con, non, con])

    def test_hbn_reply_does_not_supersede_nearby_business_three(self):
        self.share.datagram(record(mobile(bType=3, serviceData='')))
        due = self.share._legacy_pending[HOST][0]
        self.engine.name = 'Mac B'
        self.clock.return_value = 12
        self.share.datagram(record(announce()))
        self.retry(due)
        con, non, retry = self.packets()
        self.assertEqual([body(p)['bType'] for p in (con, non)], [3, 0])
        self.assertEqual(retry, con)

    def test_new_hbn_id_retires_query_but_keeps_current_port_on_both_builds(self):
        for beta in (False, True):
            with self.subTest(beta=beta), patch.object(sys, '_androp_vendor_beta', beta):
                self.clock.return_value += runtime.PEER_LIFETIME
                self.share.datagram(record(mobile(bType=5, serviceData='port:2468,')))
                route, = self.share.peers.values()
                original = route.copy()
                self.share.datagram(record(mobile(serviceData='')))
                self.assertIn(HOST, self.share.incoming_queries)
                self.assertEqual(HOST in self.share._legacy_pending, beta)
                self.share.emit.reset_mock()
                self.clock.return_value += 2
                self.share.datagram(record(announce(deviceId='other', serviceData='port:4444,')))
                self.assertEqual([p[:2] for p in self.packets()], [b'\x50\x02'] if beta else [])
                self.assertFalse(self.share._legacy_pending or self.share.incoming_queries)
                self.assertEqual(self.share._incoming_candidates(HOST), [original])

    def test_rename_without_hbn_query_preserves_routes_and_newer_retry(self):
        self.enterContext(patch.object(runtime.secrets, 'randbelow', side_effect=(0, 1000)))
        self.share.datagram(record(mobile()))
        old, = self.packets()
        self.clock.return_value = 11
        self.engine.name = 'Mac B'
        other = '192.168.30.4'
        tablet = mobile(type=17, deviceId='tablet', wlanIp=other, coapUri=f'coap://{other}/device_discover')
        self.share.datagram(record(tablet, other))
        current, = self.packets(other)
        self.assertEqual(body(current)['devicename'], 'Mac B')
        routes = {key: peer.copy() for key, peer in self.share.peers.items()}
        self.assertEqual({p['kind'] for p in routes.values()}, {'phone', 'tablet'})
        self.retry(14)  # Last eligible instant for the phone, first for the tablet.
        self.assertEqual(self.packets(), [old])
        self.assertEqual(self.packets(other), [current, current])
        self.assertFalse(self.share._legacy_pending)
        self.assertEqual(self.share.peers, routes)

    def test_same_public_bytes_retry_once_with_original_mid_even_if_raw_name_changes(self):
        prefix = '界' * 21  # 63 UTF-8 bytes, before the terminating NUL.
        self.engine.name = prefix + 'A'
        with patch.object(runtime.secrets, 'token_bytes', side_effect=lambda n: b'\xff' * n):
            self.share.datagram(record(mobile(serviceData='')))
        con, = self.packets()
        self.assertEqual(con[:4], b'\x40\x02\xff\xff')
        self.assertEqual(body(con)['devicename'], prefix)
        self.engine.name = prefix + 'B'
        self.share.datagram(record(b'\x60\x00\xff\xfe'))
        due = self.share._legacy_pending[HOST][0]
        self.retry(due - .001)
        self.assertEqual(self.packets(), [con])
        self.retry(due)
        self.retry(due + 1)
        self.assertEqual(self.packets(), [con, con])

    def test_matching_ack_or_reset_still_stops_retries(self):
        for business, code in ((0, b'\x60\x00'), (3, b'\x70\x00')):
            with self.subTest(business=business):
                self.share.emit.reset_mock()
                self.share.datagram(record(mobile(bType=business, serviceData='')))
                con, = self.packets()
                due = self.share._legacy_pending[HOST][0]
                self.share.datagram(record(code + con[2:4]))
                self.assertNotIn(HOST, self.share._legacy_pending)
                self.retry(due)
                self.assertEqual(self.packets(), [con])

    async def test_renamed_publication_does_not_grant_receive_permission(self):
        self.share.datagram(record(mobile(serviceData='')))
        self.engine.name = 'Mac B'
        self.retry(self.share._legacy_pending[HOST][0])
        candidate, = self.share._incoming_candidates(HOST)
        self.engine.trusted_only = True
        session = dict(id='incoming', protocol='huawei', central='', device_identifier=candidate['id'])
        with patch('engine.emit') as emit:
            self.assertFalse(await self.engine.approve_receive(session, {}, timeout=0))
        emit.assert_called_once_with('diagnostic', detail='receive_untrusted_sender', transfer_id='incoming')
        self.assertFalse(self.engine.trusted_ids or self.engine.decisions)

    async def test_other_transfer_and_pending_decision_survive_publication_change(self):
        self.share.datagram(record(mobile(serviceData='')))
        con, = self.packets()
        due = self.share._legacy_pending[HOST][0]
        self.enterContext(patch('engine.emit'))
        session = dict(id='other', protocol='vivo_pc', direction='receive', peer='Phone', central='', count=1)
        self.engine.session = session
        request = asyncio.create_task(self.engine.approve_receive(session, {'totalSize': 1}))
        await asyncio.sleep(0)
        decision = self.engine.decisions['other']
        self.engine.name = 'Mac B'
        self.retry(due)
        self.assertEqual(self.packets(), [con])
        self.assertFalse(self.share._legacy_pending)
        self.assertIs(self.engine.session, session)
        self.assertEqual(session['state'], 'request')
        self.assertIs(self.engine.decisions['other'], decision)
        self.assertFalse(decision.done())
        request.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await request
