# SPDX-License-Identifier: GPL-3.0-only
"""Bounded FileShareInfo streams shared by Huawei and HONOR DTCP.

The outer session, framing, version selection and user consent belong to
the caller. File and thumbnail limits are local policy, not protocol maxima.
"""

from dataclasses import dataclass
import struct
import unicodedata

from file_types import file_mime_type
from photo_preview import jpeg_size


class DTCPError(ValueError):
    """Invalid, unsupported or out-of-sequence input. Discard the session."""


MAX_FILES = 500
MAX_PREVIEW = 4 * 1024 * 1024
MAX_THUMBNAIL = 32768  # local sending limit, below rt1.p's 900000-byte ceiling


@dataclass(frozen=True, repr=False)
class OfferedFile:
    name: str
    size: int


@dataclass(frozen=True)
class Preview:
    total_size: int
    files: tuple[OfferedFile, ...]


class Reader:
    """DataInputStream subset. Limit total work before reading each field."""

    def __init__(self, stream, limit):
        self.stream = stream
        self.remaining = limit

    def take(self, n):
        if not 0 <= n <= self.remaining:
            raise DTCPError('Invalid DTCP field length')
        self.remaining -= n
        value = bytearray()
        while len(value) < n:
            block = self.stream.read(n - len(value))
            if not block or len(block) > n - len(value):
                raise DTCPError('Incomplete DTCP field')
            value.extend(block)
        return bytes(value)

    def int32(self):
        return struct.unpack('>i', self.take(4))[0]

    def int64(self):
        return struct.unpack('>q', self.take(8))[0]

    def utf(self):
        # Java writeUTF prefixes an unsigned byte length. NUL is C0 80 and
        # supplementary characters are encoded as two UTF-16 surrogate units.
        raw = self.take(int.from_bytes(self.take(2), 'big'))
        if b'\0' in raw or any(b >= 0xf0 for b in raw):
            raise DTCPError('Invalid modified UTF-8')
        try:
            units = raw.replace(b'\xc0\x80', b'\0').decode('utf-8', 'surrogatepass')
            return units.encode('utf-16-be', 'surrogatepass').decode('utf-16-be')
        except UnicodeError:
            raise DTCPError('Invalid modified UTF-8') from None


def _skip_media(reader, count, has_counts):
    # Ignore thumbnail bytes, never render or persist incoming previews.
    reader.take(reader.int32())
    if not has_counts:
        return
    if reader.int32() != 27:
        raise DTCPError('Unexpected media metadata length')
    remaining = count
    for tag in (1, 2, 3):  # image, video, APK counts
        if reader.take(1)[0] != tag or reader.int32() != 4:
            raise DTCPError('Invalid media metadata')
        n = reader.int32()
        if not 0 <= n <= remaining:
            raise DTCPError('Invalid media metadata')
        remaining -= n


def _check_name(name, seen):
    if not isinstance(name, str) or len(name) > 240:
        raise DTCPError('Unsupported filename')
    key = unicodedata.normalize('NFC', name.casefold())
    if (not name.strip() or name in ('.', '..') or key in seen
            or any(c in '/\\:*?"<>|' for c in name)
            or any(unicodedata.category(c) in ('Cc', 'Cs', 'Zl', 'Zp')
                   or unicodedata.bidirectional(c) in ('LRE', 'RLE', 'LRO', 'RLO', 'PDF',
                                                       'LRI', 'RLI', 'FSI', 'PDI') for c in name)
            or len(name.encode()) > 240):
        raise DTCPError('Unsafe or ambiguous filename')
    seen.add(key)


def read_file_share(reader, *, has_counts, expected_total=None):
    """Read just the FileShareInfo body, starting at preview kind."""
    kind = reader.int32()
    if kind not in (1, 2):
        raise DTCPError('Unsupported preview')
    for _ in range(5):  # sender, type, content, source, display title
        reader.utf()
    total = reader.int64()
    if total < 0 or (expected_total is not None and total != expected_total):
        raise DTCPError('Conflicting preview sizes')
    count = reader.int32()
    if not 1 <= count <= MAX_FILES:
        raise DTCPError('Invalid file count')
    if kind == 1:
        _skip_media(reader, count, has_counts)
    if reader.int32() != count:
        raise DTCPError('Partial or conflicting file list')
    files = []
    names = set()
    remaining = total
    for _ in range(count):
        reader.utf()  # remote path, never a destination
        reader.utf()  # remote URI, never opened
        name = reader.utf()
        size = reader.int64()
        reader.utf()  # MIME hint
        if not 0 <= size <= remaining:
            raise DTCPError('Invalid item size')
        remaining -= size
        _check_name(name, names)
        files.append(OfferedFile(name, size))
    if remaining:
        raise DTCPError('Incomplete file sizes')
    return Preview(total, tuple(files))


def encode_utf(value):
    """Java writeUTF for Unicode scalar strings, including supplementary pairs."""
    try:
        raw = value.encode('utf-16-be')
    except UnicodeError:
        raise DTCPError('Invalid DTCP string') from None
    units = ''.join(chr(n) for n, in struct.iter_unpack('>H', raw))
    encoded = units.encode('utf-8', 'surrogatepass').replace(b'\0', b'\xc0\x80')
    if len(encoded) > 65535:
        raise DTCPError('DTCP string too large')
    return struct.pack('>H', len(encoded)) + encoded


def validated_total(files):
    if not 1 <= len(files) <= MAX_FILES:
        raise DTCPError('Unsupported batch size')
    total = 0
    names = set()
    for item in files:
        if not isinstance(item, OfferedFile) or type(item.size) is not int or item.size < 0:
            raise DTCPError('Invalid offer')
        _check_name(item.name, names)
        total += item.size
    if total >= 2**63:
        raise DTCPError('Excessive offer size')
    return total


def _mime(item):
    return file_mime_type(item.name, fallback='application/octet-stream')


def media_counts(files):
    """HnNearby t33.h in single-preview mode. Only preview a leading photo."""
    if not files or not _mime(files[0]).startswith('image/'):
        return None
    kinds = [_mime(f).split('/', 1)[0] for f in files]
    images, videos = kinds.count('image'), kinds.count('video')
    if images + videos == len(files):
        return images, videos, 0
    return None


def encode_file_share(files, *, has_counts, thumbnail=None, allow_single_video=False):
    """Encode a FileShareInfo body. The optional thumbnail is a locally generated JPEG."""
    total = validated_total(files)
    counts = media_counts(files) if thumbnail is not None else None
    if thumbnail is not None and allow_single_video and len(files) == 1 and _mime(files[0]).startswith('video/'):
        counts = (0, 1, 0)
    if counts:
        dimensions = jpeg_size(thumbnail)
        if not dimensions or max(dimensions) > 256 or len(thumbnail) > MAX_THUMBNAIL:
            raise DTCPError('Invalid local thumbnail')
    data = bytearray(struct.pack('>i', 1 if counts else 2))
    for value in ('anDrop', 'ImageInfo' if counts else 'FileInfo', '{content:content}', 'source', files[0].name):
        data.extend(encode_utf(value))
    data.extend(struct.pack('>qi', total, len(files)))
    if counts:
        data.extend(struct.pack('>i', len(thumbnail)))
        data.extend(thumbnail)
    if counts and has_counts:
        data.extend(struct.pack('>i', 27))
        for tag, n in enumerate(counts, 1):
            data.extend(struct.pack('>Bii', tag, 4, n))
    data.extend(struct.pack('>i', len(files)))
    for item in files:
        # FileShareInfoItem.setFileName sets path and filename to the same basename.
        name = encode_utf(item.name)
        data.extend(name + encode_utf('') + name + struct.pack('>q', item.size) + encode_utf(_mime(item)))
        if len(data) > MAX_PREVIEW:
            raise DTCPError('Oversize DTCP offer')
    return bytes(data)
