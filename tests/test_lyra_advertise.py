# SPDX-License-Identifier: GPL-3.0-only
"""Offline publication tests. No Bonjour registrations or hardware access."""
import asyncio
import base64
import ipaddress
import socket
import struct
import sys
import unittest
from unittest.mock import Mock, patch

if __package__:
    from .test_lyra_discovery import SERVICE, name, packet, pointer, record
else:
    from test_lyra_discovery import SERVICE, name, packet, pointer, record
import lyra_advertise as ad
from lyra_discovery import LyraWLAN, classify_lyra_mdns, lyra_wlan_candidate
from network_routes import LANAddress


LINK = LANAddress('en0', '192.168.0.3', ipaddress.IPv4Network('192.168.0.0/24'))
DEVICE = '010203AB'
LABEL = 'anDrop 測試'
PORT = 0x1234


def reply(txt):
    # An mDNS responder can send the registered PTR with all resolution
    # records in the additional section. Reuse both the service and instance.
    host = name(b'androp-' + DEVICE.encode(), b'local')
    owner = pointer(12 + len(SERVICE) + 10)
    return packet(
        answers=[record(value=b'\x08' + DEVICE.encode() + pointer(12))],
        additional=[
            record(owner, 33, struct.pack('!HHH', 0, 0, PORT) + host, rrclass=0x8001),
            record(owner, 16, txt, rrclass=0x8001),
            record(host, 1, socket.inet_aton(LINK.address), rrclass=0x8001),
        ])


class AdvertisementTests(unittest.TestCase):
    def test_pr4_guest_fields_and_round_trip_through_compressed_dns_sd_reply(self):
        with patch.object(ad.time, 'time_ns', side_effect=AssertionError):
            txt = ad._txt(PORT, DEVICE.lower(), LABEL, channel=36)
        value = LABEL.encode()
        # Independent PR #4 f964409 vector for a 21-class PC and port 0x1234.
        expected = (bytes.fromhex('00 00 15 01 02 03 ab 01 01 80 02 0d')
                    + value + bytes.fromhex('0a 03 01 12 34'))
        data = b'AppData=' + base64.b64encode(expected)
        self.assertEqual(txt, bytes([len(data)]) + data + b'\x0eMediumType=128\x04CH=0')
        wire = reply(txt)
        self.assertEqual(classify_lyra_mdns(wire), 'advertisement')
        self.assertEqual(classify_lyra_mdns(wire, detailed=True), 'share_bitmap')
        self.assertEqual(classify_lyra_mdns(wire, detailed=True, picker=True), 'share_wlan')
        self.assertEqual(lyra_wlan_candidate(wire), LyraWLAN(PORT, LABEL, 120, 21))

    def test_unknown_channel_and_utf8_boundary(self):
        for port in (1024, 65534):
            for channel in (None, 0, 234, '42', True):
                with self.subTest(port=port, channel=channel):
                    txt = ad._txt(port, DEVICE, 'A' + '中' * 40, channel)
                    self.assertTrue(txt.endswith(b'\x04CH=0'))
                    self.assertEqual(lyra_wlan_candidate(reply(txt)), LyraWLAN(port, 'A' + '中' * 4, 120, 21))

    def test_bad_identity_or_port_rejected(self):
        for device in (None, '', '00000000', 'abcdefgh', 'abcdABCD5', '１２３４５６７８', '01:02:03:04'):
            with self.assertRaises(ValueError):
                ad._txt(PORT, device, LABEL)
        for port in (True, 0, 1023, 65535, 65536, None, '9000'):
            with self.subTest(port=port), self.assertRaises(ValueError):
                ad._txt(port, DEVICE, LABEL)
        for label in ('', None, 'a\0b', '    ', 'a\u202eb'):
            with self.assertRaises(ValueError):
                ad._txt(PORT, DEVICE, label)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS only')
    def test_system_library_exports_bindings_without_calling_them(self):
        api = ad._bonjour()
        self.assertEqual(len(api.DNSServiceRegister.argtypes), 12)
        self.assertEqual(len(api.DNSServiceRegisterRecord.argtypes), 12)


class BonjourLifetimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.api = self.enterContext(patch.object(ad, '_bonjour')).return_value
        self.enterContext(patch.object(ad, 'interfaces', return_value=[LINK]))
        self.enterContext(patch.object(ad.socket, 'if_nametoindex', return_value=5))
        self.channel = self.enterContext(patch.object(ad, '_channel', side_effect=AssertionError))
        self.readers, self.events, self.stages = {}, [], []
        self.waiting = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def attach(fd, callback, ref):
            self.readers[fd] = lambda: callback(ref)
            self.waiting.put_nowait(fd)

        def detach(fd):
            self.readers.pop(fd)
            self.events.append(('detach', fd))

        def register(ref, *args):
            ref._obj.value = 12 if args else 11
            return 0

        self.enterContext(patch.object(loop, 'add_reader', side_effect=attach))
        self.enterContext(patch.object(loop, 'remove_reader', side_effect=detach))
        self.api.DNSServiceCreateConnection.side_effect = register
        self.api.DNSServiceRegisterRecord.return_value = 0
        self.api.DNSServiceRegister.side_effect = register
        self.api.DNSServiceRefSockFD.side_effect = lambda ref: ref.value
        self.api.DNSServiceRefDeallocate.side_effect = lambda ref: self.events.append(('close', ref.value))
        self.api.DNSServiceProcessResult.return_value = 0

    def start(self):
        return asyncio.create_task(ad.advertise(
            LINK.interface, LINK.address, PORT, DEVICE, LABEL, self.stages.append))

    async def resolve_address(self, code=0):
        self.assertEqual(await asyncio.wait_for(self.waiting.get(), 1), 11)
        self.assertEqual(self.stages, [])
        self.api.DNSServiceRegister.assert_not_called()
        args = self.api.DNSServiceRegisterRecord.call_args.args
        self.assertEqual(args[2:10], (0x20, 5, b'androp-010203AB.local.', 1, 1, 4,
                                      socket.inet_aton(LINK.address), 0))
        args[10](11, 0, 0, code, None)

    async def resolve_service(self, code=0):
        self.assertEqual(await asyncio.wait_for(self.waiting.get(), 1), 12)
        self.assertEqual(self.stages, [])
        args = self.api.DNSServiceRegister.call_args.args
        self.assertEqual(args[1:8], (8, 5, DEVICE.encode(), b'_lyra-mdns._udp', b'local.',
                                     b'androp-010203AB.local.', socket.htons(PORT)))
        self.assertEqual(args[8], len(args[9]))
        self.assertEqual(lyra_wlan_candidate(reply(args[9])), LyraWLAN(PORT, LABEL, 120, 21))
        args[10](12, 0, code, None, None, None, None)
        await asyncio.sleep(0)

    async def test_success_requires_both_records_and_withdraws_on_cancel(self):
        task = self.start()
        await self.resolve_address()
        await self.resolve_service()
        self.channel.assert_not_called()
        self.assertEqual(self.stages, ['lyra_advertising'])
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.events, [('detach', 12), ('close', 12), ('detach', 11), ('close', 11)])
        self.assertFalse(self.readers)

    async def test_invalid_listener_port_never_registers(self):
        with self.assertRaises(ValueError):
            await ad.advertise(LINK.interface, LINK.address, 65535, DEVICE, LABEL, self.stages.append)
        self.api.DNSServiceCreateConnection.assert_not_called()
        self.api.DNSServiceRegisterRecord.assert_not_called()
        self.api.DNSServiceRegister.assert_not_called()
        self.assertFalse(self.stages)

    async def test_conflict_never_advertises_or_auto_renames(self):
        task = self.start()
        await self.resolve_address(-65548)
        with self.assertRaises(OSError):
            await task
        self.api.DNSServiceRegister.assert_not_called()
        self.assertFalse(self.stages or self.readers)

    async def test_service_error_releases_address_and_reader(self):
        task = self.start()
        await self.resolve_address()
        await self.resolve_service(-65548)
        with self.assertRaises(OSError):
            await task
        self.assertFalse(self.stages or self.readers)
        self.assertEqual(self.api.DNSServiceRefDeallocate.call_count, 2)

    async def test_timeout_releases_pending_registration(self):
        with patch.object(ad, '_SETUP_TIMEOUT', .02):
            with self.assertRaises(TimeoutError):
                await self.start()
        self.assertEqual(self.events, [('detach', 11), ('close', 11)])
        self.assertFalse(self.stages or self.readers)

    async def test_daemon_lost_after_announcement(self):
        task = self.start()
        await self.resolve_address()
        await self.resolve_service()
        self.api.DNSServiceProcessResult.return_value = -1
        self.readers[11]()
        with self.assertRaises(OSError):
            await task
        self.assertFalse(self.readers)
        self.assertEqual(self.stages, ['lyra_advertising'])

    async def test_no_foreign_loopback_wildcard_or_unscoped_registration(self):
        for interface, address in (('utun0', LINK.address), ('en1', LINK.address),
                                   ('en0', '192.168.0.8'), ('en0', '8.8.8.8'),
                                   ('en0', '127.0.0.1'), ('en0', '0.0.0.0'), ('en0', '::')):
            with self.assertRaises((OSError, ValueError)):
                await ad.advertise(interface, address, PORT, DEVICE, LABEL, self.stages.append)
        self.api.DNSServiceCreateConnection.assert_not_called()
