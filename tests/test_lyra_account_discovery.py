# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic account picker records and a stub Bonjour responder only."""
import asyncio
import base64
import json
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if __package__:
    from .test_lyra_discovery import INSTANCE, packet, record
else:
    from test_lyra_discovery import INSTANCE, packet, record
import lyra_advertise as ad
import lyra_channel
import lyra_discovery as mdns
import native_discovery as native


SHORT = '01AB23CD'
FULL = SHORT + 'EF' * 28
OTHER = '12345678'
APP = b'com.takeruf.anDrop.beta'
ROUTE = ('192.0.2.7', 'en7', 0)


def announcement(short=SHORT, kind=1, label=b'Phone', ttl=30):
    header = bytes([0, 0, kind]) + bytes.fromhex(short)
    body = (header + b'\x01\x01\x80' + bytes([2, len(label)]) + label
            + b'\x0a\x03\x01\x12\x34')
    app = b'AppData=' + base64.b64encode(body)
    txt = bytes([len(app)]) + app + b'\x0eMediumType=128'
    return record(INSTANCE, 16, txt, ttl=ttl)


def candidate(*args, **kwargs):
    return mdns.lyra_wlan_update(packet(answers=[announcement(*args, **kwargs)]))


def peer(short=SHORT, full=FULL, kind=1):
    return SimpleNamespace(short_id=short, full_id=full, device_type=kind)


class AccountDiscovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for flag in ('_androp_xiaomi_beta', '_androp_xiaomi_account_beta'):
            self.enterContext(patch.object(sys, flag, True, create=True))
        self.binding = SimpleNamespace(active=True, generation=1)
        self.engine = SimpleNamespace(
            xiaomi_binding=self.binding, _observe_enabled=True, scan_enabled=True,
            discovering=True, _observer_sleep=False, _observer_handoffs=0, busy=False,
            lan_check=None, trial=None, huawei_enabled=True, trusted_only=False,
            launch=asyncio.create_task, scan_diagnostic=Mock(), publish_peers=Mock())
        self.picker = native.NativeDiscovery(self.engine, Mock(), lyra_only=True)
        self.listen = self.enterContext(patch.object(native, 'observe'))

    def select(self, hint):
        self.assertTrue(self.picker._found(hint, *ROUTE))
        row, = self.picker.rows()
        return self.picker.select(row['id'])

    def test_only_authenticated_peer_fields_can_match_the_selected_header(self):
        target = self.select(candidate())
        self.assertTrue(target.matches_account_peer(peer()))
        for wrong in (
                None, SimpleNamespace(host=ROUTE[0], name='Phone'), peer(kind=True),
                peer(kind=2), peer(kind=21), peer(kind='1'), peer(kind=257),
                peer(short=OTHER), peer(full=OTHER + FULL[8:]),
                peer(OTHER, OTHER + FULL[8:]), peer(short=SHORT.lower()),
                peer(full=SHORT + 'ab' * 28), peer(full=FULL[:-1]),
                peer(full=FULL + '\n'), peer(full=SHORT + 'Z' * 56),
                peer(short=SHORT.encode()), peer(full=FULL.encode()), peer(full=None)):
            self.assertIs(target.matches_account_peer(wrong), False)
        with patch.object(native.time, 'monotonic', return_value=target.expires):
            self.assertFalse(target.matches_account_peer(peer()))
            self.assertIsNone(self.picker.select(target.handle))

    def test_same_route_name_and_port_never_retarget_selection(self):
        original = self.select(candidate())
        self.assertEqual(self.select(candidate()).handle, original.handle)
        other = self.select(candidate(OTHER))
        self.assertIsNone(self.picker.select(original.handle))
        self.assertFalse(other.matches_account_peer(peer()))
        self.assertTrue(other.matches_account_peer(peer(OTHER, OTHER + FULL[8:])))
        tablet = self.select(candidate(kind=2))
        self.assertIsNone(self.picker.select(other.handle))
        self.assertFalse(tablet.matches_account_peer(peer()))
        self.assertTrue(tablet.matches_account_peer(peer(kind=2)))

    def test_ambiguous_missing_or_unsupported_identity_does_not_create_a_row(self):
        self.assertIsNone(mdns.lyra_wlan_update(packet(
            answers=[announcement(), announcement(OTHER)])))
        for hint in (candidate('00000000'), candidate(kind=0), candidate(kind=21),
                     candidate(kind=3), mdns.LyraWLAN(4660, 'Phone', 10, 1)):
            self.assertFalse(self.picker._found(hint, *ROUTE))
        self.assertEqual(self.picker.rows(), [])

    def test_only_ephemeral_tags_are_retained_and_echoed_ids_are_not_labels(self):
        for label in (SHORT, 'Phone-' + SHORT.lower(), FULL):
            hint = candidate(label=label.encode())
            target = self.select(hint)
            self.assertIsNone(hint.name)
            self.assertTrue(target.matches_account_peer(peer()))
            row, = self.picker.rows()
            self.assertEqual(set(row), {'id', 'name', 'brand', 'kind'})
            self.assertEqual(row['name'], 'Xiaomi Share')
            self.assertTrue(row['id'].startswith('lyra:'))
            self.assertNotIn(SHORT, (json.dumps(row) + repr(target) + repr(hint)).upper())
            with patch.object(mdns, '_TAG_KEY', bytes(32)):
                self.assertFalse(target.matches_account_peer(peer()))

    async def test_goodbye_stops_selection_immediately(self):
        target = self.select(candidate())
        self.picker._found(candidate(ttl=0), *ROUTE)
        self.assertIsNone(self.picker.select(target.handle))
        withdrawing, = self.picker._targets.values()
        self.assertFalse(withdrawing.matches_account_peer(peer()))
        self.engine.discovering = False
        self.picker.sync()

    async def test_binding_changes_cancel_scans_and_invalidate_old_callbacks(self):
        callbacks = []

        async def observe(**kwargs):
            callbacks.append(kwargs['on_lyra'])
            await asyncio.Future()

        self.listen.side_effect = observe
        self.binding.active = False
        self.picker.sync()
        self.picker.refresh_lyra()
        await asyncio.sleep(0)
        self.listen.assert_not_awaited()
        self.assertFalse(self.picker._found(candidate(), *ROUTE))
        self.binding.active = True
        self.picker.sync()
        await asyncio.sleep(0)
        first = self.picker._active['lyra']
        callbacks[0](candidate(), *ROUTE)
        row, = self.picker.rows()
        self.binding.generation += 1
        self.assertIsNone(self.picker.select(row['id']))
        self.picker.sync()
        await asyncio.sleep(0)
        self.assertTrue(first.cancelled())
        callbacks[0](candidate(), *ROUTE)
        self.assertEqual(self.picker.rows(), [])
        callbacks[1](candidate(), *ROUTE)
        fresh, = self.picker.rows()
        self.assertNotEqual(row['id'], fresh['id'])
        self.binding.active = False
        self.assertFalse(self.picker.rows())
        self.assertIsNone(self.picker.select(fresh['id']))
        second = self.picker._active['lyra']
        self.picker.sync()
        await asyncio.sleep(0)
        self.assertTrue(second.cancelled())
        self.assertFalse(self.picker._targets)
        self.assertFalse(self.picker._active)

    def test_missing_binding_or_incomplete_build_cannot_enable_account_discovery(self):
        for setting in (patch.object(self.engine, 'xiaomi_binding', None),
                        patch.object(sys, '_androp_xiaomi_beta', False),
                        patch.object(self.binding, 'generation', True)):
            with setting:
                picker = native.NativeDiscovery(self.engine, Mock(), lyra_only=True)
                picker.sync()
                self.assertFalse(picker._active)
                self.assertFalse(picker._found(candidate(), *ROUTE))
                self.assertFalse(picker.rows())

    def test_ordinary_beta_keeps_legacy_candidates_and_has_no_account_tag(self):
        with (patch.object(sys, '_androp_xiaomi_account_beta', False),
              patch.object(self.engine, 'xiaomi_binding', None)):
            self.picker = native.NativeDiscovery(self.engine, Mock(), lyra_only=True)
            hint = candidate('00000000', kind=3)
            self.assertIsNone(hint.account_tag)
            self.assertEqual(self.select(hint).name, 'Phone')
            old = self.select(candidate())
        self.assertFalse(old.matches_account_peer(peer()))


class AccountAdvertisement(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for flag in ('_androp_xiaomi_beta', '_androp_xiaomi_account_beta', 'frozen'):
            self.enterContext(patch.object(sys, flag, True, create=True))
        self.enterContext(patch.object(sys, 'platform', 'darwin'))
        self.host = self.enterContext(patch.object(lyra_channel, 'bundle_id', return_value=APP.decode()))
        self.link = self.enterContext(patch.object(ad, '_link_index', return_value=7))
        self.enterContext(patch.object(ad, '_channel', return_value=None))
        self.api = self.enterContext(patch.object(ad, '_bonjour')).return_value

    async def publish(self, **kwargs):
        await ad.advertise('en7', '192.0.2.1', 4660, SHORT, 'My Mac', Mock(), **kwargs)

    async def test_wrong_mode_or_host_stops_before_interface_lookup(self):
        with self.assertRaises(ValueError):
            await self.publish()
        for setting in (patch.object(sys, '_androp_xiaomi_beta', False),
                        patch.object(sys, '_androp_xiaomi_account_beta', False),
                        patch.object(sys, 'frozen', False),
                        patch.object(self.host, 'return_value', 'com.takeruf.anDrop')):
            with setting, self.assertRaises(ValueError):
                await self.publish(account=True)
        self.link.assert_not_called()
        self.api.DNSServiceRegister.assert_not_called()

    async def test_only_own_mac_app_is_advertised_and_no_id_in_dns_names(self):
        loop = asyncio.get_running_loop()
        self.enterContext(patch.object(loop, 'add_reader'))
        self.enterContext(patch.object(loop, 'remove_reader'))
        self.api.DNSServiceCreateConnection.return_value = 0
        self.api.DNSServiceRefSockFD.side_effect = [11, 12]

        def address(*args):
            args[10](None, None, 0, 0, None)
            return 0

        self.api.DNSServiceRegisterRecord.side_effect = address
        self.api.DNSServiceRegister.return_value = -1  # Stop after inspecting the proposed TXT.
        with self.assertRaises(OSError):
            await self.publish(account=True)
        args = self.api.DNSServiceRegister.call_args.args
        self.assertTrue(args[3].startswith(b'anDrop (Mac)'))
        self.assertNotIn(SHORT.encode(), (args[3] + args[6]).upper())
        txt = args[9]
        self.assertIn(b'anDropApp=' + APP, txt)
        self.assertIn(b'anDropOS=Darwin', txt)
        self.assertIn(b'anDropSvc=' + APP + b':miLyraShareTransfer', txt)
        self.assertNotIn(b'com.xiaomi.', txt)
        self.assertNotIn(b'com.miui.', txt)
        body = base64.b64decode(txt[1:1 + txt[0]].removeprefix(b'AppData='), validate=True)
        self.assertEqual(body, struct.pack('!HBI', 0, 21, int(SHORT, 16))
                         + b'\x01\x01\x80\x02\x06anDrop\x0a\x03\x01\x12\x34')
        hint = mdns.lyra_wlan_candidate(packet(answers=[record(INSTANCE, 16, txt)]))
        self.assertEqual((hint.deviceType, hint.name, hint.port), (21, 'anDrop', 4660))

    def test_account_short_id_must_be_canonical_and_nonzero(self):
        for bad in (SHORT.lower(), '00000000', FULL, 'bad', None):
            with self.assertRaises(ValueError):
                ad._txt(4660, bad, 'My Mac', account=True)
