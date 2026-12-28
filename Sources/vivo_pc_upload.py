# SPDX-License-Identifier: GPL-3.0-only
"""PC Suite file manager upload on an already paired HTTPS channel.

The caller binds post() to the authorized phone's HTTPS origin, with no
environment proxies. No origin, fingerprint or token comes from SSDP.
"""
import asyncio
import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import tarfile
import tempfile
import threading
import unicodedata
import uuid

from aiohttp import ClientTimeout, Fingerprint
from cryptography import x509
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from android_files import safe_name
from engine import SEND_CHUNK_SIZE, SEND_IDLE_TIMEOUT
from file_types import file_mime_type

_INFO = '/pc_file_manager/drop_files_info'
_UPLOAD = '/upload/drop_file_to_phone'
_JSON_LIMIT = 1 << 20


@dataclass(frozen=True)
class UploadHandoff:
    certificate_sha256: bytes = field(repr=False)
    session_token: str = field(repr=False)


def open_upload_handoff(reply, *, expected_server_proof, session_key):
    """Finish verification using outputs of the caller's fresh SRP exchange.

    Neither the shared key nor the expected proof may come from the reply.
    This helper does not implement enrollment, SRP or credential storage.
    """
    if (not isinstance(session_key, bytes) or len(session_key) != 32
            or not isinstance(expected_server_proof, bytes) or len(expected_server_proof) != 32
            or not isinstance(reply, bytes) or len(reply) > 65536):
        raise ValueError('Invalid PC Suite proof or envelope')
    proof, _, sealed = reply.partition(b':')
    if (not hmac.compare_digest(proof, expected_server_proof.hex().encode())
            or not re.fullmatch(rb'[0-9a-f]{56,}', sealed) or len(sealed) % 2):
        raise ValueError('Invalid PC Suite proof or envelope')
    raw = bytes.fromhex(sealed.decode('ascii'))
    try:
        payload = AESGCM(session_key).decrypt(raw[:12], raw[12:], None)
        digest, token, certificate = payload.split(b':')
        der = base64.b64decode(certificate, validate=True)
        actual = hashlib.sha256(der).digest()
        if (not hmac.compare_digest(digest, actual.hex().encode())
                or not re.fullmatch(rb'[0-9a-f]{64}', token)):
            raise ValueError
        x509.load_der_x509_certificate(der)
    except (InvalidTag, ValueError):
        raise ValueError('Invalid PC Suite certificate handoff') from None
    return UploadHandoff(actual, token.decode('ascii'))


def _identity(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _snapshot(files, archive, stopped):
    """Snapshot regular files only. No source paths, usernames or extended attributes."""
    entries = []
    names = set()
    with archive.open('xb') as out:
        for path in files:
            original = safe_name(path.name)
            canonical = unicodedata.normalize('NFC', original)
            key = canonical.casefold()
            # A decomposed Mac basename may fit USTAR only in NFC. Keep the
            # original spelling whenever it fits, and use one name for JSON and TAR.
            name = original if len(original.encode()) <= tarfile.LENGTH_NAME else canonical
            if (original != path.name or key in names or len(name.encode()) > tarfile.LENGTH_NAME
                    or any(unicodedata.category(c) in ('Cc', 'Cf') for c in name)):
                raise ValueError('Unsupported PC Suite file name')
            names.add(key)
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or not 0 <= info.st_size < 2**33:
                raise ValueError('Unsupported PC Suite file')
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
                if _identity(os.fstat(source.fileno())) != _identity(info):
                    raise ValueError('PC Suite source changed')
                item = tarfile.TarInfo(name)
                item.size = info.st_size
                item.mode = 0o600
                item.mtime = max(0, int(info.st_mtime))
                out.write(item.tobuf(tarfile.USTAR_FORMAT, encoding='utf-8', errors='strict'))
                remaining = item.size
                while remaining:
                    if stopped.is_set():
                        return
                    block = source.read(min(remaining, 1 << 20))
                    if not block:
                        raise ValueError('PC Suite source truncated')
                    out.write(block)
                    remaining -= len(block)
                if _identity(os.fstat(source.fileno())) != _identity(info):
                    raise ValueError('PC Suite source changed')
                out.write(bytes(-item.size % tarfile.BLOCKSIZE))
            entries.append({
                'index': -1, 'isDirectory': False, 'fileName': name, 'fileSize': item.size,
                # Mac PC Suite 7.2.1 getDirectoryUploadInfo always sends UNKNOWN,
                # even for photos. The per-file MIME travels separately.
                'savePath': '', 'date': max(0, info.st_mtime_ns // 1_000_000), 'fileType': 'UNKNOWN',
                'mimeType': file_mime_type(name, fallback='application/octet-stream'),
                'ifDuplicated': 'rename', 'fileReturn': False,
            })
        out.write(bytes(2 * tarfile.BLOCKSIZE))
    return {
        'id': str(uuid.uuid4()), 'type': 'TO_PC_FILE_MANAGER', 'savePath': '',
        'dropFileItems': entries, 'totalCount': len(entries),
        'totalSize': sum(entry['fileSize'] for entry in entries),
        'screen_w': 0, 'screen_h': 0, 'x': 0, 'y': 0,
    }


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError('Duplicate PC Suite response field')
    return values


async def _reply(response):
    if response.status != 200 or response.history:
        raise ValueError('PC Suite rejected upload')
    body = bytearray()
    async for chunk in response.content.iter_chunked(SEND_CHUNK_SIZE):
        if len(body) + len(chunk) > _JSON_LIMIT:
            raise ValueError('PC Suite reply too large')
        body.extend(chunk)
    return json.loads(body.decode('utf-8'), object_pairs_hook=_unique)


def _check_receipt(reply, offer):
    if (not isinstance(reply, dict) or type(reply.get('status')) is not int
            or reply['status'] != 0 or not isinstance(reply.get('data'), dict)):
        raise ValueError('PC Suite upload failed')
    data = reply['data']
    items = data.get('dropFileItems')
    if (data.get('id') != offer['id'] or not isinstance(items, list)
            or len(items) != offer['totalCount']
            or any(type(data.get(k)) is not int or data[k] != offer[k]
                   for k in ('totalCount', 'totalSize'))):
        raise ValueError('Wrong PC Suite receipt')
    expected = {item['fileName']: item['fileSize'] for item in offer['dropFileItems']}
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get('fileName'), str)
                or type(item.get('fileSize')) is not int or item.get('isDirectory') is not False
                or expected.pop(item['fileName'], None) != item['fileSize']):
            raise ValueError('Wrong PC Suite file receipt')


async def send_pc_upload(files, post, progress, *, certificate_sha256, session_token, on_stage=None):
    """POST metadata then TAR. Success denotes a matching PC Suite receipt only."""
    if (not isinstance(certificate_sha256, bytes) or len(certificate_sha256) != 32
            or not isinstance(session_token, str) or not 1 <= len(session_token) <= 1024
            or any(not 33 <= ord(c) <= 126 for c in session_token)):
        raise ValueError('Missing PC Suite handoff')
    paths = tuple(Path(p) for p in files)
    if not 1 <= len(paths) <= 1000:
        raise ValueError('Invalid PC Suite upload count')
    options = dict(ssl=Fingerprint(certificate_sha256), allow_redirects=False,
                   headers={'newToken': session_token, 'X-ES-HTTP-VERSION': '1'},
                   timeout=ClientTimeout(total=None, connect=20, sock_read=SEND_IDLE_TIMEOUT))
    with tempfile.TemporaryDirectory(prefix='.anDrop-PC-upload-') as directory:
        archive = Path(directory) / 'files.tar'
        stopped = threading.Event()
        worker = asyncio.create_task(asyncio.to_thread(_snapshot, paths, archive, stopped))
        try:
            offer = await asyncio.shield(worker)
        except BaseException:
            stopped.set()
            await asyncio.gather(worker, return_exceptions=True)
            raise
        if on_stage:
            on_stage('file_offer')
        async with asyncio.timeout(SEND_IDLE_TIMEOUT):
            async with post(_INFO, params={'id': offer['id']}, json=offer, **options) as response:
                if await _reply(response) != '':
                    raise ValueError('Invalid PC Suite preflight')

        if on_stage:
            on_stage('vivo_upload')
        size = archive.stat().st_size
        sent = 0
        async with asyncio.timeout(SEND_IDLE_TIMEOUT) as deadline:
            async def body():
                nonlocal sent
                progress(0, size)
                with archive.open('rb') as source:
                    while chunk := source.read(SEND_CHUNK_SIZE):
                        yield chunk
                        sent += len(chunk)
                        deadline.reschedule(asyncio.get_running_loop().time() + SEND_IDLE_TIMEOUT)
                        progress(sent, size)

            params = {'id': offer['id'], 'type': 'tar'}
            async with post(_UPLOAD, params=params, data=body(), **options) as response:
                if sent == size and on_stage:
                    on_stage('receipt')
                receipt = await _reply(response)
            if sent != size:
                raise ValueError('Incomplete PC Suite upload')
            _check_receipt(receipt, offer)
            return True
