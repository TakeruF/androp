# SPDX-License-Identifier: GPL-3.0-only
"""Experimental single-file sender for explicitly selected Lyra phones."""
import asyncio
from contextlib import contextmanager
import hashlib
import ipaddress
import os
from pathlib import Path
import socket
import stat
import sys

from android_files import safe_name
from file_types import file_mime_type
from lyra_control import Control, ProtocolError
from lyra_session import Session
from lyra_express import Express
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


def build_digest():
    # Use our own executable's content hash.
    path = sys.executable if getattr(sys, 'frozen', False) else __file__
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


async def send_selected(engine, session, target, paths, translate):
    t = translate
    session.update(brand='Xiaomi', kind='phone', peer=target.name)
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

    try:
        if len(paths) != 1:
            raise ProtocolError('file_limit')
        path = Path(paths[0])
        name = safe_name(path.name)
        if name != path.name or not path.is_file():
            raise ProtocolError('file_limit')
        engine.update(session, 'preparing', name=name, count=1)
        with open_source(path) as data:
            digest = await asyncio.to_thread(build_digest)
            app_id = os.environ.get('ANDROP_BUNDLE_ID') or 'local.androp.lyra'
            links = await asyncio.to_thread(interfaces)
            link = next((x for x in links if x.interface == target.interface
                         and ipaddress.IPv4Address(target.host) in x.network), None)
            engine.prune_peers()
            if not link or target.peer_id not in engine.lyra_peers or any(x.address == target.host for x in links):
                raise ProtocolError('expired')
            engine.update(session, 'connecting', total=len(data), count=1, name=name)
            with lan_socket(link.address, socket.SOCK_DGRAM) as sock:
                sock.connect((target.host, target.port))
                channel = Session(Control(sock))
                await channel.negotiate(target.medium, stage)
                await channel.open_service(app_id, digest, stage)
                await Express(channel).send(name.encode(), data, app_id, stage,
                                            file_mime_type(path).encode('ascii'),
                                            lambda n: engine.progress(session, n, len(data)))
            engine.update(session, 'complete', count=1, total=len(data), completed=len(data), files=[])
    except asyncio.CancelledError:
        engine.update(session, 'cancelled')
        raise
    except Exception as error:
        code = str(error) if isinstance(error, ProtocolError) else ''
        if code == 'file_limit':
            detail = t('Choose one regular file.', '请选择单个普通文件。')
        elif code == 'not_accepted':
            detail = t('Phone did not accept the request.', '手机未接受请求。')
        else:
            detail = t('Lyra failed during ', 'Lyra 传输失败，阶段为 ') + phase
        engine.update(session, 'failed', detail=detail)
    finally:
        await engine.reset(session)
