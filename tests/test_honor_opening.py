# SPDX-License-Identifier: GPL-3.0-only
"""Clear WLAN greeting boundaries. No remote addresses or credentials."""
import asyncio
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import honor_contact as contact
from honor_native import DiscoveryOrigin
from honor_ble import Frame, encode_field as field


def hello(module=0, version=4, summary=b'020000000042', end=2, extra=b''):
    return Frame(module, field(1, bytes([version])) + field(3, summary) + extra
                 + field(5, bytes([end]))).encode()


class OpeningTests(unittest.IsolatedAsyncioTestCase):
    def test_compact_public_id_is_matched_only_inside_first_record(self):
        device = bytes.fromhex('02aabbccddee')
        compact = b'\x06' + device
        contact_hint = b'\x23abc'
        capability = b'\x82ab'

        def record(fields, flags=b'\x84\x81'):
            return bytes([9 + len(fields), 14]) + flags + bytes(6) + fields

        for fields in (compact, contact_hint + compact, compact + capability):
            for flags in (b'\x80\x01', b'\x84\x81', b'\x85\x01'):
                data = record(fields, flags)
                first = DiscoveryOrigin.from_record(data)
                second = DiscoveryOrigin.from_record(data)
                self.assertIsNotNone(first)
                self.assertNotEqual(first, second)
                self.assertNotIn(first.digest.hex(), repr(first))
                self.assertNotIn('02aabbcc', repr(first))
                for value in (b'02AABBCCDDEE', b'02aabbccdDee'):
                    self.assertEqual(contact.classify_opening(hello(summary=value), advertised=first), 'hello')
                self.assertEqual(contact.classify_opening(hello(), advertised=first), 'origin_changed')
                for n in range(len(data)):
                    self.assertIsNone(DiscoveryOrigin.from_record(data[:n]))

        for data in (record(compact + compact), record(capability + compact), record(compact + b'\x80'),
                     record(b'\x05' + device), record(b'\x26' + device), record(compact + b'\x83a'),
                     record(compact, b'\x80\x02'), record(b'') + b'\x08\x0f' + compact,
                     record(b'\x27' + compact)):
            self.assertIsNone(DiscoveryOrigin.from_record(data))

    def test_control_shape_requires_each_field_in_order(self):
        self.assertEqual(contact.classify_opening(hello()), 'hello')
        for frame in (hello(1), hello(version=3), hello(summary=b'123'), hello(summary=b'X' * 12),
                      hello(end=1), hello(extra=field(240, b'a')), hello(extra=field(245, b'b')),
                      hello(extra=field(240, b'') + field(243, b'abc')), hello() + hello()):
            self.assertEqual(contact.classify_opening(frame), 'unrecognized')

    def pair(self):
        sender, receiver = socket.socketpair()
        for sock in (sender, receiver):
            self.addCleanup(sock.close)
            sock.setblocking(False)
        return sender, receiver

    async def test_does_not_consume_next_frame(self):
        sender, receiver = self.pair()
        packet = hello(extra=field(240, bytes(1024)) + field(243, bytes(24)))
        await asyncio.get_running_loop().sock_sendall(sender, packet + b'next')
        self.assertEqual(await contact.read_opening(receiver), 'hello_extended')
        self.assertEqual(receiver.recv(32), b'next')

    async def test_protected_or_overlong_prefix_never_consumes_body(self):
        for header in (b'\x7f\x80\x81', b'\x7f\x80\x80\x80\x00\x00',
                       b'\x7f\x80\x80\x80\x15\x80', b'\x7f\x80\x80\x80\x00\xa0'):
            sender, receiver = self.pair()
            await asyncio.get_running_loop().sock_sendall(sender, header + b'unread')
            self.assertEqual(await contact.read_opening(receiver), 'unrecognized')
            self.assertEqual(receiver.recv(32), b'unread')

    async def test_partial_opening_stalls(self):
        sender, receiver = self.pair()
        await asyncio.get_running_loop().sock_sendall(sender, hello()[:6])
        with patch.object(contact, '_OPEN_WAIT', 0.05):
            self.assertEqual(await contact.read_opening(receiver), 'unrecognized')
