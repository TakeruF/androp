# SPDX-License-Identifier: GPL-3.0-only
"""In-memory service ACKs between the two Darwin builds, before any file offer."""
import asyncio
import unittest

if __package__:
    from .test_lyra_channel import LyraChannel, LyraChannelError, TRACE, pair, pb
else:
    from test_lyra_channel import LyraChannel, LyraChannelError, TRACE, pair, pb


class ServiceAck(unittest.IsolatedAsyncioTestCase):
    async def exchange(self, ack, *, accepted=False):
        class Sender(LyraChannel):
            async def _write_logical(self, kind, payload):
                await super()._write_logical(kind, ack if kind == 3 else payload)

        left, right = pair()
        stages, details = [], []
        async with asyncio.timeout(3), asyncio.TaskGroup() as group:
            sender = group.create_task(Sender.open(left, bundle_id="com.takeruf.anDrop"))
            try:
                await LyraChannel.accept(right, bundle_id="com.takeruf.anDrop.beta",
                                         on_stage=stages.append, on_diagnostic=details.append)
            except LyraChannelError as error:
                sender.cancel()
                self.assertEqual(str(error), "lyra_service")
                self.assertFalse(error.service_negative)
        self.assertEqual(details, ["lan_lyra_dest_android"])
        self.assertEqual(stages, TRACE if accepted else TRACE[:TRACE.index("lyra_proxy")])

    async def test_success_with_optional_opaque_bytes(self):
        for ack in (b"", pb((1, 0)), pb((2, b"")), pb((2, b"\xff"), (1, 0))):
            with self.subTest(ack=ack):
                await self.exchange(ack, accepted=True)

    async def test_tunnel_options_are_never_a_plain_wlan_ack(self):
        for option in (b"", pb((1, 0)), pb((1, 1)), pb((1, 65535)), pb((1, 65536)),
                       pb((2, 0)), b"\x08", 0):
            with self.subTest(option=option):
                await self.exchange(pb((1, 0), (3, option)))

    async def test_status_and_malformed_records(self):
        for ack in (pb((1, 1)), pb((1, 1 << 32)), pb((1, b"")), pb((1, 0), (1, 0)),
                    b"\x12\x02a", b"\x08\x80\x00"):
            with self.subTest(ack=ack):
                await self.exchange(ack)

    async def test_wrong_user_data_wire_or_unknown_field(self):
        for ack in (pb((2, 0)), b"\x15" + bytes(4), b"\x11" + bytes(8),
                    pb((4, b"")), pb((1, 0), (2, b"data"), (4, 0))):
            with self.subTest(ack=ack):
                await self.exchange(ack)
