# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""In-process replay at the MiShare Packet API boundary for fixed synthetic files.

No native packet serialization or connection is inferred. The two roles model
an already established channel. Never pass a real download directory to a test.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from enum import Enum
import hashlib
import os
from pathlib import Path
import tempfile
import time
from typing import Iterable

import xiaomi_fixture as fixture
from mishare_route import WLAN, mac_channels


class Peer(Enum):
    MAC = "Mac"
    PHONE = "Xiaomi"

    def other(self):
        return Peer.PHONE if self is Peer.MAC else Peer.MAC


@dataclass(frozen=True)
class FilePacket:
    """Packet type 2 at the application boundary, not a new on-wire envelope."""

    tag: str
    filename: str
    chunks: Iterable[bytes]


class TransferError(ValueError):
    pass


class Disconnected(TransferError):
    def __init__(self, received):
        super().__init__("channel disconnected")
        self.received = received


class Transfer:
    """Strict, single-offer test policy with no automatic acceptance."""

    def __init__(self, sender: Peer, directory: Path, sample: fixture.Sample = fixture.SMALL):
        if sample not in (fixture.SMALL, fixture.LARGE, fixture.RETRY, fixture.FOLDER):
            raise ValueError("unknown laboratory fixture")
        self.sample = sample
        self.sender = sender
        self.receiver = sender.other()
        self.destination = directory / sample.filename
        self.state = "ready"
        self._partial: Path | None = None
        self._cancel_ack = None

    def _discard(self):
        if self._partial is not None:
            self._partial.unlink(missing_ok=True)
            self._partial = None

    def close(self):
        self._discard()
        if self.state not in ("complete", "rejected", "cancelled", "failed"):
            self.state = "closed"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _fail(self, message):
        self._discard()
        self.state = "failed"
        raise TransferError(message)

    def _require_open(self):
        if self.state in ("complete", "rejected", "cancelled", "failed", "closed"):
            raise TransferError("transfer already ended")

    def _publish(self):
        # Both the completion request and local verification are mandatory.
        if self._partial is None:
            self._fail("missing staged file")
        try:
            os.link(self._partial, self.destination)
        except OSError:
            self._fail("could not publish fixture")
        self._discard()
        self.state = "saved"

    def control(self, origin: Peer, frame: bytes):
        """Type 1. Accept only the control vectors belonging to this request."""
        self._require_open()
        if not isinstance(origin, Peer):
            self._fail("unrecognized sender")
        if self.state == "ready" and origin is self.sender and frame == self.sample.offer:
            self.state = "offered"
            return
        if self.state == "offered" and origin is self.receiver:
            if frame == self.sample.reject:
                self.state = "rejected"
                return
            if frame == self.sample.accept:
                self.state = "accepted"
                return
        cancellable = ("offered", "accepted", "receiving", "waiting_storage", "verified")
        if self.state in cancellable and frame in self.sample.cancel:
            self._discard()
            self._cancel_ack = (origin.other(), self.sample.cancelled[self.sample.cancel.index(frame)])
            self.state = "cancelling"
            return
        if self.state == "cancelling" and (origin, frame) == self._cancel_ack:
            self.state = "cancelled"
            return
        if origin is self.sender and frame == self.sample.complete:
            if self.state == "receiving":
                self.state = "waiting_storage"
                return
            if self.state == "verified":
                self._publish()
                return
        if self.state == "saved" and origin is self.receiver and frame == self.sample.done:
            self.state = "complete"
            return
        self._fail("unexpected control frame or sender")

    def receive_file(self, origin: Peer, packet: FilePacket):
        self._require_open()
        if self.state != "accepted" or origin is not self.sender:
            self._fail("file without matching approval")
        if packet.tag != self.sample.file_id or packet.filename != self.sample.filename:
            self._fail("file does not match the offer")
        self.state = "receiving"
        digest = hashlib.sha256()
        size = 0
        try:
            with tempfile.NamedTemporaryFile(dir=self.destination.parent, delete=False) as out:
                self._partial = Path(out.name)
                for chunk in packet.chunks:
                    if self.state not in ("receiving", "waiting_storage"):
                        return
                    if not isinstance(chunk, bytes) or not chunk:
                        self._fail("invalid data chunk")
                    size += len(chunk)
                    if size > self.sample.size:
                        self._fail("oversized data")
                    out.write(chunk)
                    digest.update(chunk)
                if self.state not in ("receiving", "waiting_storage"):
                    return
                if size != self.sample.size or digest.hexdigest() != self.sample.sha256:
                    self._fail("size or hash mismatch")
                out.flush()
                os.fsync(out.fileno())
        except ConnectionError as error:
            self._discard()
            self.state = "failed"
            raise Disconnected(size) from error
        except OSError:
            self._fail("stream or storage error")
        if self.state == "waiting_storage":
            self._publish()
        else:
            self.state = "verified"


def _check_advertisements(sender: Peer):
    observation = fixture.advertisements().compare()
    if observation.relation != "same_id" or observation.ble_candidate_medium is None:
        raise TransferError("synthetic discovery pair unavailable")
    if sender is Peer.PHONE and mac_channels(fixture.MACBOOK, observation.ble_candidate_medium) != (WLAN,):
        raise TransferError("unexpected route")


def replay(sender: Peer) -> str:
    """Simulate successful user consent and transfer between the two roles."""
    _check_advertisements(sender)
    with tempfile.TemporaryDirectory(prefix="androp-fixture-") as folder:
        with Transfer(sender, Path(folder)) as session:
            session.control(sender, fixture.OFFER)
            session.control(session.receiver, fixture.ACCEPT)
            data = fixture.CONTENT
            session.receive_file(sender, FilePacket(fixture.FILE, fixture.NAME, (data[:5], data[5:])))
            session.control(sender, fixture.COMPLETE)
            if session.destination.read_bytes() != data:
                raise TransferError("saved data mismatch")
            session.control(session.receiver, fixture.DONE)
            return session.state


BLOCK_SIZE = 64 * 1024
DISCONNECT_AFTER = 32 * 1024 * 1024


def _large_stream(*, interrupt=False, paced=False):
    # Distinct offsets also catch a repeated/reordered chunk of the right size.
    pattern = hashlib.shake_256(b"anDrop synthetic 100 MiB").digest(BLOCK_SIZE - 8)
    pauses = {25: .35, 50: 1.25, 75: .65}
    for offset in range(0, fixture.LARGE_SIZE, BLOCK_SIZE):
        if interrupt and offset == DISCONNECT_AFTER:
            raise ConnectionResetError("synthetic link lost")
        if paced:
            time.sleep(BLOCK_SIZE / (4 << 20) + pauses.pop(offset >> 20, 0))
        yield offset.to_bytes(8, "big") + pattern
    if paced and pauses:
        raise TransferError("short paced stream")


def _check_saved(path: Path, sample: fixture.Sample):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(BLOCK_SIZE), b""):
            digest.update(block)
        if stream.tell() != sample.size or digest.hexdigest() != sample.sha256:
            raise TransferError("saved data mismatch")


def large_retry(sender: Peer, *, paced=False) -> str:
    """Break the first stream at 32 MiB. A separately approved request restarts at zero."""
    _check_advertisements(sender)
    with tempfile.TemporaryDirectory(prefix="androp-large-") as folder:
        directory = Path(folder)
        first = fixture.LARGE
        with Transfer(sender, directory, first) as session:
            session.control(sender, first.offer)
            session.control(session.receiver, first.accept)
            try:
                session.receive_file(sender, FilePacket(first.file_id, first.filename,
                                                        _large_stream(interrupt=True)))
            except Disconnected as error:
                if error.received != DISCONNECT_AFTER:
                    raise
            else:
                raise TransferError("expected an interrupted transfer")
            if session.state != "failed" or any(directory.iterdir()):
                raise TransferError("partial file after disconnection")

        retry = fixture.RETRY
        with Transfer(sender, directory, retry) as session:
            session.control(sender, retry.offer)
            session.control(session.receiver, retry.accept)
            session.receive_file(sender, FilePacket(retry.file_id, retry.filename, _large_stream(paced=paced)))
            session.control(sender, retry.complete)
            _check_saved(session.destination, retry)
            if list(directory.iterdir()) != [session.destination]:
                raise TransferError("unexpected file after retry")
            session.control(session.receiver, retry.done)
            return session.state


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--large-retry", action="store_true",
                        help="Also stage a 100 MiB file in each direction after a 32 MiB disconnect")
    parser.add_argument("--paced", action="store_true", help="Retry at up to 4 MiB/s with three stalls")
    args = parser.parse_args()
    print("Offline packet fixture", fixture.fingerprint())
    for source in Peer:
        print(source.value, "->", source.other().value, replay(source))
        if args.large_retry or args.paced:
            start = time.monotonic()
            result = large_retry(source, paced=args.paced)
            print("32 MiB dropped, staging cleared, new request, 100 MiB verified", result,
                  f"({time.monotonic() - start:.1f} s)", flush=True)
