# SPDX-License-Identifier: GPL-3.0-only
"""File sender for explicitly selected Lyra devices."""
import asyncio
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import errno
import hashlib
import os
from pathlib import Path
import socket
import stat
import sys
import unicodedata

from android_files import safe_name
from file_types import file_mime_type
from lyra_control import Control, ProtocolError
from lyra_session import Session
from lyra_account_sender import LinkLost, account_channel
from lyra_express import Express, MAX_BATCH_FILES
from lyra_routes import find_link
from network_routes import interfaces, lan_socket


class FileSource:
    def __init__(self, stream):
        self.stream = stream
        self.info = os.fstat(stream.fileno())
        if not stat.S_ISREG(self.info.st_mode):
            raise ProtocolError('file_limit')

    def __len__(self):
        return self.info.st_size

    def read_block(self, pos):
        size = min(262144, len(self) - pos)
        data = self.stream.read(size)
        info = os.fstat(self.stream.fileno())
        if (len(data) != size or info.st_size != len(self)
                or info.st_mtime_ns != self.info.st_mtime_ns):
            raise ProtocolError('changed')
        return data


@contextmanager
def open_source(path):
    with open(path, 'rb', opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
        yield FileSource(stream)


def file_snapshot(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True, repr=False)
class BatchFile:
    path: Path
    name: bytes
    mime: bytes
    info: os.stat_result

    @property
    def size(self):
        return self.info.st_size

    @contextmanager
    def open(self):
        expected = file_snapshot(self.info)
        with open_source(self.path) as source:
            if file_snapshot(source.info) != expected:
                raise ProtocolError('changed')
            yield source
            if (file_snapshot(os.fstat(source.stream.fileno())) != expected
                    or file_snapshot(self.path.lstat()) != expected):
                raise ProtocolError('changed')


def batch_sources(paths):
    names = set()
    files = []
    total = 0
    for path in map(Path, paths):
        name = path.name
        key = unicodedata.normalize('NFC', name).casefold()
        try:
            valid = name == safe_name(name)
            info = path.lstat()
        except (OSError, ValueError) as error:
            raise ProtocolError('file_limit') from error
        if (not valid or name != name.strip() or name.startswith('.') or not name.isprintable()
                or key in names or not stat.S_ISREG(info.st_mode) or info.st_size < 0):
            raise ProtocolError('file_limit')
        names.add(key)
        total += info.st_size
        if total > sys.maxsize:
            raise ProtocolError('file_limit')
        files.append(BatchFile(path, name.encode(), file_mime_type(path).encode('ascii'), info))
    return files, total


def build_digest():
    # Use our own executable's content hash.
    path = sys.executable if getattr(sys, 'frozen', False) else __file__
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


def route_failure(error):
    # A refusal, reset or closed connection could be an active rejection.
    return isinstance(error, TimeoutError) or error.errno in (
        errno.ETIMEDOUT, errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EHOSTDOWN)


async def send_selected(engine, session, target, paths, translate):
    t = translate
    session.update(brand='Xiaomi', kind=getattr(target, 'kind', 'phone'), peer=target.name)
    group = getattr(target, 'lyra_group', '')
    if group:
        session['lyra_group'] = group
    if not engine.start_outgoing(session, target.peer_id):
        engine.update(session, 'failed', detail=t('Device busy.', '设备正忙。'))
        return
    phase = 'prepare'
    scan = engine.lyra_task
    selected = route = engine.lyra_peers.get(target.peer_id)
    before_invitation = True
    binding = getattr(engine, 'xiaomi_binding', None)
    label = getattr(engine, 'xiaomi_name', None)
    linked = bool(binding and binding.active is True)
    phone_links = getattr(engine, 'phone_links', None)
    if linked:
        generation = binding.generation
        session['xiaomi_account'] = True

    def check_binding():
        if linked and (binding is not engine.xiaomi_binding or not binding.active
                       or generation != binding.generation):
            raise asyncio.CancelledError

    def check_active(links=None):
        check_binding()
        if session.get('cancel_requested') or asyncio.current_task().cancelling():
            raise asyncio.CancelledError
        if not engine.scan_enabled or not engine.discovering or scan is not engine.lyra_task:
            raise ProtocolError('expired')
        if group:
            if scan is None or scan.done() or engine.outgoing.get(session['id']) is not session:
                raise ProtocolError('expired')
            # Don't apply an old interface snapshot to a replacement observation.
            for original in (selected, route):
                current = engine.lyra_peers.get(original.candidate.peer_id)
                if not current or current.lifetime is not original.lifetime:
                    raise ProtocolError('expired')
        engine.prune_peers(links=links)
        if (target.peer_id not in engine.lyra_peers
                or (group and route.candidate.peer_id not in engine.lyra_peers)):
            raise ProtocolError('expired')

    def stage(step):
        nonlocal phase, before_invitation
        phase = step
        # Both Express send paths signal invitation before the first write.
        # Latch shut even for an unrecognised later phase or a partial write.
        check_binding()
        if step not in ('lyra_negotiate', 'lyra_key_agree', 'lyra_service', 'sync', 'negotiate', 'key_agreement', 'key_derived',
                        'encrypted_service', 'service_accepted', 'express'):
            before_invitation = False
        if step == 'invitation':
            check_active()
            engine.update(session, 'waiting')
        elif step == 'confirming':
            engine.update(session, 'confirming')

    count = 0
    try:
        if linked and not label:
            # A temporarily unavailable account name must not select guest mode.
            raise ProtocolError('account_unavailable')
        count = len(paths)
        if not 1 <= count <= MAX_BATCH_FILES:
            raise ProtocolError('file_limit')
        with ExitStack() as sources:
            if count == 1:
                path = Path(paths[0])
                name = safe_name(path.name)
                if name != path.name or not path.is_file():
                    raise ProtocolError('file_limit')
                engine.update(session, 'preparing', name=name, count=1)
                data = sources.enter_context(open_source(path))
                mime = file_mime_type(path).encode('ascii')
                total = len(data)
            else:
                batch, total = await asyncio.to_thread(batch_sources, paths)
                name = batch[0].name.decode()
                engine.update(session, 'preparing', name=name, count=count)
            digest = None if linked else await asyncio.to_thread(build_digest)
            app_id = os.environ.get('ANDROP_BUNDLE_ID') or 'local.androp.lyra'

            def progress(n):
                check_binding()
                engine.progress(session, n, total)

            async def transfer(express, application):
                if count == 1:
                    await express.send(name.encode(), data, application, stage, mime, progress)
                else:
                    await express.send_batch(batch, application, stage, progress)

            candidate = target
            for attempt in range(2):
                links = await asyncio.to_thread(interfaces)
                check_active(links)
                link = find_link(candidate, links, selected.lifetime.link if group else None)
                # A phone that hides from strangers is never sent to as a guest.
                hidden = getattr(candidate, 'account_only', False)
                if not link or hidden and not linked:
                    raise ProtocolError('expired')
                phase = 'connecting'
                if not attempt:
                    engine.update(session, 'connecting', total=total, count=count, name=name)
                if linked:
                    control = None
                    kept = await phone_links.ready(candidate) if phone_links else None
                    if kept:
                        try:
                            async with account_channel(kept.control, binding, label, candidate,
                                                       stage, check_binding, link=kept) as express:
                                await transfer(express, None)
                            break
                        except LinkLost:
                            kept.drop()
                            check_active()
                            phase = 'connecting'
                    try:
                        with lan_socket(link.address, socket.SOCK_DGRAM) as sock:
                            check_active()
                            sock.connect((candidate.host, candidate.port))
                            control = Control(sock)
                            async with account_channel(control, binding, label, candidate,
                                                       stage, check_binding) as express:
                                await transfer(express, None)
                        break
                    except OSError as error:
                        # Preserve only the initial no-response case. Once the
                        # peer has answered, even a timeout is terminal.
                        if (hidden or control is None or control.received_packet or phase != 'connecting'
                                or not before_invitation or not route_failure(error)):
                            raise
                        check_active()
                        # Keep the binding guard so unlinking cancels this send.
                        engine.update(session, 'connecting', xiaomi_guest_fallback=True,
                                      phase='xiaomi_guest_fallback')
                        digest = await asyncio.to_thread(build_digest)
                # Always open a new guest transport, pinned to this observation.
                with lan_socket(link.address, socket.SOCK_DGRAM) as sock:
                    check_active()
                    try:
                        sock.connect((candidate.host, candidate.port))
                        channel = Session(Control(sock))
                        await channel.negotiate(candidate.medium, stage)
                        await channel.open_service(app_id, digest, stage)
                        await transfer(Express(channel), app_id)
                        break
                    except OSError as error:
                        if linked or attempt or not group or not before_invitation or not route_failure(error):
                            raise
                # Express has unwound its lanes and the UDP socket is closed.
                check_active()
                route = engine.lyra_alternative(selected)
                if route is None:
                    raise ProtocolError('unreachable')
                candidate = route.candidate
            engine.update(session, 'complete', count=count, total=total, completed=total, files=[])
            if group:
                engine.lyra_completed(route)
    except asyncio.CancelledError:
        engine.update(session, 'cancelled')
        raise
    except Exception as error:
        code = str(error) if isinstance(error, ProtocolError) else ''
        if code == 'account_channel_status':
            status = error.status
            detail = t(f'The device was verified, but its file channel returned error {status}. No invitation was sent.',
                       f'设备已通过验证，但文件通道返回错误（错误码 {status}）。未发出文件邀请。')
            engine.update(session, 'failed', detail=detail, phase='lyra_file_channel')
            return
        if code == 'account_unavailable':
            detail = t('Xiaomi account sharing is unavailable. No invitation was sent.',
                       '小米账号互传暂不可用。未发出文件邀请。')
        elif code == 'file_limit' and count == 1:
            detail = t('Choose one regular file.', '请选择单个普通文件。')
        elif code == 'file_limit':
            detail = t('Choose up to 256 regular files with distinct names.', '请选择最多 256 个名称不同的普通文件。')
        elif code == 'not_accepted':
            if getattr(target, 'kind', 'phone') == 'tablet':
                detail = t('Tablet did not accept the request.', '平板未接受请求。')
            else:
                detail = t('Phone did not accept the request.', '手机未接受请求。')
        else:
            detail = t('Lyra failed during ', 'Lyra 传输失败，阶段为 ') + phase
        engine.update(session, 'failed', detail=detail)
    finally:
        await engine.reset(session)
