# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic physical sync records. No SDK, sockets or device data."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Sources"))
from lyra_channel import LyraChannel, LyraChannelError, fields, pb, valid_opening


# Google protobuf fixtures using the HyperClix physical messages extended
# with K90's repeated field 6 and reply result. Both include a secondary
# network (512), which is not the connection medium.
REQUEST = bytes.fromhex(
    "09 04 00 3c 12 36 12 34 08 14 10 01 1a 2e 08 c1 02 12 0d 28 01 32 09 "
    "53 79 6e 74 68 65 74 69 63 18 80 02 28 80 01 32 07 08 80 02 10 01 2a 00 "
    "32 0b 08 80 04 10 02 18 01 2a 02 08 01")
REPLY = bytes.fromhex(
    "09 04 00 3b 12 35 12 33 08 14 10 02 22 2d 08 c1 02 12 0d 28 01 32 09 "
    "53 79 6e 74 68 65 74 69 63 18 80 01 28 00 32 07 08 80 02 10 01 2a 00 "
    "32 0b 08 80 04 10 02 18 01 2a 02 08 01")
MAC = pb((5, 14), (6, b"Local"))


def physical(server, medium=128, fifth=None, extra=b"", device=1):
    kind = 1 if server else 2
    body = pb((1, 321), (2, pb((5, device))), (3, medium), (5, fifth)) + extra
    frame = pb((1, 20), (2, kind), (kind + 2, body))
    data = pb((2, pb((2, frame))))
    return b"\x09\x04" + (len(data) + 4).to_bytes(2, "big") + data


class MemoryLink:
    def __init__(self, packet):
        self.chunks = [packet[:5], packet[5:-1], packet[-1:]]
        self.sent = []

    async def receive(self):
        if not self.chunks:
            raise AssertionError("unexpected read beyond physical sync")
        return self.chunks.pop(0)

    async def send(self, data):
        self.sent.append(data)


class PhysicalSyncTests(unittest.IsolatedAsyncioTestCase):
    async def accept_sync(self, server, packet):
        link = MemoryLink(packet)
        channel = LyraChannel(link, server, None)
        if not server:
            channel._full = 21
        await channel._sync(server, MAC)
        self.assertFalse(link.chunks)
        wire, = link.sent
        self.assertTrue(valid_opening(wire))
        frame = fields(fields(fields(wire[4:])[2])[2])
        if server:
            self.assertEqual(frame, {1: 20, 2: 2, 4: pb((1, 321), (2, MAC), (3, 128))})
        else:
            request = fields(frame[3])
            self.assertEqual((frame[1], frame[2]), (20, 1))
            self.assertIs(type(request.pop(1)), int)
            self.assertEqual(request, {2: MAC, 3: 256, 5: 128})

    async def reject_sync(self, server, packet):
        link = MemoryLink(packet)
        stages = []
        start = LyraChannel.accept if server else LyraChannel.open
        with self.assertRaisesRegex(LyraChannelError, "^lyra_sync$"):
            await start(link, on_stage=stages.append)
        self.assertEqual(stages, ["lyra_sync"])
        self.assertEqual(len(link.sent), 0 if server else 1)

    async def test_two_networks_in_fragmented_request_and_reply(self):
        await self.accept_sync(True, REQUEST)
        await self.accept_sync(False, REPLY)

    async def test_legacy_group_and_default_or_explicit_success(self):
        await self.accept_sync(True, physical(True))
        for medium in (128, 256):
            await self.accept_sync(True, physical(True, medium, 128))
            for result in (None, 0):
                await self.accept_sync(False, physical(False, medium, result))

    async def test_group_and_result_are_not_interchangeable(self):
        for medium, group in ((256, None), (128, 0), (256, 256), (128, b"")):
            with self.subTest(medium=medium, group=group):
                await self.reject_sync(True, physical(True, medium, group))
        for result in (1, 128, 256, 0x3ea4, 0x3ea5, b""):
            with self.subTest(result=result):
                await self.reject_sync(False, physical(False, 256, result))
                networks = pb((6, pb((1, 256))), (6, pb((1, 512))))
                await self.reject_sync(False, physical(False, 128, result, networks))

    async def test_medium_device_and_singular_fields_still_checked(self):
        for server in (True, False):
            fifth = 128 if server else 0
            for medium in (None, 0, 512, b""):
                with self.subTest(server=server, medium=medium):
                    await self.reject_sync(server, physical(server, medium, fifth))
            await self.reject_sync(server, physical(server, device=99))
            for duplicate in ((1, 321), (2, pb((5, 1))), (3, 128), (5, fifth)):
                with self.subTest(server=server, duplicate=duplicate):
                    await self.reject_sync(server, physical(server, 128, fifth, pb(duplicate)))

    async def test_bad_network_or_optional_bool_is_not_ignored(self):
        for server in (True, False):
            for bad in (0, b"\x08", pb((1, 1 << 32)), pb((2, b"")), pb((3, 2)),
                        pb((1, 1), (1, 1)), pb((5, 0)), pb((5, b"\x08")),
                        pb((5, pb((1, 2)))), pb((5, pb((1, 0), (1, 1))))):
                with self.subTest(server=server, bad=bad):
                    await self.reject_sync(server, physical(server, extra=pb((6, bad))))
                    extra = pb((6, pb((1, 256))), (6, bad))
                    await self.reject_sync(server, physical(server, extra=extra))

    async def test_network_bounds_and_truncated_length(self):
        info = pb((1, 0xffffffff), (2, 0xffffffff), (3, 0), (5, b""))
        full = info + pb(*((i, 0) for i in range(6, 66)))
        item = pb((6, pb((1, 1))))
        for server in (True, False):
            await self.accept_sync(server, physical(server, extra=pb((6, full))))
            await self.reject_sync(server, physical(server, extra=pb((6, full + pb((66, 0))))))
            await self.accept_sync(server, physical(server, extra=item * 1024))
            await self.reject_sync(server, physical(server, extra=item * 1025))
            await self.reject_sync(server, physical(server, extra=item + b"\x32\x03\x08\x01"))


if __name__ == "__main__":
    unittest.main()
