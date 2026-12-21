# SPDX-License-Identifier: GPL-3.0-only
"""vivo PC receiver and reference sender for a single selected channel.

The caller supplies an encrypted control channel and a download bound to
the same endpoint and certificate. Receipt always needs separate consent.
"""
import asyncio
import contextlib
import errno
import json
import re
import shutil
import tempfile
import unicodedata
import uuid
import zipfile
from pathlib import Path

from aiohttp import WSCloseCode, WSMsgType

from android_files import create_archive, receive_vivo_pc_archive, safe_name
from engine import SEND_IDLE_TIMEOUT, control_message, stream_archive, wire
from photo_preview import jpeg_thumbnail
from vivo_pc_formats import offer_fields, thumbnail_fields

PC_APPROVAL_TIMEOUT = 30
# aiohttp rejects at the byte limit. The shared parser separately caps characters.
_CONTROL_BYTES = 128 * 1024
_CONTROL_CHARS = 131072
# Local bounds for X300's two-list text offer (158,278 bytes in the 500-file fixture).
PC_OFFER_BYTES = 192 * 1024
_MAX_LARGE_OFFER_FILES = 500
_MAX_OFFER_OVERHEAD = 4096  # Characters outside the two compact lists in extended offers.
_CLOSED_AFTER_EOF = object()


class ApprovalTimeout(TimeoutError):
    """The Mac did not receive a decision before the PC offer expired."""


def _pc_closed(ws):
    # aiohttp sets closed before receive() finishes writing its CLOSE reply.
    # Some in-memory channels expose only receive() and send_str().
    return getattr(ws, 'closed', False) is True


def require_pc_open(ws):
    if _pc_closed(ws):
        raise ConnectionResetError('Peer closed the control channel')


def _optional_files(request):
    params = request.get('vivoOptionalParams')
    if params is None:
        return None
    if not isinstance(params, dict):
        raise ValueError('Invalid PC optional parameters')
    if 'fileList' not in params:
        return None  # Older offers can carry only category totals.
    if not isinstance(params['fileList'], list):
        raise ValueError('Invalid PC optional file list')
    return params['fileList']


def _rows_for_sizing(body, offer):
    # For sizing only, mask each escape introducer and its next character.
    # Thus \/ and \uXXXX occupy their original widths in compact JSON.
    # Use member positions because even a key can contain an escape.
    masked = json.loads(re.sub(r'\\.', '~~', body), object_pairs_hook=list)

    def member(obj, pairs, key):
        return pairs[list(obj).index(key)][1]

    files = member(offer, masked, 'file')
    params = member(offer, masked, 'vivoOptionalParams')
    details = member(offer['vivoOptionalParams'], params, 'fileList')
    return [dict(row) for row in files], [dict(row) for row in details]


def _long_pc_offer(raw):
    # X300 i7.h.f repeats each file in TaskInfoV1.VivoFileItem along with
    # its path and timestamps. Even ASCII lists can exceed parse_wire's
    # character cap. Only the already byte-bounded text offer gets here.
    from union_probe import _unique_object
    body = raw.partition('?')[2]
    offer = json.loads(body, object_pairs_hook=_unique_object)
    if not isinstance(offer, dict):
        raise ValueError('Invalid PC offer')
    files, details = offer.get('file'), _optional_files(offer)
    if (not isinstance(files, list) or not details or len(files) != len(details)
            or len(files) > _MAX_LARGE_OFFER_FILES):
        raise ValueError('Invalid large PC offer')
    primary = {'name', 'mimeType', 'size'}
    extended = primary | {'path', 'date_taken', 'last_modified'}
    for item, detail in zip(files, details, strict=True):
        if (not isinstance(item, dict) or not isinstance(detail, dict)
                or item.keys() != primary or detail.keys() != extended
                or not isinstance(item['mimeType'], str) or detail['mimeType'] != item['mimeType']
                or not isinstance(detail['path'], str) or len(detail['path']) > 4096
                or any(type(detail[k]) is not int or not -(2**63) <= detail[k] < 2**63
                       for k in ('date_taken', 'last_modified'))):
            raise ValueError('Invalid extended PC file metadata')
    # Only compact file rows justify the extension, never padding or an
    # oversized envelope. The ordinary manifest checks still precede the ACK.
    lists = _rows_for_sizing(body, offer) if '\\' in body else (files, details)
    row_chars = sum(len(json.dumps(rows, ensure_ascii=False, separators=(',', ':'), allow_nan=False))
                    for rows in lists)
    if len(raw) - row_chars > _MAX_OFFER_OVERHEAD:
        raise ValueError('Oversized PC offer metadata')
    return offer


def pc_control_message(frame, diagnostic, *, expect_offer=False):
    # A single aiohttp reader serves all steps. Restore the original wire
    # limit before parsing anything except the expected X300 text offer.
    size = 0
    if frame.type == WSMsgType.TEXT:
        size = len(frame.data.encode('utf-8'))
    elif frame.type == WSMsgType.BINARY:
        size = len(frame.data)
    large = size >= _CONTROL_BYTES
    if large and (
            not expect_offer or frame.type != WSMsgType.TEXT or size >= PC_OFFER_BYTES
            or not frame.data.startswith('action:1:sendRequest?')):
        raise ValueError('PC control message too large')
    if large and len(frame.data) > _CONTROL_CHARS:
        return 'action', 1, 'sendRequest', _long_pc_offer(frame.data)
    message = control_message(frame, diagnostic, unique=True)
    if large:
        details = _optional_files(message[3])
        if details is None or not 1 <= len(details) <= _MAX_LARGE_OFFER_FILES:
            raise ValueError('Invalid large PC offer')
    return message


def _payload(frame, kind, index, action):
    expected = (kind, index, action)
    message = pc_control_message(frame, lambda *a, **kw: None,
                                 expect_offer=expected == ('action', 1, 'sendRequest'))
    if message[:3] != expected:
        raise ValueError('Unexpected PC negotiation step')
    return message[3]


async def _message(ws, kind, index, action):
    return _payload(await ws.receive(), kind, index, action)


@contextlib.asynccontextmanager
async def _watch_status(ws, task, operation, *, downloaded=None):
    """Keep listening for cancellation while the user or the data channel is busy."""
    async def status():
        frame = await ws.receive()
        # X300 FileController can finish and disconnect the PC while the Mac
        # is still validating the ZIP. A normal close is never itself success.
        if (downloaded is not None and downloaded.is_set()
                and frame.type == WSMsgType.CLOSE and frame.data == WSCloseCode.OK):
            return _CLOSED_AFTER_EOF
        result = _payload(frame, 'action', 2, 'status')
        if result.get('taskId') != task:
            raise ValueError('Unexpected PC status task')
        return result.get('type')

    control = asyncio.create_task(status())
    data = asyncio.create_task(operation(control))
    try:
        await asyncio.wait((control, data), return_when=asyncio.FIRST_COMPLETED)
        if data.done():
            data.result()  # Surface HTTP and local failures even if no status arrives.
        yield control, data
    finally:
        for job in (control, data):
            job.cancel()
        await asyncio.gather(control, data, return_exceptions=True)


def manifest(request):
    task = request.get('id')
    count, total = request.get('fileCount'), request.get('totalSize')
    entries = request.get('file')
    if (not isinstance(task, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,256}', task)
            or type(count) is not int or not 1 <= count <= 10000
            or type(total) is not int or not 0 <= total < 2**63
            or not isinstance(entries, list) or len(entries) != count):
        raise ValueError('Invalid PC offer')
    files = []
    def check_mime(entry):
        mime = entry.get('mimeType')
        # Android may omit the declaration. Keep unknown printable types as
        # hints only. They cannot select the destination or archive format.
        if mime is not None and (not isinstance(mime, str) or len(mime) > 256 or not mime.isprintable()):
            raise ValueError('Invalid PC MIME declaration')
    check_mime(request)
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get('name'), str):
            raise ValueError('Invalid PC file')
        check_mime(entry)
        name = safe_name(entry['name'])
        size = entry.get('size', total if count == 1 else None)
        if (type(size) is not int or not 0 <= size <= total or name != entry['name']
                or any(unicodedata.category(c) in ('Cc', 'Cf') for c in name)):
            raise ValueError('Invalid PC file metadata')
        files.append((name, size))
    if sum(size for _, size in files) != total:
        raise ValueError('Inconsistent PC file sizes')
    # X300 i7.h.f builds both lists from the same files, in queue order.
    # Only the validated primary names and sizes can reach approval or ZIP checks.
    details = _optional_files(request)
    if details is not None:
        if len(details) != count:
            raise ValueError('Inconsistent PC file count')
        for detail, (name, size) in zip(details, files, strict=True):
            if (not isinstance(detail, dict) or detail.get('name') != name
                    or type(detail.get('size')) is not int or detail['size'] != size):
                raise ValueError('Inconsistent PC file metadata')
    return task, tuple(files), total


async def receive_pc_offer(ws, download, destination, approve, progress, saved, *, trace=None,
                           on_withdraw=None, on_local_stop=None, check_route=None):
    """Notify after clearing a pending decision, before replying.

    on_withdraw(error) reports a failure or None for a phone cancellation.
    on_local_stop(error) gets ApprovalTimeout on expiry, None on local decline
    or cancellation. Neither callback runs after approval.
    """
    async with asyncio.timeout(20):
        if trace:
            trace('version', 'start')
        versions = (await _message(ws, 'action', 0, 'versionNegotiation')).get('versions')
        if not isinstance(versions, list) or not any(type(v) is int and v == 1 for v in versions):
            raise ValueError('Unsupported PC version')
        await ws.send_str(wire('ack', 0, 'versionNegotiation', {'version': 1, 'threadLimit': 5}))
        if trace:
            trace('version', 'ok')
            trace('file_offer', 'start')
        offer = await _message(ws, 'action', 1, 'sendRequest')
        task, files, total = manifest(offer)
        if trace:
            trace.declaration('offer', offer.get('mimeType'))
            trace('file_offer', 'ok')
        await ws.send_str(wire('ack', 1, 'sendRequest', {'versions': [1]}))

    peer_closed = False

    async def status(result, reason=None):
        if peer_closed:
            return
        payload = {'taskId': task, 'type': result}
        if reason:
            payload['reason'] = reason
        async with asyncio.timeout(10):
            await ws.send_str(wire('action', 2, 'status', payload))

    downloaded = asyncio.Event()

    async def chunks(response, timer):
        async for chunk in response.content.iter_chunked(1024 * 1024):
            require_pc_open(ws)
            yield chunk
        # Only a clean end to the pinned GET permits local validation to
        # continue without the control channel. Never infer EOF from byte counts.
        require_pc_open(ws)
        downloaded.set()
        # The idle deadline protects the network transfer, not the local ZIP
        # verification and publication that follow a clean HTTP EOF.
        timer.reschedule(None)

    pending = False

    async def receive(control):
        nonlocal pending
        # A queued status or disconnect may already have finished the read.
        # Let the watcher classify it before opening a prompt or starting a GET.
        if control.done():
            return
        require_pc_open(ws)
        pending = True
        deadline = asyncio.timeout(PC_APPROVAL_TIMEOUT)
        try:
            async with deadline:
                accepted = await approve(files)
        except TimeoutError:
            if deadline.expired():
                return 'timeout'
            raise
        if control.done():
            return
        require_pc_open(ws)
        if accepted is not True:
            return 'user refuse'
        pending = False
        if shutil.disk_usage(destination).free < 2 * total + max(16 << 20, len(files) * 65536):
            raise OSError(errno.ENOSPC, 'Insufficient space')
        params = {'taskId': task, 'name': 'pcsuit', 'vtime': 'true'}
        async with asyncio.timeout(SEND_IDLE_TIMEOUT) as timer:
            def advanced(done, size):
                # The archive reader calls us for every nonempty network chunk.
                if not downloaded.is_set():
                    timer.reschedule(asyncio.get_running_loop().time() + SEND_IDLE_TIMEOUT)
                progress(done, size)

            with tempfile.TemporaryDirectory(prefix='.anDrop-PC-', dir=destination) as workspace:
                if check_route is not None:
                    await check_route()
                    # A status read can finish during the route lookup, before
                    # the watcher gets a turn to stop us. Do not start the GET.
                    if control.done():
                        return
                async with download(params) as response:
                    # A terminal status can arrive while the GET is pending.
                    # Let the watcher handle it before starting the ZIP reader.
                    if control.done():
                        return
                    require_pc_open(ws)
                    if response.status != 200 or response.history:
                        raise ValueError('Invalid PC response')
                    await receive_vivo_pc_archive(
                        chunks(response, timer), Path(workspace) / 'archive.zip',
                        destination, len(files), total, advanced, saved, expected_files=files)
        return None

    interrupted = False
    try:
        async with _watch_status(ws, task, receive, downloaded=downloaded) as (control, data):
            if downloaded.is_set() and not control.done() and _pc_closed(ws):
                # Local publication finished during the CLOSE reply. Only the
                # actual CLOSE frame distinguishes normal closure from bare EOF.
                await asyncio.wait_for(control, 2)
            if control.done():
                # The phone uses a numeric status. PC Suite replies with a string.
                code = control.result()
                if code is _CLOSED_AFTER_EOF:
                    peer_closed = True
                    await data  # Still require the entire archive and verified publication.
                elif type(code) is int and code == 3:
                    interrupted = True
                else:
                    raise ValueError('Unexpected sender status')
            if not interrupted:
                refusal = data.result()
    except asyncio.CancelledError:
        if pending and on_local_stop is not None:
            on_local_stop(None)
        with contextlib.suppress(Exception):
            await status('3', 'user interrupt')
        raise
    except Exception as error:
        if pending and on_withdraw is not None:
            on_withdraw(error)
        with contextlib.suppress(Exception):
            if isinstance(error, OSError) and error.errno == errno.ENOSPC:
                await status('3', 'no enough space')
            else:
                await status('2')
        raise
    if interrupted:
        if pending and on_withdraw is not None:
            on_withdraw(None)
        # VivoShareServicePool waits for this ACK before ending the PC session.
        # Cancel the pending approval/download before acknowledging the phone.
        with contextlib.suppress(ConnectionError, TimeoutError):
            async with asyncio.timeout(2):
                await ws.send_str(wire('ack', 2, 'status'))
        return False
    if refusal is not None:
        timeout_error = ApprovalTimeout() if refusal == 'timeout' else None
        if on_local_stop is not None:
            on_local_stop(timeout_error)
        if timeout_error is not None:
            # The phone may close at its own deadline. Preserve the local
            # decision timeout even when the final status cannot be delivered.
            with contextlib.suppress(ConnectionError, TimeoutError):
                await status('3', refusal)
            raise timeout_error
        await status('3', refusal)
        return False
    if trace:
        trace('archive', 'ok')
        trace('receipt', 'start')
    await status('1')
    return True


def _offer(archive, *, thumbnail=False):
    # Derive metadata from the immutable snapshot, never from a second stat
    # of source files that may have changed while the ZIP was being built.
    with zipfile.ZipFile(archive) as snapshot:
        items = snapshot.infolist()
        metadata = offer_fields((item.filename, item.file_size) for item in items)
        entries = metadata['file']
        preview = None
        if (thumbnail and entries[0]['mimeType'].startswith('image/')
                and 0 < items[0].file_size <= 32 << 20):
            preview = jpeg_thumbnail(snapshot.read(items[0]), max_side=200)
    request = {
        'id': str(uuid.uuid4()), 'senderId': uuid.uuid4().hex[:12], 'senderName': 'anDrop Lab',
        'fileName': entries[0]['name'], 'fileCount': len(entries), **metadata,
        'totalSize': sum(entry['size'] for entry in entries),
    }
    task, _, _ = manifest(request)
    request.update(thumbnail_fields(task, preview))
    message = wire('action', 1, 'sendRequest', request)
    if len(message.encode()) > 131072:
        raise ValueError('PC file list too large')
    return task, message, preview if 'thumbnail' in request else None


async def send_pc_offer(ws, files, accept_download, progress, *, publish_thumbnail=None):
    """Exercise the phone's source role, not a PC-to-phone discovery protocol.

    The caller owns a pre-authorized channel pair. accept_download() must be an
    async context manager delivering one GET /download from that same peer as
    (query, response). It must preserve duplicate query keys and revoke the
    route on exit. Neither task IDs nor network addresses authenticate a peer.
    Only an explicit publish_thumbnail(task_id, jpeg) async context manager
    enables a before-approval preview. Its GET route must require this same
    authenticated peer and exact task and be revoked on context exit.
    """
    files = tuple(Path(path) for path in files)
    if not 1 <= len(files) <= 10000 or len({p.name for p in files}) != len(files):
        raise ValueError('Invalid PC file list')
    async with contextlib.AsyncExitStack() as scope:
        workspace = scope.enter_context(tempfile.TemporaryDirectory(prefix='.anDrop-PC-send-'))
        archive = Path(workspace) / 'archive.zip'
        await create_archive(files, archive)
        task, message, preview = await asyncio.to_thread(_offer, archive, thumbnail=publish_thumbnail is not None)
        async with asyncio.timeout(20):
            await ws.send_str(wire('action', 0, 'versionNegotiation', {'versions': [1]}))
            version = (await _message(ws, 'ack', 0, 'versionNegotiation')).get('version')
            if type(version) is not int or version != 1:
                raise ValueError('Unsupported PC version')
            if preview is not None:
                await scope.enter_async_context(publish_thumbnail(task, preview))
            await ws.send_str(message)
            versions = (await _message(ws, 'ack', 1, 'sendRequest')).get('versions')
            if not isinstance(versions, list) or not any(type(v) is int and v == 1 for v in versions):
                raise ValueError('Invalid PC offer acknowledgement')

        started = False
        sent_all = False

        def require_completion(result):
            if result in ('2', '3'):
                raise ConnectionAbortedError('PC transfer aborted')
            if result != '1' or not sent_all:
                raise ValueError('Invalid PC completion')

        async def serve(control):
            nonlocal started

            def advanced(done, size):
                nonlocal sent_all
                if done:
                    # A status read during write() predates this progress.
                    # Stop before the next write or EOF, even for buffered I/O.
                    if control.done():
                        require_completion(control.result())
                    require_pc_open(ws)
                    timer.reschedule(asyncio.get_running_loop().time() + SEND_IDLE_TIMEOUT)
                    sent_all = done == size
                progress(done, size)

            if control.done():
                return
            require_pc_open(ws)
            async with accept_download() as (query, response):
                # A GET and a pending control read can become runnable together.
                # Yield once before the first byte, never once per chunk.
                await asyncio.sleep(0)
                if control.done():
                    return
                require_pc_open(ws)
                if len(query) != 3 or dict(query) != {'taskId': task, 'name': 'pcsuit', 'vtime': 'true'}:
                    raise ValueError('Invalid PC download request')
                started = True
                await stream_archive(response, archive, advanced)

        try:
            async with asyncio.timeout(SEND_IDLE_TIMEOUT) as timer:
                async with _watch_status(ws, task, serve) as (control, data):
                    result = await control
                    if result == '3' and not started:
                        return False
                    require_completion(result)
                    await data  # A matching status cannot override a failed write_eof.
                    return True
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(10):
                    await ws.send_str(wire('action', 2, 'status', {
                        'taskId': task, 'type': 3, 'reason': 'user interrupt'}))
            raise
