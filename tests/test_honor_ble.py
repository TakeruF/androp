# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic HnNearby BLE frames. The hashes come from the isolated OEM serializer."""
from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from honor_ble import MAX_VALUE, Frame, FrameStream, decode_fields, encode_field


class HonorBleTests(unittest.TestCase):
    def test_offline_oem_vectors(self):
        # Reproduce with virtual-union/oem.sh in codec mode.
        for module, tag, size, digest in (
            (0, 5, 1, 'bd0861888f2679d3e6b083b6854579f559884afcd1f372f3adaafae0e96e86f7'),
            (1, 127, 127, '7d5e5b216504295a4df0761cd2ec3c2b69f89968eaa25994a14326f0a66ad353'),
            (128, 128, 128, '2f6f1386d83e81fc373d75ddf84ee53c0aa68bae88c74a01b70b251c14a635a7'),
            (16384, 241, 257, '14a690681582d818be1d1962bead4785e0e16a66303d9c2cbf52596e67edb390'),
            (2097152, 1, 16384, '0f91a4a43e4f5eaa2b5a7b169b03ca1ced24fe73cbffabc749efb2955b42373c'),
        ):
            value = bytes((i + 2) % 256 for i in range(size))
            frame = Frame(module, encode_field(tag, value))
            self.assertEqual(sha256(frame.encode()).hexdigest(), digest)
            for capacity in (20, 182, 500, 503):
                with self.subTest(size=size, capacity=capacity):
                    stream = FrameStream()
                    frames = [f for chunk in frame.fragments(capacity) for f in stream.feed(chunk)]
                    stream.finish()
                    self.assertEqual(frames, [frame])
                    self.assertEqual(decode_fields(frames[0].data), ((tag, value),))

    def test_every_split_and_coalesced_frames(self):
        a = Frame(0, b'\x85\x81\x02')
        b = Frame(2097152, bytes(range(128)))
        self.assertEqual(a.encode().hex(), '7f80808083858102014e')
        pair = a.encode() + b.encode()
        for i in range(len(pair) + 1):
            stream = FrameStream()
            self.assertEqual(stream.feed(pair[:i]) + stream.feed(pair[i:]), [a, b])
            stream.finish()

    def test_no_incomplete_data_or_reuse_after_close(self):
        wire = Frame(128, b'private').encode()
        for i in range(1, len(wire)):
            stream = FrameStream()
            self.assertEqual(stream.feed(wire[:i]), [])
            with self.assertRaises(ValueError):
                stream.finish()
            with self.assertRaises(ValueError):
                stream.feed(wire)
        self.assertNotIn('private', repr(Frame(128, b'private')))

    def test_bad_headers_flags_and_checksum_close_stream(self):
        valid = Frame(0, b'x').encode()
        for malformed in (b'\x00', b'\x7f\x00\x80', b'\x7f\x00\x00\x00\x00',
                          b'\x7f\x01\x00\x00\x81', b'\x7f\x80\x80\x81',
                          b'\x7f\x80\x80\x80\x80', valid[:-1] + bytes([valid[-1] ^ 1]),
                          b'\x7f\x80\x81', b'\x7f\x80\x82', b'\x7f\x80\xff', bytes(513)):
            stream = FrameStream()
            with self.assertRaises(ValueError):
                stream.feed(malformed)
            with self.assertRaises(ValueError):
                stream.feed(valid)

    def test_tlv_limits_and_duplicates(self):
        fields = ((1, b''), (1, b'abc'), (241, b'\x00'))
        data = b''.join(encode_field(*item) for item in fields)
        self.assertEqual(decode_fields(data), fields)
        with self.assertRaises(ValueError):
            decode_fields(data, limit=2)
        for bad in (b'\x01', b'\x81', b'\x81\x82a', b'\x81\x00\x80', bytes(MAX_VALUE + 1)):
            with self.assertRaises(ValueError):
                decode_fields(bad)

    def test_encoder_limits(self):
        for n in (-1, True, MAX_VALUE + 1):
            with self.assertRaises(ValueError):
                Frame(n, b'x').encode()
        for capacity in (0, -1, True, 513):
            with self.assertRaises(ValueError):
                list(Frame(0, b'x').fragments(capacity))
        for data in (b'', bytes(MAX_VALUE + 1)):
            with self.assertRaises(ValueError):
                Frame(0, data).encode()
