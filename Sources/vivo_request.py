# SPDX-License-Identifier: GPL-3.0-only
"""A user-selected, single PC Suite request. Never establish trust or upload."""
import asyncio
import re
import socket
import subprocess

from network_routes import bind_interface
from vivo_connbase import pc_connection_request, read_connection_frame, SenderMismatch


# X300 ConnBase t6.b opens its WLAN server on 10191. The advertised
# 10179 is a separate P2P listener. Never follow advertised addresses or ports.
WLAN_PORT = 10191
CONNECT_TIMEOUT = 5
REPLY_TIMEOUT = 35

# Only a concurrent request on this Mac is 'busy'. Preserve the device's
# distinct terminal reasons in both the picker and the fixed diagnostic codes.
_SUITE_STATUS = {
    'phone_accept': 'accepted',
    'phone_reject': 'declined',
    'phone_auth_failed': 'phone_auth_failed',
    'phone_busy': 'phone_busy',
    'phone_cloud_busy': 'phone_cloud_busy',
}


class _ReplyReader(asyncio.StreamReader):
    """A ConnBase decision can only follow our one manual request."""
    request_started = False

    def feed_data(self, data):
        if data and not self.request_started:
            # Even a partial header would otherwise be completed by later
            # bytes and attributed to a request that had not yet been sent.
            self.set_exception(ValueError('Unsolicited PC Suite data'))
            return
        super().feed_data(data)


async def _connect(target):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setblocking(False)
        bind_interface(sock, target.link.interface)
        sock.bind((target.link.address, 0))
        loop = asyncio.get_running_loop()
        await loop.sock_connect(sock, (target.phone, WLAN_PORT))
        if (sock.getsockname()[0] != target.link.address or
                sock.getpeername() != (target.phone, WLAN_PORT)):
            raise OSError('Unexpected LAN endpoint')
        reader = _ReplyReader(limit=16384)
        protocol = asyncio.StreamReaderProtocol(reader)
        transport, _ = await loop.create_connection(lambda: protocol, sock=sock)
        return reader, asyncio.StreamWriter(transport, protocol, reader, loop)
    except BaseException:
        sock.close()
        raise


class VivoRequester:
    def __init__(self, receiver, emit):
        self.receiver = receiver
        self.emit = emit
        self.job = self.attempt = self.epoch = None

    def sync(self):
        if self.job is not None and not self.receiver._current(self.epoch):
            self.job.cancel()

    def cancel(self, attempt):
        if self.job is not None and self.attempt == attempt:
            self.job.cancel()

    def _report(self, attempt, code):
        self.emit('diagnostic', detail='vivo_request_' + code, phase='discovery')
        self.emit('vivo_request_status', attempt=attempt, code=code)

    async def request(self, command):
        attempt = command.get('attempt')
        if not isinstance(attempt, str) or not re.fullmatch('[a-f0-9]{32}', attempt):
            return
        if self.job is not None:
            if self.attempt != attempt:
                self._report(attempt, 'busy')
            return
        # An IPC caller cannot supply an IP, port, account, name or file.
        handle = command.get('id')
        if (set(command) != {'command', 'attempt', 'id', 'confirmed'} or
                command.get('confirmed') is not True or not isinstance(handle, str)
                or not re.fullmatch('vivo:[a-f0-9]{32}', handle)):
            self._report(attempt, 'invalid')
            return
        target = self.receiver.select(handle)
        if target is None:
            self._report(attempt, 'expired')
            return
        self.job, self.attempt, self.epoch = asyncio.current_task(), attempt, target.epoch
        writer = reading = None
        stage = 'connect'
        try:
            self._report(attempt, 'connecting')
            frame = pc_connection_request(target.pc_id)
            if not await self.receiver.valid_target(target):
                return self._report(attempt, 'expired')
            async with asyncio.timeout(CONNECT_TIMEOUT):
                reader, writer = await _connect(target)
            # Closing the picker, changing interfaces or a new announcement
            # while TCP was connecting must prevent disclosure to a stale peer.
            if not await self.receiver.valid_target(target) or not self.receiver.take(target):
                return self._report(attempt, 'expired')
            stage = 'write'
            async with asyncio.timeout(CONNECT_TIMEOUT):
                # The transport was already receiving during valid_target().
                # Do not yield between checking it and starting the write.
                if error := reader.exception():
                    raise error
                reader.request_started = True
                self.receiver.engine.trace.packet('TCP10191','tx',frame,peer=target.phone)
                writer.write(frame)
                await writer.drain()
            stage = 'reply'
            self._report(attempt, 'sent')
            # One deadline covers the read and every route lookup, including
            # the check before displaying a complete reply.
            async with asyncio.timeout(REPLY_TIMEOUT):
                reading = asyncio.create_task(read_connection_frame(
                    reader, expected_id=target.sender, timeout=None, monitor=self.receiver.engine.trace))
                result = await self.receiver.wait_for_reply(target, reading)
            if result is None:
                return self._report(attempt, 'expired')
            # Correlation only. No file access, follow-up connection, or state
            # transition into the trusted-device or transfer paths.
            reply = _SUITE_STATUS.get(result.event) if result.service == 'suite' else None
            self._report(attempt, reply or 'unexpected')
        except asyncio.CancelledError:
            self._report(attempt, 'cancelled')
            raise
        except TimeoutError as error:
            self.receiver.engine.trace.failure(error)
            self._report(attempt, 'no_reply' if stage == 'reply' else 'timeout')
        except SenderMismatch:
            self._report(attempt, 'mismatch')
        except (ValueError, RecursionError) as error:
            self.receiver.engine.trace.failure(error)
            self._report(attempt, 'unexpected')
        except PermissionError:
            self._report(attempt, 'permission')
        except ConnectionRefusedError:
            self._report(attempt, 'refused')
        except (EOFError, OSError, subprocess.SubprocessError):
            self._report(attempt, 'closed' if stage == 'reply' else 'unavailable')
        finally:
            if writer is not None:
                self.receiver.engine.trace.detail('TCP10191',step='closing',peer=target.phone)
                writer.close()
            self.job = self.attempt = self.epoch = None
            if reading is not None:
                reading.cancel()
                await asyncio.gather(reading, return_exceptions=True)
