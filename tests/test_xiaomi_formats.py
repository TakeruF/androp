# SPDX-License-Identifier: GPL-3.0-only
"""Mac-side MiShare format tests, independent of an Android account or device."""
import base64
import copy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / 'scripts/research'
sys.path[:0] = [str(ROOT / 'Sources'), str(RESEARCH / 'virtual-union'), str(RESEARCH / 'xiaomi-lyra-route')]
try:
    import mi_receive as lab
    import xiaomi_fixture as wire
    import xiaomi_mta_formats as union
    from trial_samples import samples
finally:
    del sys.path[:3]


def items(*names):
    return [(f'00000000-0000-4000-8000-{i:012d}', name, b'fixture') for i, name in enumerate(names, 1)]


class UnionOffers(unittest.TestCase):
    def test_media_only_uses_first_item_and_other_batches_use_wildcard(self):
        for files, mime in [
            (['a.pdf'], 'application/pdf'),
            (['a.jpg'], 'image/jpeg'),
            (['a.png', 'b.jpg'], 'image/png'),
            (['a.jpg', 'b.png'], 'image/jpeg'),
            (['a.MP4', 'b.heic'], 'video/mp4'),
            (['a.jpg', 'b.pdf'], '*/*'),
            (['a.pdf', 'b.jpg'], '*/*'),
            (['a.pdf', 'b.pdf'], '*/*'),
            (['a.unknown'], '*/*'),
        ]:
            with self.subTest(files=files):
                self.assertEqual(union.offer_fields([(f, 23) for f in files]), {'mimeType': mime})

    def test_invalid_offer_items_rejected_without_paths_or_file_urls(self):
        for batch in [[], [('../a.pdf', 1)], [('a.jpg', -1)], [('a.jpg', 2**63)],
                      [('file:///a.jpg', 1)], [('a.jpg', False)], [('a.jpg\0.pdf', 1)]]:
            with self.assertRaises(ValueError):
                union.offer_fields(batch)

    def test_only_png_preview_relates_to_current_task(self):
        png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk'
                               '+A8AAQUBAScY42YAAAAASUVORK5CYII=')
        self.assertEqual(union.thumbnail_fields('sample', png),
                         {'thumbnail': '/thumbnail?taskId=sample', 'thumbnail_width': 1, 'thumbnail_height': 1})
        for preview in [None, png[:-1], samples('photo')[0][1], samples('images')[1][1]]:
            self.assertEqual(union.thumbnail_fields('sample', preview), {})
        self.assertEqual(union.thumbnail_fields('sample&file=1', png), {})


class TypedOffers(unittest.TestCase):
    def setUp(self):
        self.tx = lab.transaction(45)

    def test_single_pdf_image_and_unknown_extensions(self):
        for name, mime in [('report?#.pDf', 'application/pdf'), ('photo.JPG', 'image/jpeg'),
                           ('Photo.HEIC', 'image/heic'), ('photo.png', 'image/png'),
                           ('photo.avif', 'image/avif'), ('photo.jpg.pdf', 'application/pdf'),
                           ('unknown', 'application/octet-stream')]:
            with self.subTest(name=name):
                entry, = items(name)
                info = wire._fields((1, name), (2, 7), (3, entry[0]), (4, hashlib.sha256(b'fixture').hexdigest()),
                                    (5, mime))
                self.assertEqual(self.tx.typed_offer([entry]),
                                 self.tx.message(1, (2, 'Lab'), (3, self.tx.job), (5, info)))

    def test_image_preview_is_opt_in_and_scoped_to_one_file(self):
        source = samples('mixed')[::-1]
        batch = [(tag, name, data) for tag, (name, data) in zip(lab.ITEMS, source)]
        with patch.object(wire, 'jpeg_thumbnail', return_value=b'thumbnail') as make:
            default = self.tx.typed_offer(batch)
            make.assert_not_called()
            typed = self.tx.typed_offer(batch, previews=True)
            make.assert_called_once_with(source[1][1], max_side=256, max_bytes=32768)
            make.return_value = None
            self.assertEqual(self.tx.typed_offer(batch, previews=True), default)
        info = []
        for (tag, name, data), mime in zip(batch, ('application/pdf', 'image/jpeg')):
            info.append(wire._fields((1, name), (2, len(data)), (3, tag),
                                     (4, hashlib.sha256(data).hexdigest()), (5, mime)))
        self.assertEqual(default, self.tx.message(1, (2, 'Lab'), (3, self.tx.job), (5, info[0]), (5, info[1])))
        self.assertEqual(typed, self.tx.message(1, (2, 'Lab'), (3, self.tx.job), (5, info[0]),
                                               (5, info[1] + b'\x42\x09thumbnail\x48\x01')))

    def test_thumb_limit_is_item_position_and_not_image_count(self):
        with patch.object(wire, 'jpeg_thumbnail', return_value=b'preview') as make:
            frame = self.tx.typed_offer(items('a.pdf', 'b.png', 'c.jpg', 'd.jpg'), previews=True)
        self.assertEqual(make.call_count, 2)
        self.assertEqual(frame.count(b'preview'), 2)
        self.assertEqual(frame.count(b'image/jpeg'), 2)

    def test_reject_ambiguous_or_invalid_entries(self):
        a, b = items('a.jpg', 'B.pdf')
        for batch in [[], [a, (a[0], *b[1:])], items('a.jpg', 'A.JPG'), items('é.pdf', 'e\u0301.pdf'),
                      items('../escape.png'), items('bad\\name.pdf'), items('x\0.jpg'), items(''),
                      items('x\u202e.pdf'), [('not-an-id', *a[1:])], [(*a[:2], bytearray())]]:
            with self.assertRaises(ValueError):
                self.tx.typed_offer(batch)

    def test_report_checks_pixels_order_mimes_and_receipt(self):
        report = {
            'events': '0s1sc', 'callbacks': ['offer', 'save0', 'save1', 'done5', 'end0'],
            'frames': [[0, base64.b64encode(self.tx.accept).decode()], [5, base64.b64encode(self.tx.done).decode()]],
            'format': {'kind': 'reverse', 'codecs': ['v2.d', 'w2.d', 'P1.d'],
                       'mimes': ['application/pdf', 'image/jpeg'], 'images': [[1, 256, 166]],
                       'union': {'mimeType': '*/*', 'png': [0, 0]}},
        }
        lab.check_format('reverse', report, True)
        for key, value in [('images', [[0, 256, 166]]), ('images', []),
                           ('mimes', ['image/jpeg', 'application/pdf']), ('codecs', ['P1.d']),
                           ('union', {'mimeType': 'application/pdf', 'png': [0, 0]})]:
            broken = copy.deepcopy(report)
            broken['format'][key] = value
            with self.assertRaises(RuntimeError):
                lab.check_format('reverse', broken, True)
        with self.assertRaises(RuntimeError):
            lab.check_format('reverse', dict(report, frames=[]), True)
