# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic file samples, privacy and resource limits for optional local previews."""
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Sources'))
from photo_preview import jpeg_size, jpeg_thumbnail, mta_thumbnail_fields, helper_path, png_thumbnail, png_size
from trial_samples import samples


class PreviewTests(unittest.TestCase):
    def test_only_fixed_samples(self):
        self.assertEqual(samples('text'), (('anDropFixture.txt', b'anDropFixture'),))
        self.assertEqual(samples('mixed'), samples('photo') + samples('pdf'))
        self.assertEqual(samples('pdf_first'), samples('pdf') + samples('photo'))
        self.assertEqual(samples('images')[0], samples('photo')[0])
        self.assertEqual(jpeg_size(samples('photo')[0][1]), (320, 208))
        self.assertTrue(samples('images')[1][1].startswith(b'\x89PNG\r\n\x1a\n'))
        for invalid in ('', 'photo.jpg', '../foo', ['pdf'], None):
            with self.assertRaises(ValueError):
                samples(invalid)

    @unittest.skipUnless(shutil.which('pdfinfo'), 'Requires pdfinfo')
    def test_pdf_sample_is_one_page_without_scripts(self):
        data = samples('pdf')[0][1]
        output = subprocess.check_output(['pdfinfo','-'], input=data).decode('utf-8')
        self.assertRegex(output, r'(?m)^Pages:\s+1$')
        self.assertRegex(output, r'(?m)^JavaScript:\s+no$')

    def test_fallbacks(self):
        photo = samples('photo')[0][1]
        with patch('photo_preview.subprocess.run') as run:
            for side in (0, -1, False, 1025, '200'):
                self.assertIsNone(jpeg_thumbnail(photo,max_side=side))
            for limit in (-1, True, 262145):
                self.assertIsNone(jpeg_thumbnail(photo,max_bytes=limit))
            self.assertIsNone(jpeg_thumbnail(b''))
            self.assertIsNone(jpeg_thumbnail(b'x'*(32*1024**2+1)))
            run.assert_not_called()
            run.side_effect = [OSError(), subprocess.TimeoutExpired('preview', 5)]
            for _ in range(2):
                self.assertIsNone(jpeg_thumbnail(photo))
            run.side_effect = None
            run.return_value.stdout = photo
            self.assertIsNone(jpeg_thumbnail(photo, max_side=100))
            self.assertIsNone(jpeg_thumbnail(photo, max_side=320, max_bytes=20))
            run.return_value.stdout = b'not a jpeg'
            self.assertIsNone(jpeg_thumbnail(photo))
        for value in (None, b'', photo[:-1], b'\xff\xd8\xff\xe0\0\0\xff\xd9',
                      b'\xff\xd8\xff\xc0\xff\xff\xff\xd9', samples('pdf')[0][1]):
            self.assertIsNone(jpeg_size(value))
            self.assertEqual(mta_thumbnail_fields('a', value), {})

    @unittest.skipUnless(sys.platform == 'darwin' and helper_path().exists(), 'Requires built preview helper')
    def test_reencoding_strips_source_fields_and_restricts_size(self):
        source = samples('photo')[0][1]
        # An APP1 marker and a comment must not pass through, even for a small image.
        marker = b'Exif\0\0TEST-ONLY-GPS'
        comment = b'TEST-ONLY-COMMENT'
        data = (source[:2] + b'\xff\xe1' + struct.pack('>H',len(marker)+2)+marker
                + b'\xff\xfe' + struct.pack('>H',len(comment)+2)+comment + source[2:])
        for image in (data, samples('images')[1][1]):
            png = png_thumbnail(image)
            self.assertEqual(png_size(png), (200,130))
            self.assertNotIn(b'eXIf', png)
            self.assertNotIn(b'TEST-ONLY', png)
            self.assertEqual(mta_thumbnail_fields('lab',png), {})
            self.assertEqual(mta_thumbnail_fields('lab',png,image_format='png')['thumbnail_width'],200)
            output = jpeg_thumbnail(image, max_side=200)
            self.assertEqual(jpeg_size(output), (200,130))
            self.assertNotIn(b'TEST-ONLY',output)
            self.assertNotIn(b'Exif\0\0',output)
            self.assertLessEqual(len(output), 32768)
            self.assertEqual(mta_thumbnail_fields('abc_4',output),
                             dict(thumbnail='/thumbnail?taskId=abc_4',thumbnail_width=200,thumbnail_height=130))
            self.assertEqual(mta_thumbnail_fields('abc_4',output,max_side=100),{})
            for task in ('../p', '', 'abc&taskId=1', '0'*129):
                self.assertEqual(mta_thumbnail_fields(task,output),{})
        self.assertIsNone(jpeg_thumbnail(samples('pdf')[0][1]))
        self.assertIsNone(jpeg_thumbnail(source, max_bytes=40))
        self.assertIsNone(jpeg_thumbnail(b'not an image'))
