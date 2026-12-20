# SPDX-License-Identifier: GPL-3.0-only
"""Optional sender-side thumbnails from already selected local raster bytes."""
from __future__ import annotations

import re
import struct
import subprocess

from motion_photos import helper_path


def _jpeg_headers(data):
    """Yield length-checked marker spans up to the first scan, never pixel data."""
    if (not isinstance(data, bytes) or not data.startswith(b'\xff\xd8')
            or not data.endswith(b'\xff\xd9') or len(data) > 262144):
        return None
    pos = 2
    while pos + 4 <= len(data) - 2:
        if data[pos] != 255:
            return None
        marker = data[pos + 1]
        if marker == 255:
            pos += 1
            continue
        if marker == 0 or 0xD0 <= marker <= 0xD9:
            return None
        length = struct.unpack_from('>H', data, pos + 2)[0]
        pos += 2
        if length < 2 or pos + length > len(data) - 2:
            return None
        yield marker, pos - 2, pos + length
        if marker == 0xDA:
            return
        pos += length


def jpeg_size(data):
    """Read dimensions from a JPEG's SOF header, without decoding pixels."""
    for marker, start, end in _jpeg_headers(data):
        if marker in (0xC0, 0xC1, 0xC2):
            pos = start + 2
            length = end - pos
            if length < 11 or length != 8 + 3 * data[pos + 7]:
                return None
            height, width = struct.unpack_from('>HH', data, pos + 3)
            return (width, height) if width and height else None
    return None


def _thumbnail(data, max_side, max_bytes, command):
    if (not isinstance(data, bytes) or not 0 < len(data) <= 32 * 1024**2
            or type(max_side) is not int or not 1 <= max_side <= 1024
            or type(max_bytes) is not int or not 1 <= max_bytes <= 262144):
        return None
    try:
        return subprocess.run([str(helper_path()), command, str(max_side), str(max_bytes)],
                              input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              check=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def jpeg_thumbnail(data: bytes, *, max_side=256, max_bytes=32768) -> bytes | None:
    """Re-encode a single image on macOS. No source metadata, paths or temporary files."""
    image = _thumbnail(data, max_side, max_bytes, 'preview')
    size = jpeg_size(image)
    if size and max(size) <= max_side and len(image) <= max_bytes:
        # Even a fresh bitmap may acquire ImageIO's auto-generated EXIF
        # dimensions. Omit APP1 (EXIF/XMP) and COM from the wire image.
        result = bytearray(image[:2])
        for marker, start, end in _jpeg_headers(image):
            if marker == 0xDA:
                result.extend(image[start:])
                return bytes(result)
            if marker not in (0xE1, 0xFE):
                result.extend(image[start:end])
    return None


def png_size(data):
    if (not isinstance(data, bytes) or not 45 <= len(data) <= 262144
            or not data.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR')
            or not data.endswith(b'\x00\x00\x00\x00IEND\xaeB\x60\x82')):
        return None
    width, height = struct.unpack_from('>II', data, 16)
    return (width, height) if width and height else None


def png_thumbnail(data: bytes, *, max_side=200, max_bytes=32768) -> bytes | None:
    """MiShare's Union profile uses a PNG preview of the first media item."""
    image = _thumbnail(data, max_side, max_bytes, 'preview-png')
    size = png_size(image)
    if not size or max(size) > max_side or len(image) > max_bytes:
        return None
    # ImageIO may create an eXIf chunk even for a clean bitmap. Preserve
    # only pixel and colour chunks, including each retained chunk's CRC.
    pos = 8
    result = bytearray(image[:pos])
    while pos + 12 <= len(image):
        end = pos + 12 + struct.unpack_from('>I', image, pos)[0]
        if end > len(image):
            return None
        if image[pos + 4:pos + 8] in (b'IHDR', b'PLTE', b'IDAT', b'IEND', b'tRNS', b'sRGB', b'gAMA', b'cHRM'):
            result.extend(image[pos:end])
        pos = end
    return bytes(result) if pos == len(image) else None


def mta_thumbnail_fields(task_id, preview, *, max_side=256, image_format='jpeg'):
    """Reference the local preview by task. No file URLs or source paths."""
    if (not isinstance(task_id, str) or not re.fullmatch('[a-zA-Z0-9_-]{1,128}', task_id)
            or not isinstance(preview, bytes) or len(preview) > 32768
            or type(max_side) is not int or not 1 <= max_side <= 256):
        return {}
    if image_format not in ('jpeg', 'png'):
        return {}
    size = png_size(preview) if image_format == 'png' else jpeg_size(preview)
    if not size or max(size) > max_side:
        return {}
    return {'thumbnail': '/thumbnail?taskId=' + task_id,
            'thumbnail_width': size[0], 'thumbnail_height': size[1]}
