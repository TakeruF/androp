# SPDX-License-Identifier: GPL-3.0-only
"""Huawei Nearby DTCP file transfer on previously authenticated streams.

HwNearby 11 uses a 12-byte envelope around the P40 FileShareInfo. send_session
and receive_session implement the fixed-block transport. Sender and Receiver
drive HMTP for a single ordinary offer. Callers supply the native file I/O.
This module never opens a connection or substitutes for Nearby authentication.
See scripts/research/huawei-nearby.md and scripts/research/huawei42/dtcp.md.
"""
from functools import partial
import secrets
import struct

import honor_dtcp
from dtcp_preview import (DTCPError, MAX_PREVIEW, OfferedFile, Preview, Reader, encode_file_share,
                          encode_utf, read_file_share, validated_total)


LOCAL_VERSION = 600  # P40 MediaPreviewInfo. No inference from OS version or BLE.
_HMTP_VERSIONS = (500, 600, 700, 901)
_VERSIONS = (300, 400, *_HMTP_VERSIONS)
DEFAULT_HMTP_PORT = honor_dtcp.DEFAULT_HMTP_PORT
_GREETING = b'Huawei.DTCP.Version:'
_PROGRESS = b'DfilePercent#'
BLOCK_SIZE = 8192
_HEADER = struct.Struct('>2sI')
_MAGIC = b'\x0c\x0d'
MAX_PAYLOAD = BLOCK_SIZE - _HEADER.size
# DataTransProtocol writes this once per transfer, even for all-empty files.
# Version, bytes of page parameters, page header length, page tail length.
STREAM_HEADER = struct.pack('>2sIIII', _MAGIC, 1, 8, _HEADER.size, 0)


def _check_version(version):
    if type(version) is not int or version not in _VERSIONS:
        raise DTCPError('Unsupported Nearby DTCP version')


def _check_pair(left, right):
    _check_version(left)
    _check_version(right)
    if 901 in (left, right) and left != right:
        raise DTCPError('DTCP 901 requires explicit 901 on both endpoints')


def transport_for(sender_version, receiver_version):
    """The direction matters. Never retry a failed negotiation with a lower version."""
    _check_pair(sender_version, receiver_version)
    if sender_version == receiver_version == 300:
        return 'dftp'
    if min(sender_version, receiver_version) < 500:
        return 'blocks'
    if sender_version == 500 and receiver_version > 500:
        # HwNearby 10 sends via DFile only to another 500. HwNearby 11
        # expects a block stream from a 500 sender.
        return 'blocks'
    if sender_version > 500 and receiver_version == 500:
        # HwNearby 11 requests DFile but HwNearby 10 expects blocks. No
        # reliable way to resolve this mismatch based on the greeting.
        raise DTCPError('Ambiguous DTCP 500 transport')
    return 'dfile'


def uses_dfile(sender_version, receiver_version):
    return transport_for(sender_version, receiver_version) == 'dfile'


def _require_blocks(sender_version, receiver_version):
    if transport_for(sender_version, receiver_version) != 'blocks':
        raise DTCPError('Native Nearby transport required')


def encode_preview(files, *, peer_version, thumbnail=None, envelope=True, local_version=LOCAL_VERSION):
    _check_pair(local_version, peer_version)
    body = encode_file_share(files, has_counts=min(local_version, peer_version) >= 400,
                             thumbnail=thumbnail, allow_single_video=local_version == peer_version == 901)
    if not envelope:
        return body
    if len(body) + 12 > MAX_PREVIEW:
        raise DTCPError('Oversize DTCP offer')
    return struct.pack('>qi', sum(item.size for item in files), 6) + body


def read_preview(stream, *, peer_version, envelope=True, local_version=LOCAL_VERSION):
    _check_pair(local_version, peer_version)
    reader = Reader(stream, MAX_PREVIEW)
    total = None
    if envelope:
        total = reader.int64()
        if total < 0 or reader.int32() != 6:
            raise DTCPError('Unsupported share')
    return read_file_share(reader, has_counts=min(local_version, peer_version) >= 400,
                           expected_total=total)


def encode_block(data):
    if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_PAYLOAD:
        raise DTCPError('Invalid DTCP block payload')
    return (_HEADER.pack(_MAGIC, len(data)) + data).ljust(BLOCK_SIZE, b'\0')


def decode_block(raw, *, remaining, previous=None):
    """Do not let a block cross the approved end of an individual file."""
    if not isinstance(raw, bytes) or len(raw) != BLOCK_SIZE or type(remaining) is not int:
        raise DTCPError('Invalid DTCP block')
    magic, length = _HEADER.unpack_from(raw)
    if magic != _MAGIC or not 1 <= length <= min(remaining, MAX_PAYLOAD):
        raise DTCPError('Invalid DTCP block header')
    end = _HEADER.size + length
    # HwNearby 11 reuses one 8192-byte buffer across the whole transfer.
    # A short page can retain the previous suffix. Never save that suffix or
    # accept arbitrary bytes there. Our own encoder always clears it.
    suffix = raw[end:]
    if suffix.strip(b'\0'):
        if not isinstance(previous, bytes) or len(previous) != BLOCK_SIZE or suffix != previous[end:]:
            raise DTCPError('Invalid DTCP block padding')
    return raw[_HEADER.size:end]


def _approve(preview, sender_version, receiver_version, authenticated, user_approved):
    if authenticated is not True or user_approved is not True:
        raise DTCPError('Authenticated connection and explicit approval required')
    _require_blocks(sender_version, receiver_version)
    if validated_total(preview.files) != preview.total_size:
        raise DTCPError('Conflicting preview sizes')


def send_blocks(stream, sources, preview, *, peer_version, authenticated, user_approved,
                local_version=LOCAL_VERSION):
    """Send private snapshots on a blocking, deadline-bound DTCP data stream."""
    _approve(preview, local_version, peer_version, authenticated, user_approved)
    if len(sources) != len(preview.files):
        raise DTCPError('Incomplete source list')
    _write(stream, STREAM_HEADER)
    for source, item in zip(sources, preview.files, strict=True):
        reader = Reader(source, item.size)
        while reader.remaining:
            block = encode_block(reader.take(min(MAX_PAYLOAD, reader.remaining)))
            if stream.write(block) != BLOCK_SIZE:
                raise DTCPError('Short DTCP write')
        if source.read(1) != b'':
            raise DTCPError('Source exceeds approved size')
    stream.flush()


def _receive_blocks(cmd, stream, destination, preview, stopped):
    """Stage each item privately. Publish only after the control stream confirms."""
    from huawei_runtime import STAGING_PREFIX, publish_files
    from pathlib import Path
    import shutil
    import tempfile

    destination = Path(destination).resolve(strict=True)
    if not destination.is_dir():
        raise DTCPError('Invalid DTCP receiver')
    if shutil.disk_usage(destination).free < preview.total_size + 32 * 1024 * 1024:
        _write(cmd, b'notEnoughSpace\n')
        _expect(cmd, b'spaceOK')
        raise OSError(28, 'Insufficient space')
    with tempfile.TemporaryDirectory(prefix=STAGING_PREFIX, dir=destination) as folder:
        if stopped is not None and stopped.is_set():
            raise DTCPError('Receive cancelled')
        _write(cmd, b'confirm\n')
        if Reader(stream, len(STREAM_HEADER)).take(len(STREAM_HEADER)) != STREAM_HEADER:
            raise DTCPError('Unsupported DTCP stream header')
        previous = None
        for item in preview.files:
            remaining = item.size
            with (Path(folder) / item.name).open('xb') as target:
                while remaining:
                    if stopped is not None and stopped.is_set():
                        raise DTCPError('Receive cancelled')
                    raw = Reader(stream, BLOCK_SIZE).take(BLOCK_SIZE)
                    payload = decode_block(raw, remaining=remaining, previous=previous)
                    previous = raw
                    if target.write(payload) != len(payload):
                        raise DTCPError('Short DTCP file write')
                    remaining -= len(payload)
        if stopped is not None and stopped.is_set():
            raise DTCPError('Receive cancelled')
        _write(cmd, b'finish\n')
        _expect(cmd, b'finishOK')
        return publish_files(Path(folder), destination, stopped)


def _write(stream, message):
    if stream.write(message) != len(message):
        raise DTCPError('Incomplete DTCP write')
    stream.flush()


def _command(stream):
    # The transport adapter must impose an overall deadline as well.
    for _ in range(16):
        raw = stream.readline(129)
        if not raw.endswith(b'\n') or len(raw) > 128:
            raise DTCPError('Invalid DTCP command')
        if raw == b'KeepAlive\n':
            _write(stream, b'KeepAliveACK\n')
        elif raw == b'cancel\n':
            _write(stream, b'cancelOK\n')
            raise DTCPError('Peer cancelled')
        else:
            return raw[:-1]
    raise DTCPError('No DTCP command progress')


def _expect(stream, expected):
    if _command(stream) != expected:
        raise DTCPError('Out-of-sequence DTCP command')


def _greeting(version):
    _check_version(version)
    return _GREETING + str(version).encode('ascii') + b'\n'


def _version(line):
    if not isinstance(line, bytes) or not line.startswith(_GREETING):
        raise DTCPError('Expected DTCP version')
    version = line[len(_GREETING):]
    if len(version) != 3 or not version.isdigit():
        raise DTCPError('Invalid DTCP version')
    peer = int(version)
    _check_version(peer)
    return peer


def _negotiate(cmd, *, receiver, local_version):
    if local_version == 901:
        raise DTCPError('DTCP 901 requires the authenticated HMTP control model')
    greeting = _greeting(local_version)
    if receiver:
        _write(cmd, greeting)
    peer = _version(_command(cmd))
    sender_version, receiver_version = (peer, local_version) if receiver else (local_version, peer)
    _require_blocks(sender_version, receiver_version)
    if not receiver:
        _write(cmd, greeting)
    return peer


def send_session(cmd, data, sources, files, *, authenticated, user_approved, thumbnail=None,
                 local_version=LOCAL_VERSION):
    """One flat, non-batched offer. Caller owns both streams and the snapshots.

    For native socket negotiation pass a data(session_id_bytes) opener. It
    must bind Data to the same authenticated channel as Cmd. A pre-bound
    stream is also accepted for callers that already own both endpoints.
    """
    if authenticated is not True or user_approved is not True:
        raise DTCPError('Authenticated connection and explicit approval required')
    preview = Preview(validated_total(files), tuple(files))
    if len(sources) != len(files):
        raise DTCPError('Incomplete source list')
    version = _negotiate(cmd, receiver=False, local_version=local_version)
    session = _command(cmd)
    if not (1 <= len(session) <= 11 and session.removeprefix(b'-').isdigit()
            and -(2**31) <= int(session) < 2**31 and str(int(session)).encode() == session):
        raise DTCPError('Invalid DTCP session')
    if callable(data):
        data = data(session)
    if data is None or data is cmd:
        raise DTCPError('Separate DTCP data channel required')
    _write(data, encode_utf(session.decode('ascii')))
    reader = Reader(data, MAX_PREVIEW)
    reader.take(reader.int32())  # Skip the profile without decoding or saving it.
    _write(data, encode_preview(preview.files, peer_version=version, thumbnail=thumbnail,
                                local_version=local_version))
    _expect(cmd, b'previewOK')
    decision = _command(cmd)
    if decision == b'reject':
        _write(cmd, b'rejectOK\n')
        return False
    if decision == b'notEnoughSpace':
        _write(cmd, b'spaceOK\n')
        raise DTCPError('Insufficient space on peer')
    if decision != b'confirm':
        raise DTCPError('Peer approval required')
    send_blocks(data, sources, preview, peer_version=version, local_version=local_version,
                authenticated=authenticated, user_approved=user_approved)
    _expect(cmd, b'finish')
    _write(cmd, b'finishOK\n')
    return True


def receive_session(cmd, data, destination, *, authenticated, approve, stopped=None,
                    local_version=LOCAL_VERSION):
    """Receive from the same authenticated peer. See send_session for Data."""
    if authenticated is not True or not callable(approve):
        raise DTCPError('Authenticated connection and approval handler required')
    version = _negotiate(cmd, receiver=True, local_version=local_version)
    session = str(secrets.randbits(32) - 2**31)
    _write(cmd, session.encode() + b'\n')
    if stopped is not None and stopped.is_set():
        raise DTCPError('Receive cancelled')
    if callable(data):
        data = data(session.encode('ascii'))
    if data is None or data is cmd:
        raise DTCPError('Separate DTCP data channel required')
    if Reader(data, 13).utf() != session:
        raise DTCPError('Mismatched DTCP session')
    _write(data, bytes(4))
    preview = read_preview(data, peer_version=version, local_version=local_version)
    _write(cmd, b'previewOK\n')
    decision = approve(preview)
    if decision is not True or (stopped is not None and stopped.is_set()):
        _write(cmd, b'reject\n')
        _expect(cmd, b'rejectOK')
        return []
    _approve(preview, version, local_version, authenticated, decision)
    return _receive_blocks(cmd, data, destination, preview, stopped)


class _HMTP:
    """One preview and one native transfer."""

    def _init_version(self, local_version):
        _check_version(local_version)
        if local_version not in _HMTP_VERSIONS:
            raise DTCPError('Unsupported HMTP version')
        self._version = local_version
        self._progress = 0

    def _negotiate_hmtp(self, line, *, receiver):
        if not isinstance(line, bytes) or not line.endswith(b'\n') or len(line) > 128:
            self._fail()
        try:
            if self._version == 901 and line.startswith(_GREETING + b'901:'):
                raise DTCPError('Unsupported DTCP 901 greeting extension')
            peer = _version(line[:-1])
            pair = (peer, self._version) if receiver else (self._version, peer)
            if not uses_dfile(*pair):
                raise DTCPError('Not an HMTP version pair')
        except DTCPError:
            self.abort()
            raise

    def command(self, line):
        # 4.2's ordinary PC offer can omit checkCapability. Do not claim
        # extra capabilities, negotiate ports or adopt HONOR-specific controls.
        if self._version == 901 and isinstance(line, bytes) and line.startswith((
                b'checkCapability', b'Negotiate', b'dfileCreateSocketServerPortReq',
                b'SendPreviewRest', b'DfileBatchFinishOk', b'KeepAlive', b'KeepConnect',
                b'EndConnect')):
            self.abort()
            raise DTCPError('Unsupported DTCP 901 command extension')
        return super().command(line)


class Sender(_HMTP, honor_dtcp.Sender):
    """DTCP file sender. The caller starts HMTP only after DfileStartServerOk."""

    def __init__(self, files, *, authenticated, user_approved, thumbnail=None, local_version=700):
        encoder = None
        if type(local_version) is int and local_version == 901 and thumbnail is not None:
            encoder = partial(encode_preview, local_version=901, peer_version=901)
        super().__init__(files, authenticated=authenticated, user_approved=user_approved,
                         thumbnail=thumbnail, _encode_preview=encoder)
        self._init_version(local_version)
        if local_version == 500 and not self.preview.total_size:
            raise DTCPError('DTCP 500 requires a positive HMTP transfer size')

    @property
    def progress(self):
        """Latest peer-reported transfer percentage. Never a completion signal."""
        return self._progress

    def command(self, line):
        if self.state == 'new':
            self._negotiate_hmtp(line, receiver=False)
            self._state = 'session_id'
            return _greeting(self._version)
        if isinstance(line, bytes) and line.startswith(_PROGRESS):
            self._require('sending')
            if self._version == 500 or len(line) > len(_PROGRESS) + 3 or not line.endswith(b'\n'):
                self._fail()
            n = line[len(_PROGRESS):-1]
            if not n.isdigit() or n.startswith(b'0') or int(n) < self._progress:
                self._fail()
            self._progress = int(n)
            return b''
        if isinstance(line, bytes) and line.startswith(b'commonCmd#'):
            # HONOR's negotiated port extension does not apply to Huawei.
            self._require('waiting_hmtp')
            self._fail()
        return super().command(line)


class _CoAPTCPSender(Sender):
    """Opt in to the port request accepted by the HBN 901 receiver."""

    @property
    def hmtp_port(self):
        self._require('starting_hmtp')
        if self._announced_port is None:
            self._fail()
        return self._announced_port

    def check_file_capability(self, cmd):
        self._require('binding')
        # SessionAbilityUtil.e() requires both capabilities on a CoAP route.
        _write(cmd, b'checkCapability#1#3\n')
        line = cmd.readline(129)
        if line == b'cancel\n':
            _write(cmd, self.command(line))
            return False
        prefix, *abilities = line[:-1].split(b'#')
        if (not line.endswith(b'\n') or prefix != b'checkCapability'
                or len(set(abilities)) != len(abilities)
                or any(value not in (b'1', b'2', b'3', b'4') for value in abilities)
                or not {b'1', b'3'}.issubset(abilities)):
            self.abort()
            raise DTCPError('Peer did not confirm CoAP TCP DFile support')
        return True

    def command(self, line):
        if self.state == 'decision' and line == b'confirm\n':
            self._state = 'waiting_file_port'
            return b'dfileCreateSocketServerPortReq\n'
        if self.state == 'waiting_file_port' and line != b'cancel\n':
            prefix = b'Negotiate#'
            if not isinstance(line, bytes) or not line.startswith(prefix) or not line.endswith(b'\n'):
                self._fail()
            value = line[len(prefix):-1]
            if (not 4 <= len(value) <= 5 or not value.isdigit() or value.startswith(b'0')
                    or not 1024 <= int(value) <= 65535):
                self._fail()
            self._announced_port = int(value)
            self._state = 'waiting_hmtp'
            return b''
        return super().command(line)


class Receiver(_HMTP, honor_dtcp.Receiver):
    """DTCP file receiver. Local verification and DfileFinishOk are both required."""

    def __init__(self, *, authenticated, local_version=700):
        super().__init__(authenticated=authenticated)
        self._init_version(local_version)

    def start(self):
        self._require('new')
        self._state = 'version'
        return _greeting(self._version)

    def command(self, line):
        if self.state == 'version':
            self._negotiate_hmtp(line, receiver=True)
            self._state = 'binding'
            return self._id + b'\n'
        return super().command(line)

    def receive_preview(self, stream):
        ack = super().receive_preview(stream)
        if self._version == 500 and not self.preview.total_size:
            self._fail()
        return ack

    def hmtp_started(self, *, port=DEFAULT_HMTP_PORT):
        self._require('starting_hmtp')
        if type(port) is not int or port != DEFAULT_HMTP_PORT:
            self._fail()
        return super().hmtp_started(port=port)

    def progress(self, percent):
        """Omit 100 and repeats. The 500 profile has no progress command."""
        self._require('receiving')
        if type(percent) is not int or not 0 <= percent <= 100:
            self._fail()
        if self._version == 500 or percent <= self._progress or percent == 100:
            return b''
        self._progress = percent
        return _PROGRESS + str(percent).encode('ascii') + b'\n'


def _advance_901(session, cmd, expected):
    """One complete command. Never drive an application callback out of order."""
    reply = session.command(cmd.readline(129))
    if reply:
        _write(cmd, reply)
    if session.state not in expected:
        raise DTCPError('Unexpected DTCP 901 transition')
    return session.state


def send_901(cmd, data, files, *, authenticated, user_approved, transfer, thumbnail=None,
             coap_dfile_tcp=False):
    """Send one ordinary 901 offer over two peer-bound DTCP streams.

    The provider owns both streams, snapshots, deadlines and cancellation.
    It must verify both streams belong to the same authenticated session and
    bind transfer(port, preview) to that session and peer. The callback returns
    True only after DFile reports local completion.
    Enable coap_dfile_tcp only for a provider with peer-bound TCP DFile. This
    selects the HBN receiver's negotiated port extension and requires both a
    port announcement and listener readiness.
    """
    if type(coap_dfile_tcp) is not bool:
        raise DTCPError('Explicit CoAP TCP DFile selection required')
    sender_type = _CoAPTCPSender if coap_dfile_tcp else Sender
    sender = sender_type(files, authenticated=authenticated, user_approved=user_approved,
                         local_version=901, thumbnail=thumbnail)
    if cmd is data or data is None or not callable(transfer):
        raise DTCPError('Separate DMsg channels and DFile sender required')
    _advance_901(sender, cmd, ('session_id',))
    _advance_901(sender, cmd, ('binding',))
    if coap_dfile_tcp and not sender.check_file_capability(cmd):
        return False
    _write(data, sender.bind_data())
    _write(data, sender.send_preview(data))
    cancelled = ('cancelled',) if coap_dfile_tcp else ()
    if _advance_901(sender, cmd, ('decision',) + cancelled) == 'cancelled':
        return False
    state = _advance_901(sender, cmd, ('waiting_hmtp', 'waiting_file_port', 'no_space', 'rejected') + cancelled)
    if state == 'waiting_file_port':
        state = _advance_901(sender, cmd, ('waiting_hmtp', 'cancelled'))
    if state != 'waiting_hmtp' or _advance_901(sender, cmd, ('starting_hmtp',) + cancelled) == 'cancelled':
        return False
    port = sender.hmtp_port
    sender.hmtp_started()
    if transfer(port, sender.preview) is not True:
        raise DTCPError('DFile send not complete')
    _write(cmd, sender.files_sent())
    return True


def receive_901(cmd, data, *, authenticated, approve, available_bytes, listen):
    """Receive a fixed-port 901 offer. The provider owns private staging.

    listen(port, preview) must enter only after binding to the authenticated
    peer. Its verified_files() waits for DFile completion, checks the actual
    staged files and returns their metadata. Publish only after this function
    returns a preview. A decline or insufficient space returns None.
    """
    receiver = Receiver(authenticated=authenticated, local_version=901)
    if cmd is data or data is None or not callable(listen):
        raise DTCPError('Separate DMsg channels and DFile listener required')
    _write(cmd, receiver.start())
    _advance_901(receiver, cmd, ('binding',))
    _write(data, receiver.bind_data(data))
    _write(cmd, receiver.receive_preview(data))
    preview = receiver.preview
    if approve(preview) is not True:
        _write(cmd, receiver.reject())
        _advance_901(receiver, cmd, ('rejected',))
        return None
    _write(cmd, receiver.accept(user_approved=True, available_bytes=available_bytes, hmtp_available=True))
    if receiver.state == 'no_space_sent':
        _advance_901(receiver, cmd, ('no_space',))
        return None
    _advance_901(receiver, cmd, ('starting_hmtp',))
    with listen(DEFAULT_HMTP_PORT, preview) as server:
        _write(cmd, receiver.hmtp_started(port=server.port))
        receiver.files_verified(server.verified_files())
        _advance_901(receiver, cmd, ('complete',))
    return preview
