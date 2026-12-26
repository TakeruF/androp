# SPDX-License-Identifier: GPL-3.0-only
"""Send through the selected phone's same-account Lyra service.

Interoperability references: Mi Clip handshake.rs, file_channel.rs and
share_sender.rs. Keep the authenticated AccountPair session alive for the
second logical connection. Never expose the media keys in a clear SDK packet.
"""
import asyncio
import base64
from contextlib import asynccontextmanager
import secrets
import socket

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from lyra_account_codec import _check, fields, pb
from lyra_account_session import (_ANDROID, _DARWIN, _LAN, _SHARE,
                                  _TRANSFER, _Session, _check_feature, _feature)
from lyra_control import ProtocolError
from lyra_discovery import DEVICE_KINDS
from lyra_express import Express, business, choice, node, number
from lyra_lane import Lane
from network_routes import lan_socket

_SERVICE = _ANDROID + b':' + _TRANSFER
_LINK = base64.b64encode(choice(1, node(5, 0, b'')))
# MiShare 4.0.7 to 5.5.2 answers 888 to a Darwin channel request unless its
# application starts with this value, before showing anything to the user.
# Same value as Mi Clip networking.rs MAC_PACKAGE. It names the protocol peer
# in this request only. The account certificate is what proves our identity.
_CHANNEL_APP = b'com.xiaomi.hyperConnect'


class ChannelRejected(ProtocolError):
    """Nonzero channel status, as the signed 32-bit number Mi Clip reports."""

    def __init__(self, status):
        super().__init__('account_channel_status')
        status &= 0xffffffff
        self.status = status - (1 << 32) if status >> 31 else status


class LinkLost(ProtocolError):
    """The phone never answered on a kept connection. Nothing was offered yet."""

    def __init__(self):
        super().__init__('link_lost')


class AccountSender(_Session):
    async def connect(self, account, label, target):
        await self.sync(account, label, _ANDROID)
        if (DEVICE_KINDS.get(self.kind) != target.kind
                or self.short.encode() != target._instance.upper()):
            raise ProtocolError('expired')
        peer = await self.pair(account, None)
        await self.networking(account, label, peer)
        await self.open_share(account, peer)

    async def open_share(self, account, peer, local=2):
        self.wire._mark('lyra_service')
        previous = self.remote
        self.local, self.remote = local, None
        self.full = secrets.randbelow(0x7fffffff) + 1
        self.wire.claim(self)
        nonce = secrets.token_bytes(8)
        credential = pb((1, 2), (3, account.share_proof()))
        group = pb((1, 1), (3, credential))
        await self.write(5, pb((1, 15000), (2, _SHARE), (3, 1), (4, _SERVICE),
                               (5, _feature(account, nonce)), (6, self.session.encrypt(group))))
        # read() binds both the logical destination and the connection nonce.
        reply = await self.read(5)
        _check(self.remote != previous and reply.keys() <= {1, 2, 3, 4, 5, 6}
               and reply.get(4, b'') in (b'', _SERVICE) and 28 < len(reply[6]) <= 2048)
        if 5 in reply:
            _check_feature(reply[5], account, nonce)
        group = fields(self.session.decrypt(reply[6]))
        credential = fields(group[3])
        _check(group.keys() == {1, 3} and group[1] == 1
               and credential.keys() == {1, 3} and credential[1] == 2)
        peer.verify_share_proof(credential[3])

    async def media(self, lane):
        key, user_key = secrets.token_bytes(32), secrets.token_bytes(32)
        config = pb((1, 1), (4, key), (5, user_key))
        user = pb((1, _DARWIN), (2, _CHANNEL_APP), (4, _LINK), (10, config))
        await self.write(1, pb((1, 1), (2, _SERVICE), (3, user), (4, _SHARE),
                               (5, 10000), (6, _LAN), (7, 1)))
        reply = await self.read(2)
        status = reply.get(1, 0)
        _check(type(status) is int and reply.get(3, 1) == 1)
        if status:
            # This is a channel response, before any file invitation. It is
            # not the user's decision. Report the number without interpreting it.
            _check(reply.keys() <= {1, 2, 3} and isinstance(reply.get(2, b''), bytes))
            raise ChannelRejected(status)
        if reply.get(2):
            device = fields(reply[2])
            _check(device.get(2, _ANDROID) == _ANDROID and device.get(1, 1) == 1)
        await self.write(3, b'')
        await self.write_sdk(2, pb((1, 1), (2, 1), (3, self.full), (4, key), (5, user_key)))
        response = await self.read_sdk(3)
        token, port = response[2], response[3]
        _check(response[1] == 1 and response.get(5, 1) == 1
               and type(token) is int and 0 < token < 2**32
               and type(port) is int and 1024 <= port <= 65535)
        lane.sock.connect((self.control.sock.getpeername()[0], port))
        await lane.write(choice(0, number(0, token), number(1, 1), number(2, 0xff00)))
        # Server-info is optional in Mi Clip's sender. If present it must
        # match this port exchange. Leave the encrypted socket offer intact
        # for hello(), which authenticates it before opening TCP or inviting.
        expected = choice(4, number(0, token), number(1, 0xff00))
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(6):
            while True:
                if lane.buffer and lane.buffer[0] in (0x81, 0x82):
                    break
                if len(lane.buffer) >= len(expected):
                    _check(lane.buffer.startswith(expected))
                    del lane.buffer[:len(expected)]
                    break
                _check(expected.startswith(lane.buffer))
                await lane.flush()
                try:
                    await lane.input(await asyncio.wait_for(loop.sock_recv(lane.sock, 65535), .35))
                except TimeoutError:
                    continue
        lane.cipher = AESGCM(key)


class AccountExpress(Express):
    part_size = 960  # Leave space for both Express envelopes and the encrypted lane.

    def __init__(self, channel, lane, validate):
        super().__init__(channel)
        self.lane = lane
        self.validate = validate

    @property
    def event_control(self):
        return self.lane

    async def accept_single(self, task):
        await self.receipt(2, 1, task)

    async def finish(self, task, *, batch=False, timeout=40):
        # Android's FileSendComplete uses serial 1, even after multiple streams.
        await self.post(business(0, 7, pb((1, 1))))
        await self.receipt(8, 1, task, timeout=timeout)

    async def start(self):
        return await self.hello()

    async def event(self, expected, timeout=8):
        result = await self.event_control.event(expected, timeout)
        self.validate()
        return result

    async def post(self, data):
        self.validate()
        await self.event_control.post(data, compact=True)


@asynccontextmanager
async def account_channel(control, binding, label, target, stage, validate, *, link=None):
    channel = link.sender(stage) if link else AccountSender(control, False, stage)
    try:
        with lan_socket(control.sock.getsockname()[0], socket.SOCK_DGRAM) as media:
            lane = Lane(media, account=True)
            async with asyncio.timeout(20):
                if link:
                    await link.open_share(channel)
                else:
                    await channel.connect(binding.account(), label.encode(), target)
                validate()
                await channel.media(lane)
            def check():
                validate()
                if not channel.session.complete:
                    raise ProtocolError('expired')

            heartbeat = asyncio.create_task(channel.control.read(None))
            try:
                yield AccountExpress(channel, lane, check)
                await lane.drain()
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
    finally:
        channel.release()
