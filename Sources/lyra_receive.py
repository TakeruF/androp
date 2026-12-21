# SPDX-License-Identifier: GPL-3.0-only
"""One-shot Lyra WLAN receiver for the beta's ordinary Everyone mode."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import tempfile
import unicodedata
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from engine import TransferError, t, transfer_error_detail, transfer_failure_fields
from lyra_advertise import advertise, guest_label
from lyra_guest_receive import GuestLane, GuestReceiver as LyraChannel, offer_fields
from lyra_kcp import LyraListener
from lyra_transfer import (ACCOUNT_APP, MAX_BYTES, MAX_FILES, AccountRegistration, Declined, Stages,
                           Withdrawn, business, check, control, frame, incoming_frame, integer,
                           node, number, read_chunk, sharing_name, valid_name, value)
from motion_photos import materialize_received
from network_routes import (bind_interface, interfaces, single_private_link as _link,
                            unique_link_source as _source)
from received_files import mark_download


@dataclass(frozen=True, repr=False)
class File:
    name: str
    size: int
    digest: str | None
    mime: str
    has_preview: bool = False


def _file_info(raw, single):
    # T1.l.q writes multiple ThumbInfo records only for a single file.
    # Validate the metadata in-place. Never decode or publish a preview.
    info = offer_fields(raw, repeated=(10,))
    previews = info.get(10, ())
    check(len(previews) <= (3 if single else 1))
    for index, preview in enumerate(previews):
        thumb = offer_fields(preview)
        check(thumb.keys() <= {1, 2} and isinstance(thumb.get(1), bytes)
              and thumb[1] and thumb.get(2, 0) in (0, 1))
        if index == 0 and (8 in info or 9 in info):
            check(info.get(8) == thumb[1] and info.get(9, 0) == thumb.get(2, 0))
    return info


def manifest(body):
    request = body.get(1)
    job = body.get(3)
    files = body.get(5)
    check(type(request) is int and 0 < request < 1 << 31 and
          isinstance(job, bytes) and 0 < len(job) <= 128 and
          isinstance(files, list) and 0 < len(files) <= MAX_FILES)
    batch, names = {}, set()
    for raw in files:
        info = _file_info(raw, len(files) == 1)
        tag, size = info.get(3), info.get(2, 0)
        check(isinstance(tag, bytes) and 0 < len(tag) <= 128 and tag not in batch
              and type(size) is int and 0 <= size <= MAX_BYTES and isinstance(info.get(1), bytes))
        name = info[1].decode()
        key = valid_name(name)
        check(key not in names)
        names.add(key)
        digest = info.get(4)
        if digest:
            check(isinstance(digest, bytes) and re.fullmatch(b'[0-9a-fA-F]{64}', digest))
        mime = info.get(5, b'')
        check(isinstance(mime, bytes))
        batch[tag] = File(name, size, digest.decode().lower() if digest else None,
                          mime.decode('ascii', 'replace'), bool(info.keys() & {8, 9, 10}))
    total = sum(f.size for f in batch.values())
    check(total <= MAX_BYTES)
    return request, job, batch, total


_DOCUMENT_TYPES = {
    'application/pdf', 'application/rtf', 'application/msword',
    'application/vnd.ms-excel', 'application/vnd.ms-powerpoint',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
}


def _check_document_repeat(channel, offer, files, data, *, before_reply=False):
    # K90 T1.G.d -> T1.l.U -> T1.H.a(false) targets Apple and strips
    # previews. Only an unchanged declaration can repeat.
    check(getattr(channel, '_destination', None) == b'com.xiaomi.hyperConnect:miLyraShareTransfer')
    original = offer.offer_frame
    check(original is not None and tuple(data) == tuple(original) == (0, 1, 2) and
          number(data, 0) == number(original, 0) + 1 and value(data, 1) == value(original, 1))
    check(offer.keys() <= {1, 2, 3, 5, 7, 10} and
          offer.get(7, b'') in (b'', b'android.intent.action.SEND', b'android.intent.action.SEND_MULTIPLE'))
    for item in files:
        mime = item.mime.lower()
        # MiShare 5.5.2 excludes audio from the image/video preview path.
        # Keep the single M4A case out of pre-decision handling.
        m4a = (not before_reply and len(files) == 1 and
               item.mime == 'audio/mp4' and item.name.endswith('.m4a'))
        check(not item.has_preview and
              (m4a or mime in _DOCUMENT_TYPES or re.fullmatch(r'text/[a-z0-9][a-z0-9.+_-]*', mime)))


@asynccontextmanager
async def tcp_lane(link, host, exchange):
    """Listen on the UDP session's interface and defer TCP accept for guests."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    writer = None
    try:
        bind_interface(sock, link.interface)
        sock.setblocking(False)
        sock.bind((link.address, 0))
        sock.listen(2)
        key = os.urandom(16)
        await exchange.send(frame(1, integer(0, 0), integer(1, 1), integer(2, 0),
                                  integer(3, sock.getsockname()[1]), node(5, 4, key),
                                  node(1, 5, b'\1'), node(1, 6, b'\0')))

        async def accept():
            nonlocal writer
            async with asyncio.timeout(15):
                for _ in range(8):
                    conn, addr = await asyncio.get_running_loop().sock_accept(sock)
                    try:
                        if addr[0] != host or conn.getsockname()[0] != link.address:
                            conn.close()
                            continue
                        reader, writer = await asyncio.open_connection(sock=conn)
                    except BaseException:
                        conn.close()
                        raise
                    sock.close()
                    return reader
                raise ConnectionError('Unexpected file endpoint')

        # PR #4 f964409 Inbox.transfer listens before the invitation and
        # accepts after the approval reply. The backlog holds early connections.
        yield (accept if exchange.guard is None else await accept()), AESGCM(key)
    finally:
        sock.close()
        if writer:
            writer.close()


async def _save(reader, cipher, stream_id, item, path, progress, *, guard=None):
    offset, digest = 0, hashlib.sha256()
    if guard is not None:
        guard()
    with path.open('xb') as output:
        while True:
            chunk = await read_chunk(reader, cipher, stream_id, offset)
            if guard is not None:
                guard()
            if not chunk:
                break
            offset += len(chunk)
            check(offset <= item.size)
            digest.update(chunk)
            check(output.write(chunk) == len(chunk))
            progress(offset)
            await asyncio.sleep(0)
        check(offset == item.size)
        output.flush()
        os.fsync(output.fileno())
    checksum = digest.hexdigest()
    check(not item.digest or item.digest == checksum)
    verify = hashlib.sha256()
    with path.open('rb') as source:
        while block := source.read(1024 * 1024):
            verify.update(block)
            await asyncio.sleep(0)
    check(verify.hexdigest() == checksum)
    if guard is not None:
        guard()
    mark_download(path)
    return checksum


def publish(folder, destination, items):
    # Publish the complete batch without overwriting any existing file.
    saved = []
    try:
        for item, digest in items:
            for i in range(10000):
                path = Path(item.name)
                final = destination / (item.name if not i else f'{path.stem} ({i}){path.suffix}')
                try:
                    os.link(folder / item.name, final)
                    break
                except FileExistsError:
                    continue
            else:
                raise FileExistsError('No free filename')
            saved.append(dict(path=str(final), bytes=item.size, sha256=digest))
    except BaseException:
        for record, (item, _) in zip(saved, items):
            target = Path(record['path'])
            if target.exists() and target.samefile(folder / item.name):
                target.unlink()
        raise
    return saved


def _completion_id(offer, message):
    """Return the ID to echo, or None for another request on the channel."""
    request, job = offer[1], offer[3]
    # HyperClix and NekoDrop use a version-one offer, then just 08 07.
    # A stock OneHop request with a nonzero ID cannot match the default ID 0.
    if not message:
        check(offer.version == 1 and message.version == 0)
        return request
    finish = message.get(1)
    check(type(finish) is int and 0 < finish < 1 << 31 and message.get(2, job) == job)
    if finish == request:
        return finish
    # Direct 4.0.3/4.0.7/4.1.1 senders count 1 -> 2 and put the job in
    # taskId (field 2). The version-one interop peer also increments.
    # OneHop and 4.13.7/5.x reuse the offer ID. A job alone is insufficient.
    if (finish == request + 1 and message.get(2) == job and
            (offer.version == message.version == 1 or
             (offer.version == message.version == 0 and request == 1))):
        return finish
    return None


async def receive_files(engine, session, exchange, reader, cipher, stage, saved, verify):
    stage('file_offer')
    guest_lane = isinstance(exchange.channel, GuestLane)
    offer = await exchange.channel.invitation() if guest_lane else await exchange.message(1, 30)
    if exchange.guard is not None:
        # pkgName must repeat the sender from the authenticated session.
        check(offer[10] == exchange.account_sender)
    request, _, remaining, total = manifest(offer)
    single_guest = exchange.guard is None and len(remaining) == 1
    first = next(iter(remaining.values()))
    session.update(count=len(remaining), total=total)
    stage.trace.declaration('offer', first.mime if len(remaining) == 1 else '*/*')
    stage.ok()
    stage('approval')
    destination = Path(engine.destination).resolve(strict=True)
    if shutil.disk_usage(destination).free < total + 16 * 1024**2:
        raise TransferError(t('Not enough free disk space.', '磁盘空间不足。'), failure_kind='no_space')
    early_repeat = False

    def before_reply(raw):
        nonlocal early_repeat
        branch, data, envelope = incoming_frame(raw, request)
        # Preserve the local decision on one identical premature offer,
        # but never replay it as a post-approval offer or let it hide a stop.
        check(not early_repeat and branch == 2 and envelope.get(1) == 1)
        _check_document_repeat(exchange.channel, offer, remaining.values(), data, before_reply=True)
        early_repeat = True

    async def decide():
        if exchange.guard is not None or guest_lane:
            await verify()
            exchange.check_active()
        accepted = await engine.approve_receive(
            session, dict(fileName=first.name, totalSize=total),
            validated_files=tuple((item.name, item.size) for item in remaining.values()))
        if accepted:
            await verify()
        return accepted

    await exchange.check_decision(before_reply)
    accepted = await exchange.watch_decision(decide(), before_reply)
    exchange.check_active()
    if not accepted:
        await exchange.send_decision(business(1, 2, (1, request), (3, 1)), before_reply)
        raise Declined
    finish = None

    def completion(message):
        nonlocal finish
        if exchange.guard is not None:
            check(message.get(1) == request and message.get(2) == offer[3])
        check(message or not remaining)
        ack = _completion_id(offer, message)
        if finish is None:
            finish = ack

    repeated = False

    async def repeat(data):
        nonlocal repeated
        # A re-offer must first reach this endpoint after the approval was
        # dispatched, even if a gap delayed its assembly or authentication.
        check(exchange.channel.received_at > approval)
        _check_document_repeat(exchange.channel, offer, remaining.values(), data)
        await verify()
        repeated = True

    with tempfile.TemporaryDirectory(prefix='.anDrop-Lyra-', dir=destination) as directory:
        folder = Path(directory)
        approval = await exchange.send_decision(business(1, 2, (1, request), (3, 0)), before_reply)
        stage.ok()
        stage('lyra_stream')
        check(not early_repeat)
        exchange.check_stop(request)
        # Guest TCP accept shares the control reader that watches for withdrawal.
        if callable(reader):
            connecting = asyncio.create_task(reader())
            try:
                await asyncio.wait((connecting, exchange.pending), return_when=asyncio.FIRST_COMPLETED)
                exchange.check_stop(request)
                reader = await connecting
            finally:
                connecting.cancel()
                await asyncio.gather(connecting, return_exceptions=True)
            await verify()
        engine.update(session, 'transferring', total=total, completed=0)
        done, serial, streams, items = 0, 2, set(), []
        while remaining:
            # Like MiShare's S1.j.E/x, remember a completion after the first
            # file starts, but wait for every declared file to be verified.
            data = await exchange.receive(3, request=request, on_complete=completion if items else None,
                                          on_repeat=repeat if not items else None)
            stream_id, size, tag = number(data, 1), number(data, 2, 4), value(data, 5)
            check(stream_id not in streams and tag in remaining)
            streams.add(stream_id)
            item = remaining.pop(tag)
            check(size in (item.size, 2**64 - 1))
            # The manifest supplies the only filename ever used on disk.
            if 4 in data:
                stream_name = value(data, 4)
                if stream_name not in (b'', item.name.encode()):
                    check(single_guest)
                    name = stream_name.decode()
                    valid_name(name)
                    check(unicodedata.normalize('NFC', name) == unicodedata.normalize('NFC', item.name))
            if repeated and not items:
                # Consent can be withdrawn while we wait for this header.
                await verify()
            async with asyncio.timeout(15):
                # A stop can follow the first header or arrive during its ACK.
                if not items:
                    await exchange.ready(allow_gap=True)
                    exchange.check_stop(request)
                await exchange.send(frame(4, integer(0, serial), integer(1, stream_id),
                                          integer(2, 1 if guest_lane else 2)))
                if not items:
                    await exchange.ready(allow_gap=True)
                    exchange.check_stop(request)
            exchange.listen()
            active = exchange.channel.check_active if guest_lane else exchange.check_active
            digest = await _save(reader, cipher, stream_id, item, folder / item.name,
                                 lambda n: engine.progress(session, done + n, total),
                                 guard=active if guest_lane or exchange.guard is not None else None)
            items.append((item, digest))
            done += item.size
            await exchange.send(frame(5, integer(0, serial + 1), integer(1, stream_id), integer(2, 1)))
            serial += 2
        stage.ok()
        stage('receipt')
        check(done == total and len(items) == session['count'])
        # Ignore stale IDs without extending the deadline. A completion
        # received during storage must not hide a cancellation or disconnect.
        async with asyncio.timeout(60):
            while True:
                if finish is None:
                    # Check the same authenticated frame for withdrawal before
                    # message() consumes it as a generic stop.
                    exchange.listen()
                    await exchange.pending
                    exchange.check_stop(request)
                if finish is None or await exchange.ready():
                    completion(await exchange.message(7))
                    continue
                await verify()
                if guest_lane and exchange.channel.assembling:
                    await exchange.pending
                    continue
                if exchange.blocked():
                    break
        stage('lyra_save')
        exchange.check_active()
        if guest_lane:
            exchange.channel.check_active()
        saved.extend(publish(folder, destination, items))
        stage.ok()
    stage('receipt')
    await exchange.send(business(serial, 8, (1, finish), (3, 0)) if guest_lane
                        else business(serial, 8, (1, finish)))


async def receive(engine, emit, link, host, device_id, kcp, session, *, account=None, name=None):
    stage = Stages(session)
    destination = engine.destination
    saved = []
    if account is None:
        account = AccountRegistration.capture(engine)
    channel = None

    def guard():
        if account is not None:
            account.check()
        if (engine.session is not session or not engine.scan_enabled or engine._observer_sleep
                or engine.trusted_only or session.get('cancel_requested') or engine.destination != destination):
            raise asyncio.CancelledError

    async def verify():
        links = await asyncio.to_thread(interfaces)
        guard()
        if _link(links) != link or not _source(host, link, links):
            raise ConnectionError('LAN route changed')

    def diagnostic(code, **kwargs):
        emit('diagnostic', detail=code, transfer_id=session['id'], phase=session.get('state'), **kwargs)

    try:
        if account is not None:
            guard()
        engine.update(session, 'verifying')
        stage('lyra_kcp')
        await verify()
        if account is None:
            label = guest_label(sharing_name(engine.name) if name is None else name)
            channel = await LyraChannel.accept(kcp, name=label, device_id=device_id, on_stage=stage,
                                               on_diagnostic=diagnostic)
            channel = await channel.associate(link, host, verify)
        else:
            check(account.short_id() == device_id)
            channel = await account.channel(kcp, link.interface, stage, guard, verify=verify)
            await verify()
            session['peer'] = (t('anDrop · My Xiaomi account', 'anDrop · 我的 Xiaomi 账号')
                               if channel.peer_application == ACCOUNT_APP.encode() else
                               t('Android · My Xiaomi account', 'Android · 我的 Xiaomi 账号'))
        stage('lyra_express')
        async with control(channel, guard=guard if account is not None else None) as exchange:
            async with tcp_lane(link, host, exchange) as (reader, cipher):
                exchange.check_active()
                stage.ok()
                await receive_files(engine, session, exchange, reader, cipher, stage, saved, verify)
                async with asyncio.timeout(6):
                    await (channel if account is not None or isinstance(channel, GuestLane) else kcp).drain()
                exchange.check_active()
                stage.ok()
        saved = await materialize_received(saved, diagnostic)
        if account is not None:
            guard()
        engine.complete_received_files(session, saved, session['count'], session['total'])
    except (Withdrawn, asyncio.CancelledError):
        stage.trace(stage.step, 'cancelled')
        engine.update(session, 'cancelled', files=saved)
    except Declined:
        stage.trace(stage.step, 'declined')
        engine.update(session, 'declined')
        try:
            async with asyncio.timeout(2):
                if isinstance(channel, GuestLane):
                    await channel.drain()
                elif account is None:
                    await kcp.drain()
                elif channel is not None and account.current():
                    await channel.drain()
        except Exception:
            pass
    except Exception as error:
        stage.failed(error)
        diagnostic('receive_failed', **transfer_failure_fields(error))
        detail = (t('Files saved, but Xiaomi Share did not confirm the receipt.',
                    '文件已保存，但未能确认小米互传收到完成应答。') if saved else transfer_error_detail(error))
        engine.update(session, 'failed', files=saved, detail=detail)
    finally:
        try:
            if isinstance(channel, GuestLane):
                await channel.close()
            elif account is not None and channel is not None:
                channel.close()
        finally:
            kcp.close()
            await engine.reset(session)


class LyraReceiver:
    """The advertised endpoint exists only while the regular receiver is available."""
    def __init__(self, engine, emit):
        self.engine, self.emit = engine, emit
        self._task = None
        self._name = None
        self._last = None
        self._account = None

    def _eligible(self):
        binding = getattr(self.engine, 'xiaomi_binding', None)
        return (self.engine._may_observe_receiver() and not self.engine.trusted_only
                and (binding is None or binding.active is True))

    def sync(self):
        account = AccountRegistration.capture(self.engine)
        name = 'anDrop' if account is not None else sharing_name(self.engine.name)
        if account is None and name:
            name = guest_label(name)
        changed = ((self._account is None) != (account is None)
                   or (self._account is not None and not self._account.current()))
        if self._task and (not self._eligible() or self._name != name or changed):
            self._task.cancel()
            self._task = None
        if not self._task and self._eligible():
            self._name = name
            self._account = account
            self._last = None
            self._task = self.engine.launch(self._listen(name))

    def _record(self, code):
        if self._task is asyncio.current_task() and self._last != code:
            self._last = code
            self.emit('diagnostic', phase='discovery', detail='lan_' + code)

    async def _listen(self, name):
        owner = asyncio.current_task()
        while self._task is owner and self._eligible():
            try:
                link = _link(await asyncio.to_thread(interfaces))
                if link:
                    await self._offer(link, owner, name)
                else:
                    self._record('lyra_no_route')
            except Exception:
                self._record('lyra_listener_failed')
            await asyncio.sleep(3)

    async def _offer(self, link, owner, name):
        account = self._account or AccountRegistration.capture(self.engine)
        if account is not None:
            device_id = account.short_id()
        listener = await LyraListener.open(link.interface, link.address)
        if account is None:
            device_id = f'{secrets.randbelow(0xffffffff) + 1:08X}'
        elif self._task is not owner or not account.current() or not self._eligible():
            listener.close()
            return
        accepted = False

        def announced(stage):
            if stage == 'lyra_advertising' and self._task is owner and self._last != stage:
                self._last = stage
                self.emit('diagnostic', phase='discovery', detail='lan_lyra_advertising')

        options = {'account': True} if account is not None else {}
        ad = asyncio.create_task(advertise(link.interface, link.address, listener.port,
                                           device_id, name, announced, **options))
        pending = asyncio.create_task(listener.accept())
        try:
            while True:
                done, _ = await asyncio.wait((ad, pending), timeout=5, return_when=asyncio.FIRST_COMPLETED)
                if account is not None and not account.current():
                    return
                if ad in done:
                    await ad
                    raise ConnectionError('Advertisement stopped')
                if pending in done:
                    kcp, host = pending.result()
                    break
                if _link(await asyncio.to_thread(interfaces)) != link:
                    return
            if self._task is not owner or not self._eligible():
                return
            self._record('lyra_incoming')
            session = dict(id=uuid.uuid4().hex, direction='receive', protocol='lyra',
                           brand='Xiaomi', central='', peer=t('Xiaomi Share (unverified)', '小米互传（身份未验证）'))
            self.engine.session = session
            self._task = None
            session['task'] = self.engine.launch(receive(self.engine, self.emit, link, host, device_id,
                                                         kcp, session, account=account, name=name))
            # Cancellation before the first coroutine step skips its finally.
            session['task'].add_done_callback(lambda task: kcp.close() if task.cancelled() else None)
            accepted = True
            self.engine.read_state()
        finally:
            ad.cancel()
            pending.cancel()
            if not accepted:
                listener.close()
            await asyncio.gather(ad, pending, return_exceptions=True)
