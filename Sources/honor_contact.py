# SPDX-License-Identifier: GPL-3.0-only
"""One user-approved HONOR discovery reply and a bounded WLAN contact check.

Only the selected address can present a clear channel 8 opening on TCP
5700. Never write to that connection, decode protected data, or expose
the sender summary or capabilities. An opening does not authenticate a peer.
"""
import asyncio
from contextlib import ExitStack
import errno
import re
import socket
import subprocess
import sys

from honor_ble import FrameStream, decode_fields, decode_number
from honor_native import HonorResponder
from network_routes import bind_interface, interfaces
from vivo_native import _link, _source


_CONTROL_PORT = 5700
_WAIT = 30
_REFRESH = 3
_OPEN_WAIT = 1.5
_MAX_OPENING = 4096
_PREFIX = b'\x7f\x80\x80\x80'  # module 0, clear, no parameters


def _listen(sock, link):
    bind_interface(sock, link.interface)
    endpoint = (link.address, _CONTROL_PORT)
    if sys.platform != 'darwin':
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    with ExitStack() as stack:
        try:
            sock.bind(endpoint)
        except OSError as exc:
            if sys.platform != 'darwin' or exc.errno != errno.EADDRINUSE:
                raise
            # On Darwin, a specific bind with REUSEADDR can steal traffic
            # from a wildcard listener. Reserve that exact wildcard first,
            # without listening, and hold it through the TIME_WAIT retry.
            guard = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            bind_interface(guard, link.interface)
            guard.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            guard.bind(('0.0.0.0', endpoint[1]))
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(endpoint)
        sock.setblocking(False)
        sock.listen(2)


def classify_opening(frame, *, advertised=None):
    """Match one HnNearby initiator message. Return only a fixed shape."""
    if not frame.startswith(_PREFIX) or len(frame) > _MAX_OPENING:
        return 'unrecognized'
    try:
        stream = FrameStream()
        frames = []
        for i in range(0, len(frame), 512):
            frames.extend(stream.feed(frame[i:i + 512]))
        stream.finish()
        if len(frames) != 1 or frames[0].module != 0:
            return 'unrecognized'
        fields = decode_fields(frames[0].data, limit=6)
    except ValueError:
        return 'unrecognized'
    kind = {
        (1, 3, 5): 'hello',
        (1, 3, 240, 243, 5): 'hello_extended',
        (1, 3, 240, 243, 245, 5): 'hello_extra',
    }.get(tuple(tag for tag, _ in fields))
    if (not kind or fields[0][1] != b'\x04' or fields[-1][1] != b'\x02'
            or not re.fullmatch(rb'[0-9A-Fa-f]{12}', fields[1][1])
            or any(not value for _, value in fields[2:-1])):
        return 'unrecognized'
    if advertised is not None and not advertised.matches(bytes.fromhex(fields[1][1].decode('ascii'))):
        return 'origin_changed'
    return kind


async def read_opening(conn, *, advertised=None, deadline=None):
    """Read up to the first frame only, under a single non-renewable timeout."""
    loop = asyncio.get_running_loop()
    if deadline is None:
        deadline = loop.time() + _OPEN_WAIT

    async def receive(size):
        part = await loop.sock_recv(conn, size)
        # A ready socket can return without yielding to the timeout callback.
        if loop.time() >= deadline:
            raise TimeoutError
        return part

    frame = bytearray()
    try:
        async with asyncio.timeout_at(deadline):
            # Read the clear prefix and at most two length octets. A third
            # would necessarily exceed the size limit. No stream read-ahead.
            for i in range(len(_PREFIX) + 2):
                part = await receive(1)
                if not part:
                    return 'unrecognized' if frame else None
                frame.extend(part)
                if i < len(_PREFIX):
                    if part[0] != _PREFIX[i]:
                        return 'unrecognized'
                elif part[0] & 128:
                    break
            else:
                return 'unrecognized'
            length, start = decode_number(frame, len(_PREFIX))
            size = start + length + 2
            if length < 20 or size > _MAX_OPENING:
                return 'unrecognized'
            while len(frame) < size:
                part = await receive(size - len(frame))
                if not part:
                    return 'unrecognized'
                frame.extend(part)
            return classify_opening(frame, advertised=advertised)
    except TimeoutError:
        return 'unrecognized' if frame else 'silent'
    except (ConnectionResetError, ConnectionAbortedError):
        return 'unrecognized' if frame else None
    except (ConnectionError, ValueError):
        return 'unrecognized'
    finally:
        frame.clear()


class HonorContact:
    def __init__(self, emit, active):
        self.emit, self.active = emit, active
        self.job = self.listener = None
        self.responder = HonorResponder(emit, allowed=lambda: self.active() and self.listener is None)

    def stop(self):
        self.responder.clear()
        if self.job and not self.job.done():
            self.job.cancel()

    def _notice(self, code):
        self.emit('diagnostic', detail='honor_native_' + code, phase='discovery')
        self.emit('honor_progress', code=code)

    async def accept(self, obj):
        handle = obj.get('id')
        if (set(obj) != {'command', 'id', 'confirmed'} or obj.get('command') != 'honor_accept'
                or obj.get('confirmed') is not True or not isinstance(handle, str)
                or not re.fullmatch('[a-f0-9]{32}', handle)):
            return
        if not self.active():
            return self._notice('expired')
        if self.job:
            return self._notice('busy')
        self.job = asyncio.current_task()
        target = None

        def prepare(link, phone, advertised):
            nonlocal target
            # Own the fixed port before telling the phone about this Mac.
            # Never redirect the phone to a different program's listener.
            sock = self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            _listen(sock, link)
            target = link, phone, advertised

        try:
            if not await self.responder.accept(handle, before_send=prepare):
                return
            self.responder.discard_pending()
            if target:
                code = await self._observe(*target)
                if code:
                    self._notice(code)
        except asyncio.CancelledError:
            self._notice('stopped')
            raise
        except (OSError, subprocess.SubprocessError):
            self._notice('unavailable')
        finally:
            if self.listener is not None:
                self.listener.close()
                self.listener = None
            self.job = None

    async def _still_allowed(self, link, phone):
        links = await asyncio.to_thread(interfaces)
        return self.active() and _link(links) == link and _source(phone, link, links)

    async def _observe(self, link, phone, advertised):
        loop = asyncio.get_running_loop()
        unrelated = 0
        # The 30s limit applies to both accepts. Once accepted, a retry
        # shares the first read's 1.5s deadline, even across the 30s mark.
        accept_deadline = loop.time() + _WAIT
        opening_deadline = None
        while self.active():
            retry = opening_deadline is not None
            if loop.time() >= accept_deadline:
                return None if retry else 'no_contact'
            try:
                async with asyncio.timeout_at(min(accept_deadline, loop.time() + _REFRESH)):
                    conn, remote = await loop.sock_accept(self.listener)
            except TimeoutError:
                if not await self._still_allowed(link, phone):
                    return 'stopped'
                continue
            if loop.time() >= accept_deadline:
                conn.close()
                return None if retry else 'no_contact'
            if remote[0] != phone:
                conn.close()
                unrelated += 1
                if unrelated >= 16:
                    return 'unavailable'
                await asyncio.sleep(0)
                continue
            with conn:
                can_retry = not retry and advertised is not None
                if not can_retry:
                    self.listener.close()
                if not await self._still_allowed(link, phone):
                    return 'stopped'
                if not retry:
                    self._notice('contact')
                    opening_deadline = loop.time() + _OPEN_WAIT
                elif loop.time() >= opening_deadline:
                    return None
                code = await read_opening(conn, advertised=advertised, deadline=opening_deadline)
            # A FIN/reset before byte one has not presented an opening. Allow
            # one reconnect only with a comparable discovery ID, without
            # renewing either timer or consuming another discovery approval.
            if can_retry and code is not None:
                self.listener.close()
            if not await self._still_allowed(link, phone):
                return 'stopped'
            if can_retry and code is None:
                accept_deadline = min(accept_deadline, opening_deadline)
                continue
            if code in ('hello', 'hello_extended', 'hello_extra'):
                origin = 'unknown' if advertised is None else 'consistent'
                self.emit('diagnostic', detail='honor_native_origin_' + origin, phase='discovery')
            return code
        return 'stopped'
