# SPDX-License-Identifier: GPL-3.0-only
"""Bridge authenticated DTCP sessions to local HMTP file callbacks.

No native library or network is loaded here. The adapter must restrict inbound
names to the approved flat list, enforce its byte caps during receipt and stop
the writer before reporting success. Always exit the context on disconnect.
"""

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import unicodedata

from honor_dtcp import (DEFAULT_HMTP_PORT, DTCPError, MAX_FILES, MAX_THUMBNAIL,
                        OfferedFile, Receiver, Sender, media_counts, validated_total)
from photo_preview import jpeg_thumbnail
from received_files import mark_download


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _copy_checked(source, target, info, *, incoming):
    """Create an independent, private inode and check its persisted contents."""
    if not stat.S_ISREG(info.st_mode) or (incoming and info.st_nlink != 1):
        raise DTCPError('Expected a regular file')
    digest = hashlib.sha256()
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as src:
        if _identity(os.fstat(fd)) != _identity(info):
            raise DTCPError('File changed before reading')
        remaining = info.st_size
        with target.open('xb') as dst:
            os.fchmod(dst.fileno(), 0o600)
            while remaining:
                chunk = src.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise DTCPError('Incomplete file')
                digest.update(chunk)
                dst.write(chunk)
                remaining -= len(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        if _identity(os.fstat(fd)) != _identity(info) or _identity(source.lstat()) != _identity(info):
            raise DTCPError('File changed during read')
    with target.open('rb') as saved:
        # Also run the snapshot/preview tests under Xcode's Python 3.9.
        persisted = hashlib.sha256()
        while chunk := saved.read(1024 * 1024):
            persisted.update(chunk)
        if persisted.digest() != digest.digest():
            raise DTCPError('File verification failed')
    return digest.hexdigest()


class _SendBatch:
    def __init__(self, session, snapshots, identities):
        self.session = session
        self._snapshots = snapshots
        self._identities = identities

    def _check(self):
        try:
            for path, expected in zip(self._snapshots, self._identities):
                if _identity(path.lstat()) != expected:
                    raise DTCPError('Outgoing snapshot changed')
        except (OSError, DTCPError):
            self.session.abort()
            raise

    def client_started(self):
        """Return the two parallel arguments for HmtpClient.sendFiles."""
        self.session.hmtp_started()
        self._check()
        return [str(p) for p in self._snapshots], [f.name for f in self.session.preview.files]

    def client_finished(self, *, success):
        if success is not True:
            self.session.abort()
            raise DTCPError('HMTP send failed')
        self._check()
        return self.session.files_sent()


@contextmanager
def send_batch(paths, *, authenticated, user_approved, nearby_version=None):
    """Freeze just the files explicitly selected for this authenticated peer."""
    if authenticated is not True or user_approved is not True:
        raise DTCPError('Authenticated and approved sender required')
    if not 1 <= len(paths) <= MAX_FILES:
        raise DTCPError('Unsupported batch size')
    paths = tuple(map(Path, paths))
    stats = tuple(path.lstat() for path in paths)
    files = [OfferedFile(p.name, st.st_size) for p, st in zip(paths, stats)]
    validated_total(files)
    with tempfile.TemporaryDirectory(prefix='.anDrop-HONOR-send-') as directory:
        snapshots, identities = [], []
        for index, (source, info) in enumerate(zip(paths, stats)):
            target = Path(directory) / str(index)
            _copy_checked(source, target, info, incoming=False)
            target.chmod(0o400)
            snapshots.append(target)
            identities.append(_identity(target.lstat()))
        # The user has approved the whole selection. Read only the first
        # private snapshot, and never send the original photo as a thumbnail.
        thumbnail = None
        if 0 < files[0].size <= 32 * 1024 * 1024 and media_counts(files):
            fd = os.open(snapshots[0], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as frozen:
                if _identity(os.fstat(fd)) != identities[0]:
                    raise DTCPError('Preview snapshot changed')
                data = frozen.read(files[0].size)
                if len(data) != files[0].size or _identity(os.fstat(fd)) != identities[0]:
                    raise DTCPError('Preview snapshot changed')
            thumbnail = jpeg_thumbnail(data, max_side=256, max_bytes=MAX_THUMBNAIL)
            del data
        if nearby_version is None:
            session = Sender(files, authenticated=authenticated, user_approved=user_approved, thumbnail=thumbnail)
        else:
            from huawei_dtcp import Sender as NearbySender
            session = NearbySender(files, authenticated=authenticated, user_approved=user_approved,
                                   thumbnail=thumbnail, local_version=nearby_version)
        try:
            yield _SendBatch(session, snapshots, identities)
        finally:
            session.abort()


def _publish_exclusive(source, destination, name):
    original = Path(name)
    for index in range(10000):
        label = name if not index else f'{original.stem} ({index}){original.suffix}'
        path = destination / label
        try:
            os.link(source, path, follow_symlinks=False)
            return path
        except FileExistsError:
            continue
    raise DTCPError('Too many filename collisions')


class _ReceiveBatch:
    def __init__(self, session, destination, work):
        self.session = session
        self._destination = destination
        self._work = work
        self._incoming = work / 'incoming'
        self._incoming.mkdir(mode=0o700)
        self._identity = self._incoming.stat()
        self._pending = {unicodedata.normalize('NFC', f.name): f.name for f in session.preview.files}
        self._received = False

    @property
    def root(self):
        """Private destination for this server instance, never the final folder."""
        return self._incoming

    def server_started(self, *, port=DEFAULT_HMTP_PORT):
        return self.session.hmtp_started(port=port)

    def rename_file(self, name):
        """Optional HMTP onRenameFile hook. Return only approved flat names."""
        if (self.session.state in ('receiving', 'peer_finished') and not self._received
                and isinstance(name, str) and len(name) <= 1024):
            target = self._pending.pop(unicodedata.normalize('NFC', name), None)
            if target is not None:
                return target
        self.session.abort()
        raise DTCPError('Unapproved or repeated HMTP filename')

    def server_finished(self, *, success):
        """Report a stopped native writer. Publication still needs DfileFinishOk."""
        if (success is not True or self._received
                or self.session.state not in ('receiving', 'peer_finished')):
            self.session.abort()
            raise DTCPError('Invalid HMTP receive result')
        self._received = True

    def _prepare(self, trusted_sha256):
        if not os.path.samestat(self._incoming.lstat(), self._identity):
            raise DTCPError('Incoming directory replaced')
        files = self.session.preview.files
        if trusted_sha256 is not None and set(trusted_sha256) != {item.name for item in files}:
            raise DTCPError('Digest list differs from approved files')
        # macOS may return names in a different Unicode normalization form.
        sources = {}
        with os.scandir(self._incoming) as entries:
            for entry in entries:
                key = unicodedata.normalize('NFC', entry.name)
                if key in sources or len(sources) >= len(files):
                    raise DTCPError('Unexpected incoming file')
                sources[key] = Path(entry.path)
        ready = []
        for index, item in enumerate(files):
            path = sources.get(unicodedata.normalize('NFC', item.name))
            if path is None:
                raise DTCPError('Missing incoming file')
            info = path.lstat()
            if info.st_size != item.size:
                raise DTCPError('Wrong incoming file size')
            # Never publish a file controlled by the native writer. Avoid
            # inheriting its permissions, aliases or extended attributes.
            private = self._work / str(index)
            digest = _copy_checked(path, private, info, incoming=True)
            if trusted_sha256 is not None and trusted_sha256[item.name] != digest:
                raise DTCPError('Incoming content mismatch')
            mark_download(private)
            ready.append((private, item, digest))
        return ready

    def publish(self, *, trusted_sha256=None):
        """After both completions, verify the entire batch before exposing files.

        An optional independent name-to-SHA256 mapping is local input only.
        DTCP previews do not carry hashes. Without it we verify saved bytes
        against the local HMTP output and rely on HMTP for transfer integrity.
        """
        if not self._received or self.session.state != 'peer_finished':
            raise DTCPError('Both HMTP and peer completion are required')
        placed = []
        saved = []
        try:
            ready = self._prepare(trusted_sha256)
            for private, item, digest in ready:
                final = _publish_exclusive(private, self._destination, item.name)
                placed.append((final, private))
                saved.append({'path': str(final), 'bytes': item.size, 'sha256': digest})
            self.session.files_verified([item for _, item, _ in ready])
        except BaseException:
            self.session.abort()
            for final, private in reversed(placed):
                try:
                    if os.path.samestat(final.lstat(), private.lstat()):
                        final.unlink()
                except FileNotFoundError:
                    pass
            raise
        return saved


@contextmanager
def receive_batch(session, destination):
    """Open the native staging area only after confirmation and the server request."""
    if not isinstance(session, Receiver) or session.state != 'starting_hmtp':
        raise DTCPError('Approved HMTP request required')
    try:
        destination = Path(destination).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='.anDrop-HONOR-', dir=destination) as directory:
            yield _ReceiveBatch(session, destination, Path(directory))
    finally:
        session.abort()
