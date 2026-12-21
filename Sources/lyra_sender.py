# SPDX-License-Identifier: GPL-3.0-only
"""File sender for explicitly selected Lyra devices."""
import asyncio
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
import ipaddress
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
from lyra_express import Express, MAX_BATCH_FILES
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


async def send_selected(engine, session, target, paths, translate):
    t = translate
    session.update(brand='Xiaomi', kind=getattr(target, 'kind', 'phone'), peer=target.name)
    if not engine.start_outgoing(session, target.peer_id):
        engine.update(session, 'failed', detail=t('Device busy.', '设备正忙。'))
        return
    phase = 'prepare'

    def stage(step):
        nonlocal phase
        phase = step
        if step == 'invitation':
            engine.update(session, 'waiting')
        elif step == 'confirming':
            engine.update(session, 'confirming')

    count = 0
    try:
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
                total = len(data)
            else:
                batch, total = await asyncio.to_thread(batch_sources, paths)
                name = batch[0].name.decode()
                engine.update(session, 'preparing', name=name, count=count)
            digest = await asyncio.to_thread(build_digest)
            app_id = os.environ.get('ANDROP_BUNDLE_ID') or 'local.androp.lyra'
            links = await asyncio.to_thread(interfaces)
            link = next((x for x in links if x.interface == target.interface
                         and ipaddress.IPv4Address(target.host) in x.network), None)
            engine.prune_peers()
            if not link or target.peer_id not in engine.lyra_peers or any(x.address == target.host for x in links):
                raise ProtocolError('expired')
            engine.update(session, 'connecting', total=total, count=count, name=name)
            with lan_socket(link.address, socket.SOCK_DGRAM) as sock:
                sock.connect((target.host, target.port))
                channel = Session(Control(sock))
                await channel.negotiate(target.medium, stage)
                await channel.open_service(app_id, digest, stage)
                express = Express(channel)

                def progress(n):
                    engine.progress(session, n, total)

                if count == 1:
                    await express.send(name.encode(), data, app_id, stage,
                                       file_mime_type(path).encode('ascii'), progress)
                else:
                    await express.send_batch(batch, app_id, stage, progress)
            engine.update(session, 'complete', count=count, total=total, completed=total, files=[])
    except asyncio.CancelledError:
        engine.update(session, 'cancelled')
        raise
    except Exception as error:
        code = str(error) if isinstance(error, ProtocolError) else ''
        if code == 'file_limit' and count == 1:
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
