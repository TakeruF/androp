# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Bounded Android ZIP preparation and incremental receipt on disk workers."""
import asyncio
from collections import Counter
import hashlib
import os
from pathlib import Path, PurePosixPath
import queue
import re
import stat
import struct
import tempfile
import threading
import unicodedata
import zipfile
import zlib

from received_files import mark_download


COPY_CHUNK = 1024 * 1024
MAX_PC_CENTRAL = 16 * 1024 * 1024
_MEDIA_ROW = re.compile(
    r'content://media/(?:external|external_primary)/(?:file|downloads|(?:images|audio|video)/media)/[0-9]{1,20}')
_DOCUMENT_PREFIX = 'content://com.android.providers.'
_DOCUMENT_ROW = re.compile(
    re.escape(_DOCUMENT_PREFIX) + r'(?:downloads\.documents/document/'
    r'|media\.documents/document/(?:image|video|audio):)([1-9][0-9]{0,18})')
_X300_DOWNLOAD_ROW = re.compile(
    r'content://media/external(?:_primary)?/downloads/([1-9][0-9]{0,18})')


def safe_name(raw):
    name = raw.replace('\\', '/'); path = PurePosixPath(name)
    if not name or path.is_absolute() or any(x in ('', '..', '.') for x in name.split('/')) or '\x00' in name:
        raise ValueError('Unsafe archive path')
    name = path.name
    if any(ord(c) < 32 or c in ':/' for c in name) or len(name.encode()) > 240:
        raise ValueError('Unsupported file name')
    return name


def _validate_archive(archive, expected_count, expected_size, basename):
    entries = [x for x in archive.infolist() if not x.is_dir()]
    if not 1 <= expected_count <= 10000 or len(entries) != expected_count:
        raise ValueError('File count mismatch')
    if sum(x.file_size for x in entries) != expected_size:
        raise ValueError('File size mismatch')
    for entry in archive.infolist():
        basename(entry.filename.rstrip('/'))
        mode = entry.external_attr >> 16
        if (stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                or entry.flag_bits & 1):
            raise ValueError('Unsupported archive entry')
    return entries


def _publish(temporary, name, size, digest, destination, saved, check_cancelled=None):
    with open(temporary, 'rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != digest:
            raise ValueError('Saved file readback mismatch')
    mark_download(temporary)
    for attempt in range(10000):
        if check_cancelled is not None:
            check_cancelled()
        final = destination / (name if not attempt else f'{Path(name).stem} ({attempt}){Path(name).suffix}')
        try:
            os.link(temporary, final)
            break
        except FileExistsError:
            continue
    else:
        raise ValueError('Too many files with the same name')
    saved.append({'path': str(final), 'bytes': size, 'sha256': digest})


def _pc_directory(spool, count):
    """Bound ZipFile's central-directory allocation for the PC writer's single-disk ZIP."""
    end = spool.seek(0, os.SEEK_END) - 22
    if end < 0:
        raise ValueError('Missing ZIP directory')
    spool.seek(end)
    sig, disk, start, here, entries, length, offset, comment = struct.unpack('<4s4H2IH', spool.read(22))
    if (sig != b'PK\x05\x06' or disk or start or here != count or entries != count or comment):
        raise ValueError('Invalid ZIP directory')
    if end < 20:
        raise ValueError('Missing ZIP entries')
    spool.seek(end - 20)
    if spool.read(4) == b'PK\x06\x07':
        # Android's ZipOutputStream emits ZIP64 when the data spans 4 GiB.
        end -= 76
        if end < 0:
            raise ValueError('Missing ZIP64 directory')
        spool.seek(end)
        marker, size, _, _, disk, start, here, entries, length64, offset64 = struct.unpack(
            '<4sQ2H2I4Q', spool.read(56))
        _, volume, position, volumes = struct.unpack('<4sIQI', spool.read(20))
        if (marker != b'PK\x06\x06' or size != 44 or disk or start or here != count
                or entries != count or length64 != length or offset not in (offset64, 0xffffffff)
                or volume or position != end or volumes != 1):
            raise ValueError('Invalid ZIP64 directory')
        offset = offset64
    elif offset == 0xffffffff:
        raise ValueError('Missing ZIP64 directory')
    if length > MAX_PC_CENTRAL or offset + length != end:
        raise ValueError('Invalid ZIP directory size')
    # ZipFile constructs one object per record even when the end record lies.
    spool.seek(offset)
    for _ in range(count):
        record = spool.read(46)
        if len(record) != 46 or record[:4] != b'PK\x01\x02':
            raise ValueError('Invalid ZIP directory record')
        ns, es, cs, disk = struct.unpack_from('<4H', record, 28)
        if disk or spool.seek(ns + es + cs, os.SEEK_CUR) > end:
            raise ValueError('Invalid ZIP directory entry')
    if spool.tell() != end:
        raise ValueError('Unexpected ZIP directory records')
    return offset


def _pc_local_header(spool, entry, *, document_batch=False):
    """Only the local CRC may be a placeholder. No compression or descriptors."""
    spool.seek(entry.header_offset)
    header = spool.read(30)
    if len(header) != 30:
        raise ValueError('Truncated local ZIP header')
    sig, version, flags, method, time, date, crc, packed, size, ns, es = struct.unpack('<4s5H3I2H', header)
    if (sig != b'PK\x03\x04' or flags != entry.flag_bits or flags & ~0x800
            or method != zipfile.ZIP_STORED or method != entry.compress_type
            or crc not in (0, entry.CRC) or packed != size):
        raise ValueError('Invalid local ZIP header')
    spool.seek(ns, os.SEEK_CUR)  # ZipFile.open checks the name against the directory.
    extra = spool.read(es)
    if size == 0xffffffff:
        # Both sizes of a STORED file are equal, including in the ZIP64 extra.
        if len(extra) < 20 or struct.unpack_from('<HHQQ', extra) != (1, 16, entry.file_size, entry.file_size):
            raise ValueError('Invalid ZIP64 sizes')
    elif size != entry.file_size:
        raise ValueError('ZIP file size mismatch')
    if document_batch or entry.filename.startswith(_DOCUMENT_PREFIX):
        # ChunkedFile.getLastModified() returns zero for content sources.
        # Only the PC writer's optional mtime and required ZIP64 fields
        # may accompany any label in a document batch, never an alternate path.
        modified = (1980 + (date >> 9), (date >> 5) & 15, date & 31,
                    time >> 11, (time >> 5) & 63, (time & 31) * 2)
        stamp = extra[20:] if entry.file_size >= 0xffffffff else extra
        values = (entry.file_size,) * 2 if entry.file_size >= 0xffffffff else ()
        if entry.header_offset >= 0xffffffff:
            values += (entry.header_offset,)
        prefix = struct.pack('<HH' + 'Q' * len(values), 1, 8 * len(values), *values) if values else b''
        if (entry.comment or entry.reserved or version != entry.extract_version or modified != entry.date_time
                or stamp not in (b'', struct.pack('<HHBI', 0x5455, 5, 1, 0))
                or entry.extra != prefix + stamp):
            raise ValueError('Invalid local ZIP header')
    return spool.tell() + entry.file_size


def _pc_storage_name(label):
    # PD2224 uses an absolute path. X300 Pro removes one leading slash.
    # Never open this path or create its directories.
    prefix = 'storage/emulated/0/'
    label = label.removeprefix('/')
    if not label.startswith(prefix):
        raise ValueError('Unsupported Android storage label')
    return safe_name(label[len(prefix):])


def _pc_labels(items, expected):
    """Match PD2224 and X300 Pro PC storage labels to approved files.

    The sender adds each queued source and its separate display name in the
    same order. X300 Pro appends the display name to a content source.
    Never dereference it or derive a destination from any portion of the URI.
    """
    media = any(item.filename.startswith('content:') for item in items)
    if not media and not any(item.filename.startswith('/') for item in items):
        return safe_name, set()
    if expected is None or any(safe_name(name) != name or any(
            unicodedata.category(c) in ('Cc', 'Cf') for c in name) for name, _ in expected):
        raise ValueError('Android storage labels require approved file names')
    if len({unicodedata.normalize('NFC', name).casefold() for name, _ in expected}) != len(items):
        raise ValueError('Ambiguous Android storage labels')
    if not media:
        return _pc_storage_name, set()
    document_count = sum(item.filename.startswith(_DOCUMENT_PREFIX) for item in items)
    mixed = 0 < document_count < len(items)
    labels = {}
    rows = set()
    last_offset = -1
    for item, (name, size) in zip(items, expected, strict=True):
        label = item.filename
        if item.header_offset <= last_offset or size != item.file_size:
            raise ValueError('ZIP order differs from the approved file list')
        last_offset = item.header_offset
        if document_count:
            # X300 i7.h.g resolves each SEND_MULTIPLE URI independently.
            # ChunkedFile appends "/" + _display_name to every retained URI.
            # Limit companions to the MediaStore.Downloads form in X300Archive.
            row, _, display = label.rpartition('/')
            match = _DOCUMENT_ROW.fullmatch(row)
            if not match and mixed:
                match = _X300_DOWNLOAD_ROW.fullmatch(row)
                # The external view can include the same primary download.
                # Fold the volume only for duplicate detection, never for saving.
                row = row.replace('/external_primary/', '/external/')
            if (not match or int(match[1]) >= 2**63 or display != name or not size or row in rows
                    or (mixed and not name.strip())
                    or any(c in name for c in '?#%') or not (item.flag_bits & 0x800 or label.isascii())):
                raise ValueError('Unsupported Android storage label')
            rows.add(row)
            labels[label] = name
        elif label.startswith('content:'):
            # Match the suffix verbatim, without decoding or normalizing it.
            # Both spellings of the same row refer to a single source.
            row = label if _MEDIA_ROW.fullmatch(label) else label.removesuffix('/' + name)
            if not size or not _MEDIA_ROW.fullmatch(row) or row in rows:
                raise ValueError('Invalid MediaStore label')
            rows.add(row)
            labels[label] = name
        elif _pc_storage_name(label) != name:
            raise ValueError('ZIP name differs from the approved file list')

    def basename(label):
        return labels[label] if label in labels else _pc_storage_name(label)
    return basename, labels.keys()


def _save_vivo_pc(spool, destination, count, total, saved, check_cancelled, expected):
    directory = _pc_directory(spool, count)
    staged = []
    with tempfile.TemporaryDirectory(prefix='.anDrop-', dir=destination) as workspace:
        with zipfile.ZipFile(spool) as archive:
            if archive.start_dir != directory or len(archive.infolist()) != count:
                raise ValueError('Invalid ZIP directory entries')
            basename, media = _pc_labels(archive.infolist(), expected)
            document_batch = any(label.startswith(_DOCUMENT_PREFIX) for label in media)
            entries = _validate_archive(archive, count, total, basename)
            if expected is not None:
                received = Counter((basename(item.filename), item.file_size) for item in entries)
                if received != Counter((safe_name(name), size) for name, size in expected):
                    raise ValueError('ZIP contents differ from the approved file list')
            position = 0
            for entry in sorted(entries, key=lambda item: item.header_offset):
                check_cancelled()
                if (entry.header_offset != position or entry.compress_size != entry.file_size
                        or entry.external_attr & 0x10 or stat.S_ISDIR(entry.external_attr >> 16)
                        or entry.filename != entry.orig_filename
                        or (entry.filename not in media and any(
                            c in ':\\' or unicodedata.category(c) in ('Cc', 'Cf') for c in entry.filename))):
                    raise ValueError('Unsupported PC archive entry')
                position = _pc_local_header(spool, entry, document_batch=document_batch)
                if position > directory:
                    raise ValueError('ZIP entry overlaps directory')
                name = basename(entry.filename)
                digest, length, crc = hashlib.sha256(), 0, 0
                with archive.open(entry) as source, tempfile.NamedTemporaryFile(dir=workspace, delete=False) as output:
                    while chunk := source.read(COPY_CHUNK):
                        check_cancelled()
                        length += len(chunk)
                        output.write(chunk)
                        digest.update(chunk)
                        crc = zlib.crc32(chunk, crc)
                    if length != entry.file_size or crc != entry.CRC:
                        raise ValueError('ZIP data mismatch')
                    output.flush()
                    os.fsync(output.fileno())
                    staged.append((output.name, name, length, digest.hexdigest()))
            if position != directory:
                raise ValueError('Unexpected data before ZIP directory')
        # A damaged last entry must not leave an apparently successful first file.
        for record in staged:
            check_cancelled()
            _publish(*record, destination, saved, check_cancelled)
    return saved


async def receive_vivo_pc_archive(chunks, archive_path, destination, count, total, progress, saved, *,
                                  expected_files=None):
    """Spool and validate the entire vivo PC STORED archive before publishing any file.

    Approved (name, size) pairs must match, including duplicates. Absolute
    Android storage labels additionally require unique approved basenames.
    MediaStore and document labels also require the approved manifest order.
    A document batch permits only named documents and named MediaStore downloads.
    The caller owns the fresh archive_path and its cleanup.
    """
    if type(count) is not int or type(total) is not int or not 1 <= count <= 10000 or total < 0:
        raise ValueError('Invalid PC transfer metadata')
    expected = None
    if expected_files is not None:
        if len(expected_files) != count:
            raise ValueError('Invalid PC transfer file count')
        expected = []
        declared = 0
        for name, size in expected_files:
            if not isinstance(name, str) or type(size) is not int or size < 0:
                raise ValueError('Invalid PC transfer file metadata')
            safe_name(name)
            expected.append((name, size))
            declared += size
        if declared != total:
            raise ValueError('Invalid PC transfer total')
    return await _receive_archive(chunks, archive_path, destination, count, total, progress, saved,
                                  expected=expected)


async def _receive_archive(chunks, archive_path, destination, count, total, progress, saved, *,
                           expected):
    if not 1 <= count <= 10000 or total < 0: raise ValueError('Invalid transfer metadata')
    destination = Path(destination).resolve(strict=True)
    if not destination.is_dir(): raise ValueError('Save folder is unavailable')
    incoming = queue.Queue(maxsize=2)
    stopped = threading.Event(); end = object(); state = {'written': 0}
    limit = total + max(COPY_CHUNK, count * 65536)
    iterator = chunks.__aiter__()
    def check_cancelled():
        if stopped.is_set(): raise InterruptedError('Archive receipt cancelled')
    def work():
        with Path(archive_path).open('x+b') as spool:
            def source():
                while True:
                    check_cancelled()
                    try: chunk = incoming.get(timeout=.1)
                    except queue.Empty: continue
                    if chunk is end: return
                    spool.write(chunk)
                    yield chunk
            source_chunks = source()
            for chunk in source_chunks:
                state['written'] = min(max(0, total - 1), state['written'] + len(chunk))
            check_cancelled()
            return _save_vivo_pc(spool, destination, count, total, saved, check_cancelled, expected)
    worker = asyncio.create_task(asyncio.to_thread(work))
    pending_read = None
    async def put(chunk):
        while True:
            if worker.done():
                await worker
                raise ValueError('ZIP decoder stopped before download completed')
            try:
                incoming.put_nowait(chunk)
                return
            except queue.Full:
                await asyncio.sleep(.001)
    async def read_next(): return await anext(iterator)
    try:
        downloaded = 0
        while True:
            pending_read = asyncio.create_task(read_next())
            done, _ = await asyncio.wait((pending_read, worker), return_when=asyncio.FIRST_COMPLETED)
            if worker in done:
                await worker
                raise ValueError('ZIP decoder stopped before download completed')
            try: chunk = pending_read.result()
            except StopAsyncIteration: break
            if not chunk: continue
            downloaded += len(chunk)
            if downloaded > limit: raise ValueError('Transfer exceeds declared size')
            await put(chunk)
            progress(state['written'], total)
        await put(end)
        result = await asyncio.shield(worker)
        progress(total, total)
        return result
    except BaseException:
        stopped.set()
        raise
    finally:
        if pending_read is not None:
            if not pending_read.done(): pending_read.cancel()
            await asyncio.gather(pending_read, return_exceptions=True)
        if not worker.done(): stopped.set()
        await asyncio.gather(worker, return_exceptions=True)
