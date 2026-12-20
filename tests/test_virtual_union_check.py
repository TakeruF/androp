# SPDX-License-Identifier: GPL-3.0-only
import base64
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from scripts.research import virtual_union_check as lab


UNION = (7, UUID(lab.UNION_UUID).bytes[::-1])


def event(code=0x0314, name=b'Private Phone', address='private-address'):
    mi = code == 0x011e
    first = b'AB' + bytes(4) if mi else b'QTAxMD'
    more = bytes(8) + b'AB' if mi else b'ExQjJDM0Q0'
    fields = [UNION, (0x16, code.to_bytes(2, 'little') + first),
              (0x16, bytes(2) + more + name.ljust(16, b'\0') + b'\1')]
    return NS(address=address, data=NS(ad_structures=fields))


class ScanTests(unittest.TestCase):
    def test_explicit_single_matching_selection_consumed(self):
        for code, brand in ((0x0314, 'vivo'), (0x0315, 'iQOO'),
                            (0x038c, 'HONOR'), (0x011e, 'Xiaomi')):
            for selection in (None, 'JOVI', brand):
                scan = lab.Scan()
                scan.observe(event(code))
                scan.observe(event(code))
                address = scan.select(selection)
                self.assertEqual(address, 'private-address' if selection == brand else None)
                self.assertEqual(scan.report['candidates'], [brand])
                self.assertTrue(scan.report['paired'])
                for private in ('private-address', 'Private Phone', 'QTAxMD', 'ExQjJDM0Q0'):
                    self.assertNotIn(private, json.dumps(scan.report))
                self.assertIsNone(scan.select(brand))

    def test_no_callback_stitching_no_lab_or_malformed_candidates(self):
        first, second = event(), event()
        first.data.ad_structures.pop()
        second.data.ad_structures.pop(1)
        duplicate = event()
        duplicate.data.ad_structures.append(duplicate.data.ad_structures[1])
        extra = event()
        extra.data.ad_structures.append((3, b'\x33\x33'))
        wrong_order = event()
        wrong_order.data.ad_structures[0] = (7, UNION[1][::-1])
        for events in ([first, second], [event(name=b'anDropLab')], [duplicate],
                       [extra], [wrong_order], [event(), event(name=b'Other')],
                       [event(), event(name=b'Transfer Lab')]):
            scan = lab.Scan()
            for item in events:
                scan.observe(item)
            self.assertIsNone(scan.select('vivo'))
            self.assertEqual(scan.report['candidates'], [])

    def test_multiple_profiles_or_overflow_never_connect(self):
        for size in (2, 129):
            scan = lab.Scan()
            for i in range(size):
                scan.observe(event(address=str(i)))
            self.assertIsNone(scan.select('vivo'))
            self.assertEqual(scan.report['check'], 'union_ambiguous')
            if size == 129:
                self.assertEqual(scan.report['scan'], 'overflow')


def char(short, props, value=None):
    return NS(uuid=bytes.fromhex(short)[::-1], properties=props,
              read_value=AsyncMock(return_value=value))


def peer(*chars):
    return NS(request_mtu=AsyncMock(),
              discover_service=AsyncMock(return_value=[NS(uuid=b'\x55\x99')]),
              discover_characteristics=AsyncMock(return_value=chars))


class GattTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_status_and_use_production_brand_schema(self):
        key = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
            Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        payload = json.dumps(dict(state=0, mac='12:34:56:78:90:ab',
                                  dName='Private', key=base64.b64encode(key).decode())).encode()
        for raw, brand, expected in (
                (payload, 'vivo', 'union_ready'), (payload, 'HONOR', 'union_unsupported'),
                (b'{"state":1}', 'Xiaomi', 'union_busy'),
                (b'{"state":1,"state":0}', 'vivo', 'union_status_invalid')):
            write, status = char('9953', 8), char('9954', 2, raw)
            remote = peer(status, write)
            self.assertEqual(await lab._read(remote, brand), expected)
            remote.discover_service.assert_awaited_once_with("9955")
            status.read_value.assert_awaited_once_with()
            write.read_value.assert_not_awaited()

    async def test_no_read_with_missing_or_ambiguous_characteristics(self):
        read = char('9954', 2)
        write = char('9953', 8)
        for chars, expected in (
                ([read, char('9953', 4)], 'union_handoff_missing'),
                ([write, char('9954', 8)], 'union_status_missing'),
                ([write, read, read], 'union_ambiguous')):
            self.assertEqual(await lab._read(peer(*chars), 'vivo'), expected)
        read.read_value.assert_not_awaited()

    async def test_netsim_only_and_disconnect_on_failure(self):
        try:
            from bumble.core import AdvertisingData
            from bumble.transport import android_netsim
        except ImportError:
            self.skipTest("requires optional bumble[android]")
        observed = event()
        observed.data = AdvertisingData(observed.data.ad_structures)
        device = MagicMock(power_on=AsyncMock(), start_scanning=AsyncMock(),
                           stop_scanning=AsyncMock(), connect=AsyncMock())
        device.start_scanning.side_effect = lambda **kw: device.on.call_args.args[1](observed)
        with patch.object(android_netsim, 'open_android_netsim_transport') as transport, \
                patch('bumble.device.Device.with_hci', return_value=device), \
                patch('bumble.device.Peer', side_effect=ValueError('private-error')):
            for brand in (None, 'HONOR'):
                await lab._run(0, brand)
                device.connect.assert_not_awaited()
            result = await lab._run(0, 'vivo')
            transport.assert_awaited_with('127.0.0.1:0,name=androp-probe')
            device.connect.assert_awaited_once_with('private-address', timeout=8)
            device.connect.return_value.disconnect.assert_awaited_once_with()
            self.assertEqual(result['check'], 'union_read_failed')
            self.assertNotIn('private', json.dumps(result).lower())
