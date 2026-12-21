# SPDX-License-Identifier: GPL-3.0-only
"""MiShare over the selected local Lyra channel. No route changes.

Wire references: MiShare Packet/OneHop fixtures in scripts/research/xiaomi-lyra-route,
HyperClix MiExpress and HyperConnectivity's accountless Lyra sender.
"""
import asyncio
import itertools
from contextlib import asynccontextmanager, contextmanager, nullcontext
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import struct
import tempfile
import time
import unicodedata
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from android_files import safe_name
from engine import (LANTrace, TransferError, emit, t, transfer_error_detail,
                    transfer_failure_fields)
from file_types import file_mime_type
import lyra_channel
from lyra_channel import GUEST_NAME, LyraChannel, MAX_PAYLOAD, bundle_id, fields, pb
from lyra_kcp import DestinationExpired, LyraKCP, open_stream
from motion_photos import prepare_send


MAX_FILES = 256
MAX_BYTES = 16 * 1024**3
CHUNK = 256 * 1024
ACCOUNT_APP = 'com.takeruf.anDrop.beta'
_HEADER = struct.Struct('!HHI')
_TCP = struct.Struct('!HII')
_I = struct.Struct('!I')
_Q = struct.Struct('!Q')


def check(condition):
    if not condition:
        raise ValueError('Invalid MiShare message')


class AccountRegistration:
    """One host registration, from selection or advertisement through receipt."""
    @classmethod
    def capture(cls, engine):
        binding = getattr(engine, 'xiaomi_binding', None)
        return None if binding is None else cls(engine, binding)

    def __init__(self, engine, binding):
        self.engine, self.binding = engine, binding
        self.generation = binding.generation

    def current(self):
        return (getattr(self.engine, 'xiaomi_binding', None) is self.binding
                and self.binding.active is True and type(self.generation) is int
                and self.binding.generation == self.generation)

    def check(self):
        if not self.current():
            raise asyncio.CancelledError

    def short_id(self):
        from lyra_account_auth import load_account
        self.check()
        account = load_account(self.binding.record())
        check(account.device_type == 21)
        return account.short_id

    async def channel(self, kcp, interface, stage, guard, *, target=None, verify=None):
        from lyra_account_channel import LyraAccountChannel

        # The account channel proves possession and account membership before
        # calling us and binds the resulting peer (including its key) to the
        # negotiated data channel. Never persist it or put it in the UI session.
        attempted = False
        authorized = False
        expected = getattr(target, 'full_id', None)

        async def authorize(connection, peer):
            nonlocal attempted, authorized
            if attempted or connection is not kcp:
                attempted, authorized = True, False
                return False
            attempted = True
            if verify is not None:
                await verify()
            guard()
            if (not isinstance(peer.full_id, str) or not re.fullmatch('[0-9A-F]{64}', peer.full_id)
                    or peer.short_id != peer.full_id[:8] or type(peer.device_type) is not int
                    or (expected is not None and peer.full_id != expected)):
                return False
            if target is None:
                # The account channel also requires our exact destination,
                # the peer's device credential and matching UserInfo.
                authorized = peer.device_type in (1, 2, 21)
            else:
                authorized = peer.device_type in (1, 2) and target.matches_account_peer(peer) is True
            return authorized

        def mark(step):
            guard()
            stage(step)

        guard()
        connect = LyraAccountChannel.accept if target is None else LyraAccountChannel.open
        options = {} if expected is None else {'expected_full': expected}
        channel = await connect(kcp, record=self.binding.record(), interface=interface,
                                name='anDrop', on_stage=mark, authorize=authorize, **options)
        try:
            guard()
            check(authorized)
            return channel
        except BaseException:
            channel.close()
            raise


def node(kind, tag, value):
    return _HEADER.pack(kind, tag, len(value)) + value


def integer(tag, value):
    return node(3, tag, _I.pack(value))


def length(tag, value):
    return node(4, tag, _Q.pack(value))


def frame(branch, *items):
    return node(257, 65535, struct.pack('!H', branch) + node(256, branch, b''.join(items)))


def parse_frame(raw):
    check(18 <= len(raw) <= 65535)
    check(_HEADER.unpack_from(raw) == (257, 65535, len(raw) - 8))
    branch = int.from_bytes(raw[8:10], 'big')
    check(_HEADER.unpack_from(raw, 10) == (256, branch, len(raw) - 18))
    data, pos = {}, 18
    while pos < len(raw):
        check(len(raw) - pos >= 8 and len(data) < 32)
        kind, tag, size = _HEADER.unpack_from(raw, pos)
        pos += 8
        check(tag not in data and size <= len(raw) - pos)
        data[tag] = kind, raw[pos:pos + size]
        pos += size
    return branch, data


def value(data, tag, kind=5):
    check(tag in data and data[tag][0] == kind)
    return data[tag][1]


def number(data, tag, kind=3):
    raw = value(data, tag, kind)
    check(len(raw) == {1: 1, 3: 4, 4: 8}[kind])
    return int.from_bytes(raw, 'big')


def business(serial, tag, *items, version=1):
    payload = pb((1, tag), (2, pb(*items)), (3, version))
    wire = frame(2, integer(0, serial), node(5, 1, payload), node(1, 2, b'\0'))
    if len(wire) > MAX_PAYLOAD:
        raise TransferError(t('Select fewer files for Xiaomi Share.', '请减少本次小米互传的文件数量。'))
    return wire


class Declined(Exception):
    """A stop on the channel. Only a matching file reply can establish refusal."""
    def __init__(self, *, file_rejected=False):
        self.file_rejected = file_rejected


class _UnverifiedDecision(Declined):
    """A nonzero file response whose meaning or job could not be verified."""


class Withdrawn(Declined):
    """The sender cancelled the outstanding offer on this channel."""


class _InvalidReply(ValueError):
    """The peer's message could not be matched to the expected reply."""


@contextmanager
def _validate_reply():
    # Scope this to parsing and checking received data. Local file checks and
    # transport operations can also raise ValueError, even during a transfer.
    try:
        yield
    except ValueError as error:
        raise _InvalidReply(*error.args) from error


def incoming_frame(raw, request=None):
    branch, data = parse_frame(raw)
    envelope = {}
    if branch == 2:
        check(number(data, 2, 1) == 0)
        envelope = fields(value(data, 1))
        # MiFileSend.checkDirections: tag 3 is FileSendCancel, tag 4 its
        # response. The native proto3 writer omits cancelReason zero.
        if request is not None and envelope.get(1) == 3 and 2 in envelope:
            check(data.keys() == {0, 1, 2} and envelope.keys() <= {1, 2, 3}
                  and envelope.get(3, 0) in (0, 1))
            number(data, 0)
            body = fields(envelope[2])
            check(body.keys() <= {1, 3} and body.get(1) == request and body.get(3, 0) in (0, 1))
            raise Withdrawn
    return branch, data, envelope


class _Message(dict):
    """Keep the FileSendProtocol version separate from the body's own fields."""
    def __init__(self, envelope, frame=None):
        super().__init__(fields(envelope.get(2, b''), repeated=(5,) if envelope[1] == 1 else ()))
        self.version = envelope.get(3, 0)
        # MiShare 5.x P1.d.c writes just tag and body. Keep the original
        # Express fields for byte comparison, never a re-encoded manifest.
        self.offer_frame = frame if envelope[1] == 1 and envelope.keys() == {1, 2} else None
        # Only classify the known negative reply. A timeout can produce it too.
        self.known_rejection = (
            envelope[1] == 2 and envelope.keys() <= {1, 2, 3} and self.version in (0, 1)
            and self.keys() <= {1, 2, 3} and self.get(3) == 1
            and frame is not None and frame.keys() == {0, 1, 2}
            and frame[0][0] == 3 and len(frame[0][1]) == _I.size)


class _QueueLink:
    """Give an ordered inbox the same input positions as message-mode KCP."""
    def __init__(self, link):
        self.link = link
        self.queue = link.inbox
        self.received_at = 0
        self.read_progress = asyncio.Event()
        self.waiting = False
        # Observe the dequeue itself. The transport may still be processing
        # the result after the queue has become empty.
        link.inbox = self

    def __getattr__(self, name):
        return getattr(self.queue, name)

    @property
    def input_count(self):
        return self.received_at + self.queue.qsize()

    def read_blocked(self):
        return self.waiting and self.queue.empty()

    async def get(self):
        self.waiting = True
        self.read_progress.set()
        try:
            raw = await self.queue.get()
            self.received_at += 1
            return raw
        finally:
            self.waiting = False

    async def receive(self):
        read = self.link.receive
        # A bound queue.get already points at the original inbox.
        return await (self.get() if read == self.queue.get else read())

    async def send(self, raw):
        boundary = self.input_count
        await self.link.send(raw)
        return boundary


class _DecisionLink:
    """Check the single-packet file decision at the transport handoff."""
    def __init__(self, control, inspect):
        self.control, self.inspect = control, inspect
        self.link = control._input
        self.writer = asyncio.current_task()

    def __getattr__(self, name):
        return getattr(self.link, name)

    async def send(self, raw):
        # Heartbeats from the reader must still be able to make progress.
        if asyncio.current_task() is not self.writer:
            return await self.link.send(raw)
        if isinstance(self.link, LyraKCP):
            # A PUSH reopening the window may itself carry the withdrawal.
            # Wait outside the send lock, then let the reader authenticate it.
            await self.control.watch_decision(self.link._space(), self.inspect)
            with self.link.guard_unsent(self.control.pending, self.inspect):
                self.control.check_active()
                return await self.link.send(raw)
        await self.control.check_decision(self.inspect)
        self.control.check_active()
        return await self.link.send(raw)


class Control:
    """Maintain one pending receive so channel heartbeats also work during TCP."""
    def __init__(self, channel, guard=None):
        self.guard = guard
        if guard is not None:
            self.account_sender = channel.peer_application
        self.pending = None
        self.channel = channel
        self._framed = isinstance(channel, lyra_channel.LyraChannel)
        self._input = channel._kcp if self._framed else channel
        if not isinstance(self._input, LyraKCP):
            self._input = _QueueLink(self._input)
            if self._framed:
                channel._kcp = self._input
            else:
                self.channel = self._input

    def check_active(self):
        if self.guard is not None:
            self.guard()
            if self._framed:
                # Long TCP streams can outlive a certificate or the physical
                # connection between two authenticated control messages.
                self.channel._ready()

    def listen(self):
        if self.pending is None:
            self.pending = asyncio.create_task(self.channel.receive())
            # Cancellation before the first coroutine step also wakes ready().
            self.pending.add_done_callback(lambda _: self._input.read_progress.set())

    async def close(self):
        try:
            if self.pending is not None:
                self.pending.cancel()
                await asyncio.gather(self.pending, return_exceptions=True)
        finally:
            if isinstance(self._input, _QueueLink):
                self._input.link.inbox = self._input.queue
                if self._framed:
                    self.channel._kcp = self._input.link

    async def send(self, raw):
        """Return the input position at application dispatch, before any reply."""
        async with asyncio.timeout(15):
            self.check_active()
            sent = await self.channel.send(raw)
            self.check_active()
            return self.channel.sent_at if self._framed else sent

    async def request(self, raw):
        async with asyncio.timeout(15):
            await self.ready()
            _check_early_reply(self.pending)
            before = self._input.input_count
            guard = (self._input.guard_unsent(self.pending, _check_decline)
                     if isinstance(self._input, LyraKCP) else nullcontext())
            with guard:
                dispatched = await self.send(raw)
            # Input during a send-window stall can be just a heartbeat. Let
            # the same reader authenticate it and inspect the actual reply.
            if dispatched > before and await self.ready() and self.channel.received_at <= dispatched:
                _check_early_reply(self.pending)

    def blocked(self, *, allow_gap=False):
        # An incomplete re-offer keeps its first arrival position even if
        # we're allowed to reply before its missing fragments arrive.
        if allow_gap and isinstance(self._input, LyraKCP):
            return self._input._waiting and not self._input._readable.is_set()
        return (allow_gap or not (self._framed and self.channel._buf)) and self._input.read_blocked()

    async def ready(self, *, allow_gap=False):
        # A queued record remains in flight through framing, authentication,
        # heartbeat processing and any suspension after dequeue. Do not lose
        # it by cancelling the reader or guessing how many turns it needs.
        self.listen()
        while not self.pending.done():
            if self.blocked(allow_gap=allow_gap):
                return False
            self._input.read_progress.clear()
            await self._input.read_progress.wait()
        return True

    async def check_decision(self, inspect):
        """Consume only authenticated input already available before a reply."""
        async with asyncio.timeout(15):
            while await self.ready(allow_gap=True):
                inspect(self.pending.result())
                self.pending = None

    async def watch_decision(self, operation, inspect):
        """Race a local wait with the existing reader, giving stops priority."""
        self.listen()
        task = asyncio.create_task(operation)
        try:
            while not task.done():
                await asyncio.wait((task, self.pending), return_when=asyncio.FIRST_COMPLETED)
                if self.pending.done():
                    inspect(self.pending.result())
                    self.pending = None
                    self.listen()
            result = task.result()
        except BaseException:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        # A record can be in flight after dequeue even if the local wait won.
        await self.check_decision(inspect)
        return result

    async def send_decision(self, raw, inspect):
        if not self._framed:
            await self.check_decision(inspect)
            return await self.send(raw)
        self.channel._kcp = _DecisionLink(self, inspect)
        try:
            return await self.send(raw)
        finally:
            self.channel._kcp = self._input

    def check_stop(self, request):
        """Leave other records with the reader for the stream/receipt path."""
        if self.pending.done():
            _, _, envelope = incoming_frame(self.pending.result(), request)
            if envelope.get(1) in (3, 4, 5):
                raise Declined

    async def receive(self, expected, seconds=30, *, on_complete=None, on_repeat=None, request=None):
        async with asyncio.timeout(seconds):
            while True:
                self.listen()
                raw = await self.pending
                self.check_active()
                with _validate_reply():
                    branch, data, envelope = incoming_frame(raw, request)
                self.pending = None
                if branch == 2:
                    if envelope.get(1) in (3, 4, 5):
                        raise Declined
                    if on_repeat is not None and envelope.get(1) == 1:
                        # One re-offer at most, inside the original deadline.
                        # No second response. The next frame must start a file.
                        check(expected == 3 and on_complete is None)
                        await on_repeat(data)
                        on_repeat = None
                        continue
                    if on_complete is not None and envelope.get(1) == 7:
                        on_complete(_Message(envelope))
                        continue
                if branch != expected:
                    raise _InvalidReply('Invalid MiShare message')
                return data

    async def message(self, tag, seconds=60):
        data = await self.receive(2, seconds)
        with _validate_reply():
            envelope = fields(value(data, 1))
            check(envelope.get(1) == tag)
            return _Message(envelope, data)


@asynccontextmanager
async def control(channel, *, guard=None):
    stream = Control(channel, guard)
    try:
        yield stream
    finally:
        await stream.close()


def encode_chunk(cipher, stream_id, offset, chunk):
    meta = frame(256, node(5, 0, b''), integer(1, stream_id), length(2, offset), integer(3, len(chunk)))
    nonce = os.urandom(12)
    sealed = cipher.encrypt(nonce, chunk + meta + struct.pack('!H', len(meta)), None)
    return _TCP.pack(0, 0, 12 + len(sealed)) + nonce + sealed[-16:] + sealed[:-16]


async def read_chunk(reader, cipher, stream_id, offset):
    async with asyncio.timeout(120):
        _, _, size = _TCP.unpack(await reader.readexactly(_TCP.size))
        check(30 <= size <= 16 * 1024**2)
        wire = await reader.readexactly(size)
    plain = cipher.decrypt(wire[:12], wire[28:] + wire[12:28], None)
    meta_size = int.from_bytes(plain[-2:], 'big')
    check(18 <= meta_size <= len(plain) - 2)
    split = len(plain) - 2 - meta_size
    branch, data = parse_frame(plain[split:-2])
    check(branch == 256 and number(data, 1) == stream_id and
          number(data, 2, 4) == offset and number(data, 3) == split)
    return plain[:split]


def valid_name(name):
    check(name == safe_name(name) and not name.startswith('.') and name.strip()
          and all(unicodedata.category(c) not in ('Cf', 'Cc') for c in name))
    return unicodedata.normalize('NFC', name).casefold()


def snapshot(info):
    check(stat.S_ISREG(info.st_mode))
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@dataclass(frozen=True, repr=False)
class Source:
    path: Path
    identity: tuple
    tag: bytes

    @property
    def size(self):
        return self.identity[2]

    def metadata(self, *, fallback='application/octet-stream'):
        mime = file_mime_type(self.path, fallback=fallback)
        return pb((1, self.path.name.encode()), (2, self.size), (3, self.tag), (5, mime.encode()))


def sources(paths):
    check(1 <= len(paths) <= MAX_FILES)
    result, names = [], set()
    for path in map(Path, paths):
        sig = snapshot(path.lstat())
        key = valid_name(path.name)
        check(key not in names)
        names.add(key)
        result.append(Source(path, sig, str(len(result) + 1).encode()))
    check(sum(item.size for item in result) <= MAX_BYTES)
    return result


class Stages:
    def __init__(self, session):
        self.trace = LANTrace(session)
        self.step = 'prepare'

    def __call__(self, step):
        self.step = step
        self.trace(step, 'start')

    def ok(self):
        self.trace(self.step, 'ok')

    def service_negative(self, error):
        return (isinstance(error, lyra_channel.LyraChannelError)
                and self.step == error.stage == 'lyra_service' and error.service_negative)

    def failed(self, error):
        if isinstance(error, TimeoutError):
            self.trace(self.step, 'timeout')
        elif self.service_negative(error) or isinstance(error, Declined):
            self.trace(self.step, 'peer_error')
        else:
            self.trace.failure(self.step, error)


def sharing_name(name):
    # Receiver.sync also runs during other transfers. An empty label disables
    # both advertisement and channel setup without raising in that observer.
    if not isinstance(name, str):
        return ''
    name = ''.join(' ' if unicodedata.category(c) == 'Zs' else c for c in name)
    if not name.isprintable():
        return ''
    # Match the advertisement's NFC spelling before applying the wire limit.
    name = unicodedata.normalize('NFC', name)
    return name.encode('utf-8')[:64].decode('utf-8', 'ignore').strip(' ') or 'anDrop'


def _check_decline(raw):
    with _validate_reply():
        branch, data = parse_frame(raw)
        if branch == 2 and fields(value(data, 1)).get(1) in (3, 4, 5):
            raise Declined


def _check_early_reply(pending):
    if pending.done():
        _check_decline(pending.result())
        raise _InvalidReply('Premature acknowledgement')


async def _stream(source, stream_id, writers, cipher, progress, pending, *, guard=None):
    fd = os.open(source.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as file:
        check(snapshot(os.fstat(fd)) == source.identity)
        offset = 0
        while True:
            if guard is not None:
                guard()
            _check_early_reply(pending)
            chunk = file.read(CHUNK)
            check(offset + len(chunk) <= source.size)
            if not chunk:
                check(offset == source.size and snapshot(os.fstat(fd)) == source.identity)
            writer = next(writers)
            writer.write(encode_chunk(cipher, stream_id, offset, chunk))
            async with asyncio.timeout(120):
                await writer.drain()
            if not chunk:
                return
            offset += len(chunk)
            progress(offset)
            await asyncio.sleep(0)


def _file_offer(name, batch, *, account=False, pr4_guest=False):
    if not name:
        raise TransferError(t('Choose a printable sharing name for Xiaomi Share.',
                              '请为小米互传选择仅含可打印字符的共享名称。'))
    # PR #4 (f964409), lyra_express: a decimal millisecond task and no
    # FileSendProtocol version in the public single-file business messages.
    if pr4_guest:
        name = GUEST_NAME
        job = str(time.time_ns() // 1_000_000).encode()
    else:
        job = str(uuid.uuid4()).encode()
    request_id = 1
    app_id = bundle_id(ACCOUNT_APP) if account else bundle_id()
    fallback = 'file/*' if pr4_guest else 'application/octet-stream'
    request = business(1, 1, (1, request_id), (2, name.encode()), (3, job),
                       *((5, item.metadata(fallback=fallback)) for item in batch),
                       (7, b'android.intent.action.SEND'), (10, app_id.encode()),
                       version=None if pr4_guest else 1)
    return request_id, job, request


async def send_files(engine, session, target, channel, batch, stage, *, offer=None, guard=None,
                     local_address=None, pr4_guest=False):
    total = sum(item.size for item in batch)
    if offer is None:
        name = 'anDrop' if guard is not None else sharing_name(engine.name)
        offer = _file_offer(name, batch, account=guard is not None, pr4_guest=pr4_guest)
    request_id, job, request = offer
    lanes = []
    stage('lyra_express')
    try:
        async with control(channel, guard=guard) as exchange:
            params = await exchange.receive(1, 15)
            with _validate_reply():
                port, count, key = number(params, 3), number(params, 5, 1), value(params, 4)
                check(1024 <= port <= 65535 and 1 <= count <= 8 and len(key) == 16)
            cipher = AESGCM(key)
            async with asyncio.timeout(12):
                for _ in range(count):
                    lanes.append(await open_stream(target.host, port, target.interface, target.scope))
                    if guard is not None:
                        exchange.check_active()
                    if local_address is not None:
                        # open_stream pins the same numeric peer and interface.
                        # A new address on that interface still changes the route.
                        check(lanes[-1].get_extra_info('sockname')[0] == local_address)
            stage.ok()
            stage('file_offer')
            fallback = 'file/*' if pr4_guest else 'application/octet-stream'
            stage.trace.declaration('offer', file_mime_type(batch[0].path, fallback=fallback)
                                    if len(batch) == 1 else '*/*')
            await exchange.request(request)
            stage.ok()
            stage('approval')
            engine.update(session, 'waiting', total=total)
            accepted = await exchange.message(2, 90)
            with _validate_reply():
                check(accepted.get(1) == request_id)
                if guard is not None:
                    check(accepted.get(2, job) == job and accepted.version in (0, 1))
            if accepted.get(3, 0) != 0:
                if accepted.known_rejection and accepted.get(2, job) == job:
                    raise Declined(file_rejected=True)
                raise _UnverifiedDecision
            if pr4_guest:
                with _validate_reply():
                    check(accepted.get(2, job) == job and accepted.version in (0, 1))
            stage.ok()
            stage('lyra_stream')
            done = 0
            parallel = itertools.cycle(lanes)
            engine.update(session, 'transferring', completed=0, total=total)
            for index, source in enumerate(batch, 1):
                await exchange.request(frame(3, integer(0, 0), integer(1, index), length(2, source.size),
                                             node(5, 3, b''), node(5, 4, source.path.name.encode()),
                                             node(5, 5, source.tag)))
                begin = await exchange.receive(4)
                with _validate_reply():
                    check(number(begin, 1) == index and number(begin, 2) in (1, 2))
                async with asyncio.timeout(120):
                    await exchange.ready()  # Also check early replies on an empty stream.
                writers = parallel if number(begin, 2) == 2 else itertools.repeat(lanes[0])
                await _stream(source, index, writers, cipher,
                              lambda n: engine.progress(session, done + n, total), exchange.pending,
                              guard=exchange.check_active if guard is not None else None)
                end = await exchange.receive(5, 120)
                with _validate_reply():
                    check(number(end, 1) == index and number(end, 2) == 1)
                done += source.size
            stage.ok()
            stage('receipt')
            engine.update(session, 'confirming', completed=done, total=total)
            # PR #4 advances the request ID along with the Express serial.
            # OneHop routes completion by the original request ID.
            completion_id = 2 if pr4_guest else request_id
            await exchange.request(business(2, 7, (1, completion_id), (2, job),
                                            version=None if pr4_guest else 1))
            receipt = await exchange.message(8, 90)
            if pr4_guest:
                with _validate_reply():
                    check(receipt.get(1) == completion_id and receipt.get(3, 0) == 0
                          and receipt.get(2, job) == job
                          and receipt.version in (0, 1))
            else:
                # MiShare's wifi action can report a connection attempt.
                # HyperClix's version-one profile uses it after saving.
                action = receipt.get(3, b'')
                check(receipt.get(1) == request_id and
                      (action == b'' or (action == b'wifi' and accepted.version == receipt.version == 1)))
            stage.ok()
            engine.update(session, 'complete', completed=done, total=total)
    finally:
        for writer in lanes:
            writer.close()


async def send_selected(engine, session, target, paths, preserve_originals):
    stage = Stages(session)

    def missing():
        stage.trace('lyra_kcp', 'missing')
        engine.update(session, 'failed', detail=t('Choose Xiaomi Share again on this Wi-Fi.',
                                                   '请在同一 Wi-Fi 下重新选择小米互传设备。'))

    if target is None:
        return missing()
    account = AccountRegistration.capture(engine)
    # Engine.send already bounded the picker label, including any disambiguation code.
    session.setdefault('peer', target.name)
    session.update(brand='Xiaomi', protocol='lyra')
    if not engine.start_outgoing(session, target.handle):
        stage.trace('prepare', 'busy')
        engine.update(session, 'failed', detail=t('This device is busy.', '设备正忙。'))
        return
    kcp = channel = None

    def guard():
        account.check()
        if (engine.outgoing.get(session['id']) is not session or session.get('cancel_requested')
                or session.get('peer_id') != target.handle or not engine.scan_enabled or engine._observer_sleep):
            raise asyncio.CancelledError

    try:
        if account is not None:
            guard()
        with tempfile.TemporaryDirectory(prefix='anDrop-Lyra-') as work:
            engine.update(session, 'preparing', count=len(paths))
            if not preserve_originals:
                paths = await prepare_send(paths, work)
            if account is not None:
                guard()
            batch = sources(paths)
            # Check the exact Express frame before connecting, then send those same bytes.
            name = 'anDrop' if account is not None else sharing_name(engine.name)
            pr4_guest = account is None and len(batch) == 1
            offer = _file_offer(name, batch, account=account is not None, pr4_guest=pr4_guest)
            stage('lyra_kcp')
            engine.update(session, 'connecting', name=batch[0].path.name, count=len(batch))
            async with asyncio.timeout(25):
                kcp = await LyraKCP.connect(target.host, target.port, target.interface, target.scope,
                                            expires=getattr(target, 'expires', None))
                if account is None:
                    channel = await LyraChannel.open(kcp, name=GUEST_NAME if pr4_guest else name,
                                                     medium=getattr(target, 'medium', 128),
                                                     pr4_guest=pr4_guest, on_stage=stage)
                else:
                    channel = await account.channel(kcp, target.interface, stage, guard, target=target)
            await send_files(engine, session, target, channel, batch, stage, offer=offer,
                             guard=guard if account is not None else None,
                             local_address=kcp._sock.getsockname()[0] if account is not None else None,
                             pr4_guest=pr4_guest)
    except DestinationExpired:
        missing()
    except asyncio.CancelledError:
        stage.trace(stage.step, 'cancelled')
        engine.update(session, 'cancelled')
    except Exception as error:
        if isinstance(error, Declined) and stage.step == 'approval' and error.file_rejected:
            stage.trace(stage.step, 'declined')
            engine.update(session, 'declined')
            return
        stage.failed(error)
        emit('diagnostic', detail='send_failed', phase=session.get('state'),
             transfer_id=session['id'], **transfer_failure_fields(error))
        if stage.service_negative(error):
            detail = t('Xiaomi Share on the other device did not accept the connection. '
                       'No files were offered. Choose “Show Logs”.',
                       '对方的小米互传服务未接受连接。尚未发出文件传输请求。请点按“查看日志”。')
        elif stage.step == 'receipt':
            detail = t('No receipt from Xiaomi Share. Check the phone before retrying.',
                       '未收到小米互传的完成确认。请先检查手机上的文件，再决定是否重试。')
        elif isinstance(error, (_InvalidReply, _UnverifiedDecision)):
            detail = t('Could not verify the other device’s response. Choose “Show Logs”.',
                       '无法确认对方设备的响应。请点按“查看日志”。')
        elif isinstance(error, Declined):
            detail = t('The other device stopped the transfer.', '对方设备已停止传输。')
        else:
            detail = transfer_error_detail(error, receiving=False)
        engine.update(session, 'failed', detail=detail)
    finally:
        if account is not None and channel is not None:
            channel.close()
        if kcp is not None:
            kcp.close()
        await engine.reset(session)
