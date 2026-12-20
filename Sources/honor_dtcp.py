# SPDX-License-Identifier: GPL-3.0-only
"""HONOR DTCP 700 file previews and control commands for offline interop tests.

Only use on authenticated, peer-bound DTCP:Cmd and DTCP:Data streams. Neither
session IDs nor discovery authenticate a sender. No socket, file or HMTP I/O.
See scripts/research/honor-dtcp.md for scope and source references.
"""

import secrets
import struct

from dtcp_preview import (DTCPError, MAX_FILES, MAX_PREVIEW, MAX_THUMBNAIL,
                          OfferedFile, Preview, Reader, encode_file_share, encode_utf,
                          media_counts, read_file_share, validated_total)


DEFAULT_HMTP_PORT = 63127  # HmtpServer.SERVER_PORT_DEFAULT
_PORT_PREFIX = b'commonCmd#dfilePort:'


def _valid_port(port):
    # Limit this experimental path to dynamic/private ports on the already
    # authenticated command peer. No peer-supplied host or arbitrary service.
    return type(port) is int and 49152 <= port <= 65535


def read_preview(stream):
    """DTCP 700 starts with the total size and the file-share type."""
    reader = Reader(stream, MAX_PREVIEW)
    total = reader.int64()
    if total < 0 or reader.int32() != 6:
        raise DTCPError('Unsupported share')
    return read_file_share(reader, has_counts=True, expected_total=total)


def encode_preview(files, *, thumbnail=None):
    body = encode_file_share(files, has_counts=True, thumbnail=thumbnail)
    if len(body) + 12 > MAX_PREVIEW:
        raise DTCPError('Oversize DTCP offer')
    return struct.pack('>qi', sum(f.size for f in files), 6) + body


_VERSION = b'Huawei.DTCP.Version:700\n'
_TERMINAL = {'failed', 'rejected', 'cancelled', 'no_space', 'complete', 'sent', 'ended'}
_ACKS = {
    ('reject_sent', b'rejectOK\n'): 'rejected',
    ('no_space_sent', b'spaceOK\n'): 'no_space',
    ('cancel_sent', b'cancelOK\n'): 'cancelled',
    ('peer_cancel', b'cancelACK\n'): 'cancelled',
}


class _Session:
    """Callers authenticate both streams, serialize events and enforce deadlines."""

    def __init__(self, *, authenticated):
        if authenticated is not True:
            raise DTCPError('Authenticated transport required')
        self._state = 'new'
        self._preview = None

    @property
    def state(self):
        return self._state

    @property
    def preview(self):
        return self._preview

    def _fail(self):
        self._state = 'failed'
        raise DTCPError('Unexpected DTCP message or state')

    def _require(self, *states):
        if self._state in _TERMINAL:
            raise DTCPError('Closed session')
        if self._state not in states:
            self._fail()

    def abort(self):
        """Invalidate an interrupted transfer. No completion message is sent."""
        if self._state not in _TERMINAL:
            self._state = 'failed'


class Sender(_Session):
    """One DTCP 700 file batch. Only bind_data and send_preview return Data bytes."""

    def __init__(self, files, *, authenticated, user_approved, thumbnail=None, _encode_preview=None):
        super().__init__(authenticated=authenticated)
        if user_approved is not True:
            raise DTCPError('Explicit consent required')
        files = tuple(files)
        encoder = encode_preview if _encode_preview is None else _encode_preview
        self._offer = encoder(files, thumbnail=thumbnail)
        self._preview = Preview(sum(item.size for item in files), files)
        self._announced_port = None

    @property
    def hmtp_port(self):
        """Client destination on the command peer, only after startup success."""
        if self._state != 'starting_hmtp':
            raise DTCPError('HMTP server not ready')
        return self._announced_port or DEFAULT_HMTP_PORT

    def command(self, line):
        if self._state in _TERMINAL:
            raise DTCPError('Closed session')
        if not isinstance(line, bytes) or not line.endswith(b'\n') or len(line) > 128:
            self._fail()
        if self._state == 'new':
            if line != _VERSION:
                self._fail()
            self._state = 'session_id'
            return _VERSION
        if self._state == 'session_id':
            try:
                number = int(line[:-1])
            except ValueError:
                self._fail()
            if not -(2**31) <= number < 2**31 or line != str(number).encode('ascii') + b'\n':
                self._fail()
            self._id = str(number)
            self._state = 'binding'
            return b''
        if line == b'cancel\n':
            self._state = 'cancelled'
            return b'cancelOK\n'
        if line == b'cancelOK\n':
            self._require('cancel_sent')
            self._state = 'cancelled'
            return b'cancelACK\n'
        if line == b'previewOK\n':
            self._require('preview_sent')
            self._state = 'decision'
            return b''
        if line == b'reject\n':
            self._require('decision')
            self._state = 'rejected'
            return b'rejectOK\n'
        if line == b'notEnoughSpace\n':
            self._require('decision')
            self._state = 'no_space'
            return b'spaceOK\n'
        if line == b'confirm\n':
            self._require('decision')
            self._state = 'waiting_hmtp'
            return b'dfileCreateSocketServerReq\n'
        if line.startswith(_PORT_PREFIX):
            self._require('waiting_hmtp')
            value = line[len(_PORT_PREFIX):-1]
            if self._announced_port is not None or len(value) != 5 or not value.isdigit():
                self._fail()
            port = int(value)
            if not _valid_port(port):
                self._fail()
            self._announced_port = port
            return b''
        if line == b'DfileStartServerOk\n':
            self._require('waiting_hmtp')
            self._state = 'starting_hmtp'
            return b''
        self._fail()

    def bind_data(self):
        self._require('binding')
        self._state = 'profile'
        return encode_utf(self._id)

    def send_preview(self, stream):
        self._require('profile')
        self._state = 'failed'
        reader = Reader(stream, MAX_PREVIEW)
        reader.take(reader.int32())  # discard receiver profile image, if present
        self._state = 'preview_sent'
        return self._offer

    def cancel(self):
        self._require('binding', 'profile', 'preview_sent', 'decision',
                      'waiting_hmtp', 'starting_hmtp', 'sending')
        self._state = 'cancel_sent'
        return b'cancel\n'

    def hmtp_started(self):
        self._require('starting_hmtp')
        self._state = 'sending'

    def files_sent(self):
        """Local HMTP success. The peer has not acknowledged durable storage."""
        self._require('sending')
        self._state = 'sent'
        return b'DfileFinishOk\n'


class Receiver(_Session):
    """One DTCP 700 transfer. Only bind_data returns Data bytes."""

    def __init__(self, *, authenticated):
        super().__init__(authenticated=authenticated)
        self._id = str(secrets.randbits(32) - 2**31).encode('ascii')

    def start(self):
        self._require('new')
        self._state = 'version'
        return _VERSION

    def command(self, line):
        """Consume exactly one LF-terminated command. No implicit decisions."""
        if self._state in _TERMINAL:
            raise DTCPError('Closed session')
        if not isinstance(line, bytes) or len(line) > 128 or self._state == 'new':
            self._fail()
        if self._state == 'version':
            if line != _VERSION:
                self._fail()
            self._state = 'binding'
            return self._id + b'\n'
        if line == b'KeepAlive\n':
            return b'KeepAliveACK\n'
        if line == b'KeepConnect\n':
            self._require('binding', 'preview')
            return b''
        if line == b'EndConnect\n':
            self._state = 'ended'
            return b''
        if line == b'cancel\n':
            self._state = 'peer_cancel'
            return b'cancelOK\n'
        end = _ACKS.get((self._state, line))
        if end:
            self._state = end
            return b''
        if line == b'dfileCreateSocketServerReq\n':
            self._require('confirmed')
            self._state = 'starting_hmtp'
            return b''
        if line == b'DfileFinishOk\n':
            self._require('receiving', 'verified')
            self._state = 'complete' if self._state == 'verified' else 'peer_finished'
            return b''
        self._fail()

    def bind_data(self, stream):
        """Read the receiver ID echoed via writeUTF. No profile picture."""
        self._require('binding')
        self._state = 'failed'
        if Reader(stream, 13).utf() != self._id.decode('ascii'):
            raise DTCPError('Mismatched DTCP session')
        self._state = 'preview'
        return struct.pack('>i', 0)

    def receive_preview(self, stream):
        self._require('preview')
        self._state = 'failed'
        self._preview = read_preview(stream)
        self._state = 'decision'
        return b'previewOK\n'

    def reject(self):
        self._require('decision')
        self._state = 'reject_sent'
        return b'reject\n'

    def accept(self, *, user_approved, available_bytes, hmtp_available):
        self._require('decision')
        if user_approved is not True or hmtp_available is not True:
            raise DTCPError('User consent and a working HMTP receiver required')
        if type(available_bytes) is not int or available_bytes < 0:
            raise DTCPError('Available storage unknown')
        if available_bytes < self._preview.total_size:
            self._state = 'no_space_sent'
            return b'notEnoughSpace\n'
        self._state = 'confirmed'
        return b'confirm\n'

    def cancel(self):
        self._require('confirmed', 'starting_hmtp', 'receiving', 'verified')
        self._state = 'cancel_sent'
        return b'cancel\n'

    def hmtp_started(self, *, port=DEFAULT_HMTP_PORT):
        """Return Cmd stream bytes after successful binding to the given port.

        Non-default ports add one line understood by SendSession.g2/b2.
        Pass each complete line separately to Sender.command.
        """
        self._require('starting_hmtp')
        if not _valid_port(port):
            self._fail()
        notice = b'' if port == DEFAULT_HMTP_PORT else _PORT_PREFIX + str(port).encode('ascii') + b'\n'
        self._state = 'receiving'
        return notice + b'DfileStartServerOk\n'

    def files_verified(self, actual_files):
        """Local HMTP success with independently checked, saved file metadata."""
        self._require('receiving', 'peer_finished')
        expected = self._preview.files
        if len(actual_files) != len(expected) or set(actual_files) != set(expected):
            self._fail()
        self._state = 'complete' if self._state == 'peer_finished' else 'verified'
