# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Advertise one listening anDrop WLAN receiver on a selected Mac interface.

Use the system Bonjour responder for probing, announcements, PTR/SRV/TXT/A
answers and withdrawal. No default interface, real host name, account ID,
or alternate app identity is registered here. A registration callback says
nothing about visibility in MiShare or successful channel establishment.
"""

import asyncio
import base64
import ctypes as ct
import ipaddress
import re
import secrets
import socket
import struct
import sys
import time
import unicodedata
from collections.abc import Callable
from contextlib import ExitStack

from lyra_discovery import MDNS_PORT, account_beta
from network_routes import interfaces, wifi_channel
from vendor_lan import lyra_ipv4_host


_SERVICE = b'_lyra-mdns._udp'
_OTHER_PC = 21
_ACCOUNT_APP = 'com.takeruf.anDrop.beta'
_SHARE = 0x00270525
_SETUP_TIMEOUT = 6


def guest_label(name):
    """PR #4 guest display label, bounded without splitting UTF-8 characters."""
    if not isinstance(name, str):
        raise ValueError('invalid Lyra display name')
    name = unicodedata.normalize('NFC', name).strip(' ')
    if not name or not name.isprintable():
        raise ValueError('invalid Lyra display name')
    return name.encode('utf-8')[:15].decode('utf-8', errors='ignore').rstrip(' ')


def _txt(port, device_id, name, channel=None, *, account=False):
    """Encode the NetBus WLAN advertisement documented in xiaomi-lyra-route."""
    # Match discovery: anDrop excludes privileged ports and both SDKs reject 65535.
    if (type(port) is not int or not 1024 <= port <= 65534
            or not isinstance(device_id, str) or not re.fullmatch('[0-9a-fA-F]{8}', device_id)
            or device_id == '00000000' or not isinstance(name, str)
            or type(account) is not bool or (account and device_id != device_id.upper())):
        raise ValueError('invalid Lyra advertisement')
    if account:
        name = unicodedata.normalize('NFC', name).strip(' ')
        if not name or not name.isprintable():
            raise ValueError('invalid Lyra display name')
        # Keep the account channel's fixed application name.
        label = b'anDrop'
    else:
        # PR #4 guest advertisement (f964409, lyra_listen.py).
        label = guest_label(name).encode('utf-8')
    bitmap = 4 << ((_SHARE >> 8) & 0xff)
    body = (struct.pack('!HBI', 0, _OTHER_PC, int(device_id, 16))
            + bytes([1, 1, bitmap, 2, len(label)]) + label
            + struct.pack('!BBBH', 10, 3, 1, port))
    fields = [b'AppData=' + base64.b64encode(body), b'MediumType=128']
    if account:
        # The bitmap signals sharing capability only. Omit optional system
        # service data. These private DNS-SD keys describe only our own app
        # and grant no service or routing permissions.
        app = _ACCOUNT_APP.encode('ascii')
        fields.extend((b'anDropApp=' + app, b'anDropOS=Darwin',
                       b'anDropSvc=' + app + b':miLyraShareTransfer'))
        # The account advertisement keeps its existing channel and timestamp.
        if type(channel) is int and 1 <= channel <= 233:
            fields.append(b'CH=%d' % channel)
        fields.append(b'TS=%d' % (time.time_ns() // 1_000_000))
    else:
        fields.append(b'CH=0')
    return b''.join(bytes([len(field)]) + field for field in fields)


def _channel(interface):
    current = wifi_channel(interface)
    return current[0] if current else None


def _link_index(interface, address):
    if not isinstance(interface, str) or not re.fullmatch(r'(?:en|bridge)[0-9]+', interface):
        raise ValueError('invalid Lyra interface')
    for link in interfaces():
        if (link.interface == interface and link.address == str(address)
                and lyra_ipv4_host(address, link)):
            index = socket.if_nametoindex(interface)
            if index > 0:
                return index
    raise OSError('Lyra interface unavailable')


# macOS dns_sd.h. The callbacks only use the error code. In particular never
# dereference returned name pointers when a registration failed.
_Ref = ct.c_void_p
_Out = ct.POINTER(_Ref)
_U16, _U32, _Error, _Str = ct.c_uint16, ct.c_uint32, ct.c_int32, ct.c_char_p
_AddressReply = ct.CFUNCTYPE(None, _Ref, _Ref, _U32, _Error, _Ref)
_ServiceReply = ct.CFUNCTYPE(None, _Ref, _U32, _Error, _Ref, _Ref, _Ref, _Ref)
_UNIQUE = 0x20
_NO_AUTO_RENAME = 0x08


def _bonjour():
    if sys.platform != 'darwin':
        raise OSError('Bonjour unavailable')
    api = ct.CDLL('/usr/lib/libSystem.B.dylib')
    for func, result, args in (
        (api.DNSServiceCreateConnection, _Error, [_Out]),
        (api.DNSServiceRegisterRecord, _Error, [_Ref, _Out, _U32, _U32, _Str, _U16,
                                               _U16, _U16, _Ref, _U32, _AddressReply, _Ref]),
        (api.DNSServiceRegister, _Error, [_Out, _U32, _U32, _Str, _Str, _Str,
                                         _Str, _U16, _U16, _Ref, _ServiceReply, _Ref]),
        (api.DNSServiceRefSockFD, ct.c_int, [_Ref]),
        (api.DNSServiceProcessResult, _Error, [_Ref]),
        (api.DNSServiceRefDeallocate, None, [_Ref]),
    ):
        func.restype, func.argtypes = result, args
    return api


async def advertise(interface: str, local_ip: str, port: int, device_id: str, name: str,
                    on_stage: Callable[[str], None], *, account: bool = False) -> None:
    """Publish while the selected listener is alive. Cancel to withdraw both records."""
    if account is not account_beta():
        raise ValueError('invalid Lyra advertisement mode')
    if account:
        # The host and receiver own signature and registration checks. Also
        # require the actual frozen host's ID before touching any interface.
        from lyra_channel import bundle_id
        if (sys.platform != 'darwin' or getattr(sys, 'frozen', False) is not True
                or bundle_id() != _ACCOUNT_APP):
            raise ValueError('invalid Lyra advertisement host')
    if not isinstance(local_ip, str):
        raise ValueError('invalid Lyra address')
    try:
        address = ipaddress.IPv4Address(local_ip)
    except ValueError:
        raise ValueError('invalid Lyra address') from None
    index = await asyncio.to_thread(_link_index, interface, address)
    channel = None
    if account:
        try:
            channel = await asyncio.wait_for(asyncio.to_thread(_channel, interface), 1)
        except TimeoutError:
            pass
    txt = _txt(port, device_id, name, channel, account=account)
    # Keep the account short ID in AppData. The guest ID belongs only to
    # this offer and also names its DNS-SD instance, as in PR #4.
    suffix = secrets.token_hex(4).encode('ascii') if account else device_id.upper().encode('ascii')
    instance = b'anDrop (Mac)-' + suffix if account else suffix
    host = b'androp-' + suffix + b'.local.'
    api = _bonjour()
    loop = asyncio.get_running_loop()
    address_ready, service_ready = asyncio.Event(), asyncio.Event()
    failed = asyncio.Event()

    def fail():
        failed.set()
        address_ready.set()
        service_ready.set()

    # Keep both C callback objects alive until the stack releases their refs.
    @_AddressReply
    def address_reply(ref, record, flags, error, context):
        if error:
            fail()
        else:
            address_ready.set()

    @_ServiceReply
    def service_reply(ref, flags, error, alias, kind, domain, context):
        if error:
            fail()
        else:
            service_ready.set()

    def process(ref):
        if api.DNSServiceProcessResult(ref):
            fail()

    def check(error=False):
        if error or failed.is_set():
            raise OSError('Lyra Bonjour registration unavailable')

    def attach(ref):
        # Unregister the file descriptor before releasing its owning reference.
        stack.callback(api.DNSServiceRefDeallocate, ref)
        fd = api.DNSServiceRefSockFD(ref)
        check(fd < 0)
        loop.add_reader(fd, process, ref)
        stack.callback(loop.remove_reader, fd)

    with ExitStack() as stack:
        connection, record, service = _Ref(), _Ref(), _Ref()
        async with asyncio.timeout(_SETUP_TIMEOUT):
            check(api.DNSServiceCreateConnection(ct.byref(connection)))
            attach(connection)
            check(api.DNSServiceRegisterRecord(
                connection, ct.byref(record), _UNIQUE, index, host,
                1, 1, 4, address.packed, 0, address_reply, None))
            await address_ready.wait()
            check()
            # PR #4 registers the guest listener port in both SRV and
            # AppData. Keep our interface-scoped host to omit the Mac's name.
            check(api.DNSServiceRegister(
                ct.byref(service), _NO_AUTO_RENAME, index, instance, _SERVICE,
                b'local.', host, socket.htons(MDNS_PORT if account else port),
                len(txt), txt, service_reply, None))
            attach(service)
            await service_ready.wait()
            check()
        on_stage('lyra_advertising')
        # The listener owns the link-change check and cancels us on any
        # change. Continue pumping Bonjour so late registration errors count.
        await failed.wait()
        check()
