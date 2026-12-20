# SPDX-License-Identifier: GPL-3.0-only
"""Compare anDrop's DTCP 700 previews with independent HnNearby serializations."""
import base64
import io

from honor_dtcp import OfferedFile, encode_preview, read_preview
from honor_mta_formats import offer_fields

CASES = (
    (('anDrop.PDF',), False),
    (('anDrop.jpg',), True),
    (('anDrop.jpg', 'anDrop.png'), True),
    (('anDrop.jpg', 'anDrop.PDF'), False),
    (('anDrop.PDF', 'anDrop.jpg'), False),
    (('anDrop.jpg', 'clip.mp4'), True),
    (('photo.HEIC',), False),
    (('app.apk',), False),
    (('app.apk', 'anDrop.PDF'), False),
    (('anDrop.jpg', 'photo.jpeg'), True),
)


def verify_formats(result):
    jpeg = base64.b64decode(result['jpeg'], validate=True)
    if len(result['vectors']) != len(CASES) or len(result['mta']) != len(CASES):
        raise RuntimeError('Missing HONOR formats')
    for (names, media), encoded, mta in zip(CASES, result['vectors'], result['mta']):
        wire = base64.b64decode(encoded, validate=True)
        files = tuple(OfferedFile(name, 13 + i) for i, name in enumerate(names))
        if offer_fields([(f.name, f.size) for f in files]) != mta:
            raise RuntimeError(f'HONOR MTA field mismatch for {names}')
        expected = encode_preview(files, thumbnail=jpeg if media else None)
        stream = io.BytesIO(wire)
        if wire != expected or read_preview(stream).files != files or stream.read():
            raise RuntimeError(f'HONOR DTCP preview mismatch for {names}')
    previews = sum(media for _, media in CASES)
    print(f'HONOR DTCP 700: {len(CASES)} native format round trips matched, including {previews} JPEG previews', flush=True)
    print(f'HONOR MTA: {len(CASES)} native file lists and aggregate MIME fields matched', flush=True)
