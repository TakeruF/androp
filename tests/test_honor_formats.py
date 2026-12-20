# SPDX-License-Identifier: GPL-3.0-only
"""Offline HONOR MTA fields and DTCP 700 file/image declarations."""
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))

from honor_dtcp import DTCPError, OfferedFile, Receiver, encode_preview, read_preview
from honor_dtcp_files import send_batch
from honor_mta_formats import offer_fields, thumbnail_fields
from motion_photos import helper_path
from photo_preview import jpeg_size
from trial_samples import samples


# A SOF marker fixture for field framing only. The macOS test uses real rasters.
SOF = b'\xff\xd8\xff\xc0\x00\x0b\x08\x00\x08\x00\x10\x01\x01\x11\x00\xff\xd9'


def batch_preview(items):
    with tempfile.TemporaryDirectory() as folder:
        paths = [Path(folder) / name for name, data in items]
        for path, (_, data) in zip(paths, items):
            path.write_bytes(data)
        with send_batch(paths, authenticated=True, user_approved=True) as batch:
            tx, rx = batch.session, Receiver(authenticated=True)
            tx.command(rx.command(tx.command(rx.start())))
            profile = rx.bind_data(io.BytesIO(tx.bind_data()))
            wire = tx.send_preview(io.BytesIO(profile))
            if rx.receive_preview(io.BytesIO(wire)) != b'previewOK\n':
                raise AssertionError('Preview handshake failed')
            return wire


class HonorMTATests(unittest.TestCase):
    def test_file_list_and_aggregate_type(self):
        jpg, png = samples('images')
        pdf, = samples('pdf')
        for items, expected in (((pdf,), 'application/pdf'), ((jpg,), 'image/jpeg'),
                                ((jpg, png), 'image/*'), ((pdf, jpg), '*'), ((jpg, pdf), '*')):
            with self.subTest(expected=expected):
                types = {pdf: 'application/pdf', jpg: 'image/jpeg', png: 'image/png'}
                fields = offer_fields([(k, len(v)) for k, v in items])
                self.assertEqual(fields, {'file': [
                    {'name': k, 'size': len(v), 'mimeType': types[k, v]} for k, v in items
                ], 'mimeType': expected})
        self.assertEqual(offer_fields([('照片.HEIC', 1)])['mimeType'], 'image/heic')
        self.assertEqual(offer_fields([('file', 0)])['mimeType'], 'application/octet-stream')
        self.assertEqual(offer_fields([('x.JPG', 1), ('y.jpeg', 2)])['mimeType'], 'image/jpeg')
        app = offer_fields([('x.apk', 5), ('y.pdf', 7)])
        self.assertEqual(app['mimeType'], 'application/*')
        self.assertEqual(app['file'][0]['mimeType'], 'application/vnd.android.package-archive')

    def test_reject_invalid_entries(self):
        for bad in ([], [('', 2)], [('/local/file', 1)], [('..\\photo.jpg', 0)],
                    [('a\0b', 4)], [('a.jpg', -1)], [('a.jpg', True)], [('a.jpg', 2**63)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                offer_fields(bad)

    def test_thumbnail_task_path_and_dimensions(self):
        self.assertEqual(thumbnail_fields('a_1-b', SOF), {
            'thumbnail': '/thumbnail?taskId=a_1-b', 'thumbnail_width': 16, 'thumbnail_height': 8})
        for task in ('', 'a&b', '../', 'x?', 'a\n', 'a'*129, None):
            self.assertEqual(thumbnail_fields(task, SOF), {})
        for invalid in (None, b'', SOF[:-2], samples('photo')[0][1], SOF + b'x'*32768 + b'\xff\xd9'):
            self.assertEqual(thumbnail_fields('task', invalid), {})


class HonorDTCPFormatTests(unittest.TestCase):
    def test_mixed_use_fileinfo_in_both_orders(self):
        with patch('honor_dtcp_files.jpeg_thumbnail', side_effect=AssertionError):
            for items in (samples('mixed'), samples('mixed')[::-1]):
                files = tuple(OfferedFile(name, len(data)) for name, data in items)
                wire = batch_preview(items)
                self.assertEqual(wire, encode_preview(files, thumbnail=SOF))
                self.assertIn(b'FileInfo', wire)
                self.assertIn(b'application/pdf', wire)
                self.assertIn(b'image/jpeg', wire)
                self.assertNotIn(SOF, wire)
                self.assertEqual(read_preview(io.BytesIO(wire)).files, files)

    def test_no_preview_and_helper_failure_preserve_type(self):
        with patch('honor_dtcp_files.jpeg_thumbnail', return_value=None):
            wire = batch_preview((('bad.JPG', b'bad image'),))
        self.assertIn(b'FileInfo', wire)
        self.assertIn(b'image/jpeg', wire)
        self.assertNotIn(b'bad image', wire)
        wire = encode_preview([OfferedFile('photo.HEIC', 123)])
        self.assertIn(b'image/heic', wire)
        self.assertIn(b'FileInfo', wire)

    def test_media_counts_and_reject_inconsistent_total(self):
        photos = OfferedFile('a.jpg', 3), OfferedFile('b.png', 7)
        video = OfferedFile('c.mp4', 123)
        for files, counts in ((photos, (2, 0)), ((photos[0], video), (1, 1))):
            wire = encode_preview(files, thumbnail=SOF)
            self.assertEqual(struct.unpack_from('>ii', wire, 8), (6, 1))
            self.assertIn(b'ImageInfo', wire)
            tlv = struct.pack('>iBiiBiiBii', 27, 1, 4, counts[0], 2, 4, counts[1], 3, 4, 0)
            self.assertIn(struct.pack('>i', len(SOF)) + SOF + tlv, wire)
            self.assertEqual(read_preview(io.BytesIO(wire)).files, files)
            with self.assertRaises(DTCPError):
                read_preview(io.BytesIO(wire.replace(tlv, tlv[:-1] + b'\x01')))
        for file in (video, OfferedFile('app.apk', 3), OfferedFile('a.pdf', 7)):
            self.assertIn(b'FileInfo', encode_preview((file,), thumbnail=SOF))

    def test_invalid_local_thumbnail(self):
        for data in (b'', SOF[:-2], samples('photo')[0][1], SOF + b'x'*32768 + b'\xff\xd9'):
            with self.assertRaises(DTCPError):
                encode_preview((OfferedFile('a.jpg', 7),), thumbnail=data)

    @unittest.skipUnless(sys.platform == 'darwin' and helper_path().is_file(), 'needs macOS preview helper')
    def test_selected_image_snapshots_to_real_jpeg_preview(self):
        for items in (samples('images'), samples('images')[::-1]):
            wire = batch_preview(items)
            self.assertIn(b'ImageInfo', wire)
            start = wire.index(b'\xff\xd8')
            length = struct.unpack_from('>i', wire, start - 4)[0]
            self.assertLessEqual(length, 32768)
            jpeg = wire[start:start + length]
            width, height = jpeg_size(jpeg)
            self.assertTrue(0 < height < width <= 256)
            self.assertEqual(thumbnail_fields('test', jpeg)['thumbnail_width'], width)
            for _, data in items:
                self.assertNotIn(data, wire)
