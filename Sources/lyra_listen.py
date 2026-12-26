# SPDX-License-Identifier: GPL-3.0-only
"""Guest and authenticated Bonjour registration and incoming Lyra transfer."""
import asyncio
import base64
from contextlib import contextmanager
import ctypes
import shutil
import ipaddress
from pathlib import Path
import socket
import tempfile
import uuid

from android_files import _publish
from lyra_control import ProtocolError, Control, HEADER, CONVERSATION, PUSH, fields, unpack
from lyra_discovery import LAN_RANGES
from lyra_incoming_batch import IncomingBatch
from lyra_receiver import Inbox, MACBOOK_TYPE, Receiver
from lyra_session import require
from network_routes import interfaces, lan_socket


def linked(engine):
    binding = getattr(engine, 'xiaomi_binding', None)
    return binding if binding and binding.active and engine.xiaomi_name else None


def allowed(engine):
    return bool((engine.lyra_name and not engine.trusted_only) or linked(engine))


def link_label(engine):
    """The Mac's name in Lyra device records, at most 15 whole UTF-8 bytes."""
    return engine.xiaomi_name.encode()[:15].decode('utf-8', 'ignore').rstrip().encode()


async def same_account(control, binding):
    """Which protocol the caller speaks. These fields are a claim, not a proof."""
    from lyra_account_codec import fields as decode
    first = await control.read()
    family, physical = unpack(first)
    require(family == 9 and physical.get(2) == 1, 'sync_request')
    device = decode(decode(physical[3], repeated=(6,))[2])
    control.buffer[:0] = first
    return (device.get(3) == 1
            and device.get(4) == binding.account().account_id[:4].encode())


async def supervise(engine, emit, t):
    while True:
        if allowed(engine) and not engine.busy:
            engine.lyra_listener = asyncio.create_task(listen(engine, emit, t))
            try:
                await asyncio.gather(engine.lyra_listener, return_exceptions=True)
            finally:
                engine.lyra_listener = None
        await asyncio.sleep(1)


def advertisement(ident, port, name, *, linked_pc=False, public_sharing=True):
    share_flag = 0x80 if public_sharing else 0
    data = (bytes([0, 0, 21 if linked_pc else MACBOOK_TYPE]) + ident + bytes([1, 1, share_flag, 2, len(name)]) + name
            + bytes([10, 3, 1]) + port.to_bytes(2, 'big'))
    rows = [b'AppData=' + base64.b64encode(data), b'MediumType=128', b'CH=0']
    if linked_pc:
        # Only publish our own service. No account ID, token or certificate.
        from lyra_account_session import _APP, _OWN
        rows.extend((b'anDropApp=' + _APP, b'anDropOS=Darwin', b'anDropSvc=' + _OWN))
    return b''.join(bytes([len(row)]) + row for row in rows)


@contextmanager
def announce(link, ident, port, name, *, linked_pc=False, public_sharing=True):
    dns = ctypes.CDLL(None)
    ref = ctypes.c_void_p()
    txt = advertisement(ident, port, name, linked_pc=linked_pc, public_sharing=public_sharing)
    register = dns.DNSServiceRegister
    register.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32, ctypes.c_uint32,
                         *([ctypes.c_char_p]*4), ctypes.c_uint16, ctypes.c_uint16,
                         ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p]
    code = register(ctypes.byref(ref), 0, socket.if_nametoindex(link.interface),
                    ident.hex().upper().encode(), b'_lyra-mdns._udp', b'local.', None,
                    socket.htons(port), len(txt), txt, None, None)
    require(code == 0 and ref.value, 'registration')
    try:
        yield
    finally:
        dns.DNSServiceRefDeallocate(ref)


def eligible(link, peer, packet):
    ip = ipaddress.IPv4Address(peer[0])
    if (ip not in link.network or ip in (link.network.network_address, link.network.broadcast_address)
            or peer[0] == link.address or peer[1] < 1024 or len(packet) < HEADER.size):
        return False
    conv, cmd, frag, _, _, seq, una, size = HEADER.unpack_from(packet)
    return ((conv, cmd, frag, seq, una) == (CONVERSATION, PUSH, 0, 0, 0)
            and 4 <= size <= 1400 and HEADER.size+size <= len(packet)
            and packet[HEADER.size:HEADER.size+2] == b'\x09\x04')


def sync_device_type(packet):
    """Read the optional display hint from the first sync frame already received."""
    if len(packet) < HEADER.size + 4:
        return None
    *_, size = HEADER.unpack_from(packet)
    payload = packet[HEADER.size:HEADER.size + size]
    length = int.from_bytes(payload[2:4], 'big')
    try:
        family, physical = unpack(payload[:length])
        if family == 9 and physical.get(2) == 1:
            info = fields(physical.get(3))
            return fields(info.get(2)).get(5)
    except ProtocolError:
        pass
    return None


async def disk_call(func, *args):
    # Do not close/unlink a staging file until its worker has stopped.
    job = asyncio.create_task(asyncio.to_thread(func, *args))
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        await job
        raise


def publish(tmp, name, digest, folder, saved):
    tmp.flush()
    _publish(tmp.name, name, tmp.tell(), digest, folder, saved)


async def receive(engine, emit, t, open_service, enabled, *, device_type=None):
    """Take one share, from its opened service up to the saved files."""
    active = tmp = batch = account = None
    saved = []
    phase = 'sync'
    destination = engine.destination

    def stage(step):
        nonlocal phase
        phase = step

    def check_destination():
        require(account is None or account.valid(engine), 'account_unavailable')
        require(enabled() and engine.session is active and destination == engine.destination, 'disabled')

    async def approve(name, size, *, count=1):
        nonlocal active, tmp
        require(enabled() and not engine.busy, 'busy')
        if account:
            require(account.valid(engine), 'account_unavailable')
            if account.kind == 1:
                kind, peer_label = 'phone', t('Xiaomi phone (same account)', '小米手机（同一账号）')
            else:
                kind, peer_label = 'tablet', t('Xiaomi tablet (same account)', '小米平板（同一账号）')
        elif device_type == 1:
            kind, peer_label = 'phone', t('Xiaomi phone (unverified)', '小米手机（未经验证）')
        elif device_type == 2:
            kind, peer_label = 'tablet', t('Xiaomi tablet (unverified)', '小米平板（未经验证）')
        else:
            kind, peer_label = 'unknown', t('Xiaomi device (unverified)', '小米设备（未经验证）')
        active = dict(id=uuid.uuid4().hex, direction='receive', protocol='lyra', central='',
                      peer=peer_label, brand='Xiaomi', kind=kind, count=count,
                      task=asyncio.current_task())
        engine.session = active
        engine.read_state()
        metadata = dict(fileName=name, totalSize=size)
        if count > 1:
            metadata['fileCount'] = count
        options = dict(account=account) if account else {}
        if batch and batch.offered_files:
            options['validated_files'] = batch.offered_files
        if batch and batch.thumbnail:
            from photo_preview import clean_thumbnail
            options['thumbnail'] = lambda: clean_thumbnail(batch.thumbnail)
        if not await engine.approve_receive(active, metadata, **options):
            return False
        require(shutil.disk_usage(folder).free >= size + 16*1024**2, 'disk_space')
        if count == 1:
            tmp = tempfile.NamedTemporaryFile(dir=folder, prefix='.anDrop-')
        return True

    async def save(name, block, digest):
        check_destination()
        if block is not None:
            await disk_call(tmp.write, block)
        else:
            engine.update(active, 'confirming')
            await disk_call(publish, tmp, name, digest, folder, saved)

    def complete():
        engine.complete_received_files(active, saved, len(saved), sum(item['bytes'] for item in saved))

    try:
        folder = Path(destination).resolve(strict=True)
        opened = await open_service(stage)
        if opened is None:
            return
        session, account = opened
        batch = IncomingBatch(folder, approve, check_destination,
                              lambda: engine.update(active, 'confirming'), saved)
        accepted = await Inbox(session).receive(approve, save, stage,
                                                lambda n, total: engine.progress(active, n, total),
                                                batch=batch)
        if accepted:
            complete()
        else:
            engine.update(active, 'declined')
    except asyncio.CancelledError:
        if batch is not None and batch.committed:
            complete()
        elif active:
            engine.update(active, 'cancelled', files=saved)
        raise
    except Exception as exc:
        reason = report_failure(emit, phase, exc)
        if batch is not None and batch.committed:
            complete()
        elif active:
            if reason == 'disk_space':
                detail = t('Not enough free disk space.', '磁盘空间不足。')
            else:
                detail = t('Lyra receive failed during ', 'Lyra 接收失败，阶段为 ') + phase
            engine.update(active, 'failed', detail=detail, files=saved)
    finally:
        try:
            if tmp is not None:
                tmp.close()
            if batch is not None:
                batch.close()
        finally:
            if active:
                await engine.reset(active)


def report_failure(emit, phase, exc):
    reason = str(exc) if isinstance(exc, ProtocolError) else ''
    emit('diagnostic', detail='lyra_receive_failed', phase=phase, error_type=type(exc).__name__,
         reason=reason if reason.isascii() and reason.isidentifier() and len(reason) <= 40 else '')
    return reason


async def listen(engine, emit, t):
    """Advertise this Mac until one caller connects, then serve or hand it over."""
    binding = linked(engine)
    if binding:
        engine.linked_listener = asyncio.current_task()

    def enabled():
        return allowed(engine) and engine.lyra_listener is asyncio.current_task()

    try:
        Path(engine.destination).resolve(strict=True)
        label = link_label(engine) if binding else engine.lyra_name.encode()
        require(0 < len(label) <= 15, "label")
        links = await asyncio.to_thread(interfaces)
        link = next((x for x in links if x.interface.startswith('en') and
                     any(ipaddress.IPv4Address(x.address) in net for net in LAN_RANGES)), None)
        if not link or not enabled():
            await asyncio.sleep(8)
            return
        ident = bytes.fromhex(binding.account().short_id) if binding else engine.lyra_ident
        with lan_socket(link.address, socket.SOCK_DGRAM) as sock:
            args = dict(linked_pc=True, public_sharing=bool(engine.lyra_name and not engine.trusted_only)) if binding else {}
            with announce(link, ident, sock.getsockname()[1], label, **args):
                emit('diagnostic', detail='lyra_listening')
                loop = asyncio.get_running_loop()
                while True:
                    try:
                        packet, peer = await asyncio.wait_for(loop.sock_recvfrom(sock, 65535), 15)
                    except TimeoutError:
                        if not enabled() or link not in await asyncio.to_thread(interfaces):
                            return
                        continue
                    if eligible(link, peer, packet) and not engine.busy:
                        break

            async def open_guest(stage):
                require(enabled() and not engine.busy, 'busy')
                sock.connect(peer)
                control = Control(sock)
                await control.input(packet)
                if binding and await same_account(control, binding):
                    # A phone of ours may keep this connection open for hours.
                    # Its account proof is never replaced by guest mode.
                    engine.phone_links.adopt(sock, control)
                    return None
                require(engine.lyra_name and not engine.trusted_only, 'guest_disabled')
                engine.linked_listener = None
                receiver = Receiver(control)
                await receiver.accept_service(ident, label, stage)
                return receiver, None

            await receive(engine, emit, t, open_guest, enabled, device_type=sync_device_type(packet))
    except Exception as exc:
        report_failure(emit, 'listen', exc)
        await asyncio.sleep(8)
    finally:
        if getattr(engine, 'linked_listener', None) is asyncio.current_task():
            engine.linked_listener = None
