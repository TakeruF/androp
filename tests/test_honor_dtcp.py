# SPDX-License-Identifier: GPL-3.0-only
"""Offline HONOR DTCP tests. All inputs are synthetic."""

import hashlib
import io
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from honor_dtcp import DTCPError, OfferedFile, Preview, Receiver, read_preview


NAME = 'anDropFixture.txt'


def utf(value):
    raw = value.encode('ascii') if isinstance(value, str) else value
    return struct.pack('>H', len(raw)) + raw


def fixture_preview(items=((NAME, 13),), *, total=13, count=None, kind=2, media=b''):
    if count is None:
        count = len(items)
    raw = struct.pack('>qii', total, 6, kind)
    raw += b''.join(utf(field) for field in ('Lab', 'text/plain', '', '', NAME))
    raw += struct.pack('>qi', total, count) + media + struct.pack('>i', len(items))
    for name, size in items:
        raw += utf('') + utf('') + utf(name) + struct.pack('>q', size) + utf('text/plain')
    return raw


EXPECTED = Preview(13, (OfferedFile(NAME, 13),))
VERSION = b'Huawei.DTCP.Version:700\n'


class Fragmented(io.BytesIO):
    def read(self, n):
        return super().read(min(2, n))


class PreviewTests(unittest.TestCase):
    def test_android_17_hnnearby_reference(self):
        # HnNearby 16.0.0.21 FileShareInfo.writeToDTCPStream on API 37.
        data = fixture_preview()
        self.assertEqual(len(data), 115)
        self.assertEqual(hashlib.sha256(data).hexdigest(),
                         'a6700a6e62d29783311b016493b5dcb14c7dfab028aba0ee54732319b81dab7b')
        self.assertEqual(read_preview(io.BytesIO(data)), EXPECTED)

    def test_fragmented_preview_preserves_next_record(self):
        source = Fragmented(fixture_preview() + b'next')
        self.assertEqual(read_preview(source), EXPECTED)
        self.assertEqual(source.read(2) + source.read(2), b'next')
        self.assertNotIn(NAME, repr(EXPECTED))

    def test_modified_utf8(self):
        # Java writeUTF encodes U+1F600 using two UTF-16 surrogate units.
        data = fixture_preview([(bytes.fromhex('eda0bdedb880') + b'.txt', 13)])
        source = io.BytesIO(data.replace(b'Lab', b'L\xc0\x80'))
        self.assertEqual(read_preview(source).files[0].name, '😀.txt')

    def test_invalid_modified_utf_or_unsafe_display_name(self):
        for name in (b'\xc0x', b'\xed\xa0\xbd', b'\x00x', b'x\xc0\x80',
                     '😀'.encode(), b'', 'a\u202eb'.encode(), '.', '..',
                     'a/b', '/file', 'a\\b', 'a:b', 'a\n', 'x' * 241):
            with self.subTest(name=name), self.assertRaises(DTCPError):
                read_preview(io.BytesIO(fixture_preview([(name, 13)])))

    def test_multiple_items_and_reject_collisions(self):
        raw = fixture_preview([('one', 10), ('two', 3)])
        self.assertEqual(read_preview(io.BytesIO(raw)).files,
                         (OfferedFile('one', 10), OfferedFile('two', 3)))
        for a, b in [('file', 'FILE'), ('é'.encode(), 'e\u0301'.encode())]:
            with self.assertRaises(DTCPError):
                read_preview(io.BytesIO(fixture_preview([(a, 10), (b, 3)])))

    def test_every_truncation(self):
        data = fixture_preview()
        for end in range(len(data)):
            with self.subTest(end=end), self.assertRaises(DTCPError):
                read_preview(io.BytesIO(data[:end]))

    def test_bad_types_sizes_or_counts(self):
        data = fixture_preview()
        for raw in (data[:11] + b'\x07' + data[12:], fixture_preview(kind=3),
                    b'\0' * 8 + data[8:], fixture_preview(total=-1),
                    fixture_preview([('x', -1)]), fixture_preview([('x', 12)]),
                    fixture_preview([('x', 14)]), fixture_preview(count=2),
                    fixture_preview(count=10001), fixture_preview([])):
            with self.assertRaises(DTCPError):
                read_preview(io.BytesIO(raw))

    def test_media_counts_and_skip_thumbnail(self):
        media = struct.pack('>i3si', 3, b'img', 27)
        media += b''.join(struct.pack('>Bii', i, 4, i == 1) for i in range(1, 4))
        self.assertEqual(read_preview(io.BytesIO(fixture_preview(kind=1, media=media))), EXPECTED)
        for bad in (struct.pack('>i', -1), struct.pack('>i', 2**31 - 1),
                    media[:-1] + b'\x02', media[:11] + b'\x03' + media[12:]):
            with self.assertRaises(DTCPError):
                read_preview(io.BytesIO(fixture_preview(kind=1, media=bad)))


class ReceiverTests(unittest.TestCase):
    def binding(self):
        receiver = Receiver(authenticated=True)
        self.assertEqual(receiver.start(), VERSION)
        sid = receiver.command(VERSION)
        self.assertRegex(sid, rb'^-?[0-9]+\n$')
        self.assertTrue(-2**31 <= int(sid) < 2**31)
        self.assertEqual(receiver.command(b'KeepConnect\n'), b'')
        return receiver, sid[:-1]

    def offered(self):
        receiver, sid = self.binding()
        source = Fragmented(utf(sid) + fixture_preview())
        self.assertEqual(receiver.bind_data(source), bytes(4))
        self.assertEqual(receiver.receive_preview(source), b'previewOK\n')
        self.assertEqual(receiver.state, 'decision')
        self.assertEqual(receiver.preview, EXPECTED)
        return receiver

    def confirmed(self):
        receiver = self.offered()
        self.assertEqual(receiver.accept(user_approved=True, available_bytes=13,
                                         hmtp_available=True), b'confirm\n')
        self.assertEqual(receiver.command(b'dfileCreateSocketServerReq\n'), b'')
        self.assertEqual(receiver.state, 'starting_hmtp')
        return receiver

    def test_auth_and_explicit_decision(self):
        for auth in (False, None, 'true', 1):
            with self.assertRaises(DTCPError):
                Receiver(authenticated=auth)
        receiver = self.offered()
        self.assertEqual(receiver.command(b'KeepAlive\n'), b'KeepAliveACK\n')
        for user, hmtp, space in ((False, True, 14), (True, False, 14), (True, True, None)):
            with self.assertRaises(DTCPError):
                receiver.accept(user_approved=user, hmtp_available=hmtp, available_bytes=space)
        self.assertEqual(receiver.reject(), b'reject\n')
        self.assertEqual(receiver.command(b'rejectOK\n'), b'')
        self.assertEqual(receiver.state, 'rejected')
        with self.assertRaises(DTCPError):
            receiver.accept(user_approved=True, hmtp_available=True, available_bytes=13)

    def test_wrong_version_or_binding(self):
        receiver = Receiver(authenticated=True)
        receiver.start()
        with self.assertRaises(DTCPError):
            receiver.command(b'Huawei.DTCP.Version:100\n')
        receiver, _ = self.binding()
        with self.assertRaises(DTCPError):
            receiver.bind_data(io.BytesIO(utf('different')))
        self.assertEqual(receiver.state, 'failed')

    def test_bad_preview_disables_session(self):
        receiver, sid = self.binding()
        receiver.bind_data(io.BytesIO(utf(sid)))
        with self.assertRaises(DTCPError):
            receiver.receive_preview(io.BytesIO(fixture_preview()[:-1]))
        self.assertEqual(receiver.state, 'failed')
        self.assertIsNone(receiver.preview)

    def test_unexpected_commands_never_start_server(self):
        for line in (b'dfileCreateSocketServerReq\n', b'DfileFinishOk\n', b'finishOK\n',
                     b'confirm\n', b'KeepAlive\nconfirm\n', b'KeepAlive', b'cancelACK\n'):
            receiver = self.offered()
            with self.assertRaises(DTCPError):
                receiver.command(line)
            self.assertEqual(receiver.state, 'failed')
            with self.assertRaises(DTCPError):
                receiver.hmtp_started()

    def test_no_space_and_cancel_both_directions(self):
        receiver = self.offered()
        self.assertEqual(receiver.accept(user_approved=True, available_bytes=12,
                                         hmtp_available=True), b'notEnoughSpace\n')
        receiver.command(b'spaceOK\n')
        self.assertEqual(receiver.state, 'no_space')
        receiver = self.offered()
        self.assertEqual(receiver.command(b'cancel\n'), b'cancelOK\n')
        receiver.command(b'cancelACK\n')
        self.assertEqual(receiver.state, 'cancelled')
        receiver = self.confirmed()
        self.assertEqual(receiver.cancel(), b'cancel\n')
        receiver.command(b'cancelOK\n')
        self.assertEqual(receiver.state, 'cancelled')

    def test_both_completion_orders(self):
        for peer_first in (True, False):
            receiver = self.confirmed()
            self.assertEqual(receiver.hmtp_started(), b'DfileStartServerOk\n')
            if peer_first:
                self.assertEqual(receiver.command(b'DfileFinishOk\n'), b'')
                self.assertEqual(receiver.state, 'peer_finished')
                receiver.files_verified(EXPECTED.files)
            else:
                receiver.files_verified(EXPECTED.files)
                self.assertEqual(receiver.state, 'verified')
                self.assertEqual(receiver.command(b'DfileFinishOk\n'), b'')
            self.assertEqual(receiver.state, 'complete')

    def test_peer_finish_and_wrong_file_are_not_success(self):
        for files in ((), (OfferedFile(NAME, 12),), (OfferedFile('different', 13),)):
            receiver = self.confirmed()
            receiver.hmtp_started()
            receiver.command(b'DfileFinishOk\n')
            with self.assertRaises(DTCPError):
                receiver.files_verified(files)
            self.assertEqual(receiver.state, 'failed')


if __name__ == '__main__':
    unittest.main()
