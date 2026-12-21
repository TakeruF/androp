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
from stream_unzip import NO_ENCRYPTION, NotStreamUnzippable, stream_unzip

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


def validate_archive(archive, expected_count, expected_size):
    return _validate_archive(archive, expected_count, expected_size, safe_name)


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


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


async def create_archive(files, archive_path):
    """Build the ZIP on a disk worker, opening one source file at a time."""
    stopped = threading.Event()
    def work():
        total = 0
        with zipfile.ZipFile(archive_path, 'w', zipfile.ZIP_STORED, allowZip64=True) as archive:
            for path in files:
                if stopped.is_set(): return
                info = path.stat()
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                try:
                    if not stat.S_ISREG(info.st_mode) or _identity(os.fstat(fd)) != _identity(info):
                        raise ValueError('Source changed before archive preparation')
                    source = os.fdopen(fd, 'rb')
                except BaseException:
                    os.close(fd)
                    raise
                with source, archive.open(path.name, 'w', force_zip64=True) as output:
                    copied = 0
                    while chunk := source.read(COPY_CHUNK):
                        if stopped.is_set(): return
                        output.write(chunk); copied += len(chunk)
                        if copied > info.st_size: raise ValueError('Source changed during archive preparation')
                    if copied != info.st_size or _identity(os.fstat(source.fileno())) != _identity(info):
                        raise ValueError('Source changed during archive preparation')
                    total += copied
        return total
    worker = asyncio.create_task(asyncio.to_thread(work))
    try:
        return await asyncio.shield(worker)
    except BaseException:
        stopped.set()
        await asyncio.gather(worker, return_exceptions=True)
        raise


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
                                  vivo_pc=True, expected=expected)


async def receive_archive(chunks, archive_path, destination, count, total, progress, saved, *, expected_name=None):
    """Publish CRC/size/readback-verified files while the ZIP is still arriving.

    A two-chunk queue applies backpressure. ZIP parsing, hashing and disk writes
    stay off the event loop. Already published files survive failure/cancellation.
    Central-directory metadata is checked before reporting overall success.
    """
    return await _receive_archive(chunks, archive_path, destination, count, total, progress, saved,
                                  vivo_pc=False, expected_name=expected_name)


async def _receive_archive(chunks, archive_path, destination, count, total, progress, saved, *,
                           vivo_pc, expected=None, expected_name=None):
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
        streamed = []; fallback = False
        with Path(archive_path).open('x+b' if vivo_pc else 'wb') as spool:
            def source():
                while True:
                    check_cancelled()
                    try: chunk = incoming.get(timeout=.1)
                    except queue.Empty: continue
                    if chunk is end: return
                    spool.write(chunk)
                    yield chunk
            source_chunks = source()
            if vivo_pc:
                for chunk in source_chunks:
                    state['written'] = min(max(0, total - 1), state['written'] + len(chunk))
                check_cancelled()
                return _save_vivo_pc(spool, destination, count, total, saved, check_cancelled, expected)
            try:
                for raw_name, size, contents in stream_unzip(source_chunks, allowed_encryption_mechanisms=(NO_ENCRYPTION,)):
                    check_cancelled()
                    try: decoded = raw_name.decode('utf-8')
                    except UnicodeDecodeError: decoded = raw_name.decode('cp437')
                    directory = decoded.endswith('/')
                    name = safe_name(decoded.rstrip('/') if directory else decoded)
                    if directory:
                        for chunk in contents:
                            check_cancelled()
                            if chunk: raise ValueError('Unsupported directory payload')
                        continue
                    # Some Android senders number ZIP entries by index. The
                    # one-file case may have a single literal "0/" prefix.
                    if expected_name is not None and (name != expected_name or decoded not in (expected_name, '0/' + expected_name)):
                        raise ValueError('File name mismatch')
                    if len(streamed) >= count: raise ValueError('File count mismatch')
                    if size is not None and (size < 0 or size > total - state['written']):
                        raise ValueError('File size mismatch')
                    fd, temporary = tempfile.mkstemp(prefix='.anDrop-', dir=destination)
                    try:
                        digest, length, crc = hashlib.sha256(), 0, 0
                        with os.fdopen(fd, 'wb') as output:
                            for chunk in contents:
                                check_cancelled()
                                length += len(chunk); state['written'] += len(chunk)
                                if state['written'] > total or (size is not None and length > size):
                                    raise ValueError('Unexpected file size')
                                output.write(chunk); digest.update(chunk); crc = zlib.crc32(chunk, crc)
                            output.flush(); os.fsync(output.fileno())
                        # Exhaustion of contents verifies the ZIP CRC/data descriptor.
                        if size is not None and length != size: raise ValueError('Incomplete file')
                        check_cancelled()
                        _publish(temporary, name, length, digest.hexdigest(), destination, saved)
                        streamed.append((raw_name, length, crc))
                    finally:
                        os.unlink(temporary)
            except NotStreamUnzippable:
                # Some STORED ZIPs omit local sizes. Preserve compatibility by
                # finishing the disk spool, then extracting their remaining files.
                fallback = True
                for _ in source_chunks: check_cancelled()
        check_cancelled()
        with zipfile.ZipFile(archive_path) as archive:
            entries = validate_archive(archive, count, total)
            if expected_name is not None and (len(entries) != 1 or entries[0].filename not in (expected_name, '0/' + expected_name)):
                raise ValueError('File name mismatch')
            # Check each central-directory entry against its local header and
            # ZIP overlap bounds without decompressing a second time.
            for entry in archive.infolist():
                with archive.open(entry):
                    pass
            def metadata(entry):
                return (entry.filename.encode('utf-8' if entry.flag_bits & 0x800 else 'cp437'), entry.file_size, entry.CRC)
            remaining = Counter(metadata(entry) for entry in entries)
            for record in streamed:
                remaining[record] -= 1
                if remaining[record] < 0: raise ValueError('ZIP local/central metadata mismatch')
            if fallback:
                state['written'] = sum(item['bytes'] for item in saved)
                for entry in entries:
                    record = metadata(entry)
                    if remaining[record] <= 0: continue
                    check_cancelled()
                    fd, temporary = tempfile.mkstemp(prefix='.anDrop-', dir=destination)
                    try:
                        digest, length = hashlib.sha256(), 0
                        with os.fdopen(fd, 'wb') as output, archive.open(entry) as source:
                            while chunk := source.read(COPY_CHUNK):
                                check_cancelled()
                                length += len(chunk); state['written'] += len(chunk)
                                if length > entry.file_size or state['written'] > total: raise ValueError('Unexpected file size')
                                output.write(chunk); digest.update(chunk)
                            output.flush(); os.fsync(output.fileno())
                        if length != entry.file_size: raise ValueError('Incomplete file')
                        check_cancelled()
                        _publish(temporary, safe_name(entry.filename), length, digest.hexdigest(), destination, saved)
                        remaining[record] -= 1
                    finally:
                        os.unlink(temporary)
            if any(remaining.values()) or len(saved) != count or sum(item['bytes'] for item in saved) != total:
                raise ValueError('ZIP file count or size mismatch')
        return saved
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


def _vivo_union_header(header, total):
    """PD2224's peer writer emits one STORED local record, with no directory."""
    from datetime import datetime
    sig, version, flags, method, time, date, crc, packed, size, ns, es = struct.unpack_from(
        '<4s5H3I2H', header)
    if (sig != b'PK\x03\x04' or version != 10 or flags != 0x800 or method != zipfile.ZIP_STORED
            or packed != total or size != total or not 1 <= ns <= 4096 or es > 20):
        raise ValueError('Invalid vivo peer file header')
    # Only the timestamp varies independently of the agreed name, size and data.
    datetime(1980 + (date >> 9), (date >> 5) & 15, date & 31,
             time >> 11, (time >> 5) & 63, (time & 31) * 2)
    return crc, ns, es


def _vivo_union_label(header, length, expected_name):
    # This label describes the origin on Android. Never open it as a URI,
    # resolve it as a filesystem path, or derive a destination name from it.
    label = header[30:30+length].decode('utf-8')
    extra = header[30+length:]
    if label.startswith('/storage/emulated/'):
        components = label.split('/')[3:]
        if (len(components) < 2 or not re.fullmatch(r'[0-9]{1,6}', components[0])
                or any(p in ('', '.', '..') for p in components) or '\\' in label
                or any(unicodedata.category(c) in ('Cc', 'Cf') for c in label)
                or components[-1] != expected_name):
            raise ValueError('Invalid vivo file label')
        # PD2224 e6.c writes Long.toString(File.lastModified()) for nonzero
        # times. Files from before September 2001 have fewer than 13 digits.
        # Only validate this metadata. Never apply it to a local path.
        if extra and (not re.fullmatch(rb'-?[1-9][0-9]{0,18}', extra)
                      or not -(1 << 63) <= int(extra) < (1 << 63)):
            raise ValueError('Invalid vivo modification time')
        return
    # A MediaStore row ID carries no display name. Only the separately
    # approved single-file offer can name this file.
    if extra or (label != expected_name and not _MEDIA_ROW.fullmatch(label)):
        raise ValueError('Invalid vivo peer label')


async def receive_vivo_union_archive(chunks, archive_path, destination, count, total, progress, saved, *,
                                     expected_name):
    """Explicit experiment for one approved vivo peer file, never a general ZIP fallback.

    archive_path is part of the shared receiver interface. This stream has no
    directory to reread, so only the unpublished destination file is staged.
    """
    if (type(count) is not int or count != 1 or type(total) is not int or not 0 < total < 0xffffffff
            or not isinstance(expected_name, str) or len(expected_name) > 240 or not expected_name.strip()
            or safe_name(expected_name) != expected_name
            or any(unicodedata.category(c) in ('Cc', 'Cf') for c in expected_name)):
        raise ValueError('Invalid vivo peer file metadata')
    destination = Path(destination).resolve(strict=True)
    if not destination.is_dir():
        raise ValueError('Save folder is unavailable')
    header = bytearray()
    header_size = 30
    expected_crc = None
    block = bytearray()
    digest = hashlib.sha256()
    received = crc = 0
    published = []

    async def on_disk(action):
        # A cancelled to_thread call can still be writing or linking. Join it
        # before removing its temporary file or undoing a completed link.
        worker = asyncio.create_task(asyncio.to_thread(action))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            joined = asyncio.gather(worker, return_exceptions=True)
            while not joined.done():
                try:
                    await asyncio.shield(joined)
                except asyncio.CancelledError:
                    continue
            raise

    with tempfile.NamedTemporaryFile(prefix='.anDrop-', dir=destination) as output:
        def write_block():
            nonlocal crc
            output.write(block)
            digest.update(block)
            crc = zlib.crc32(block, crc)
            block.clear()

        def finish():
            if block:
                write_block()
            if crc != expected_crc:
                raise ValueError('Invalid vivo peer file CRC')
            output.flush()
            os.fsync(output.fileno())
            _publish(output.name, expected_name, total, digest.hexdigest(), destination, published)

        async for chunk in chunks:
            view = memoryview(chunk).cast('B')
            while view and len(header) < header_size:
                take = min(len(view), header_size - len(header))
                header.extend(view[:take])
                view = view[take:]
                if len(header) == 30:
                    expected_crc, label_size, extra_size = _vivo_union_header(header, total)
                    header_size += label_size + extra_size
                elif len(header) == header_size:
                    _vivo_union_label(header, label_size, expected_name)
            if len(view) > total - received:
                raise ValueError('Unexpected trailing vivo peer data')
            while view:
                take = min(len(view), COPY_CHUNK - len(block))
                block.extend(view[:take])
                view = view[take:]
                received += take
                if len(block) == COPY_CHUNK:
                    await on_disk(write_block)
                    if received < total:
                        progress(received, total)
            del view, chunk
        if received != total:
            raise ValueError('Truncated vivo peer file')
        try:
            await on_disk(finish)
            progress(total, total)
            saved.extend(published)
        except BaseException:
            # Only roll back the hard link to our own file, never a replacement.
            for record in published:
                path = Path(record['path'])
                try:
                    if os.path.samestat(path.lstat(), os.fstat(output.fileno())):
                        path.unlink()
                except FileNotFoundError:
                    pass
            raise
    return saved
