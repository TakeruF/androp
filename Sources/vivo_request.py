# SPDX-License-Identifier: GPL-3.0-only
"""LAN transport for the PC Suite file transfer handshake."""
import asyncio
import socket

from network_routes import bind_interface


# X300 ConnBase t6.b opens its WLAN server on 10191. The advertised
# 10179 is a separate P2P listener. Never follow advertised addresses or ports.
WLAN_PORT = 10191
CONNECT_TIMEOUT = 5
REPLY_TIMEOUT = 35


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


async def write_request(reader, writer, frame):
    # Reject even a partial unsolicited frame received during route checks.
    # Never yield between checking the reader and submitting the request.
    if error := reader.exception():
        raise error
    reader.request_started = True
    writer.write(frame)
    await writer.drain()
