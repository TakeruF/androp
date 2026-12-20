# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic host metadata and in-memory channels only."""

import asyncio
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import plistlib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from .test_lyra_channel import pair
else:
    from test_lyra_channel import pair

import lyra_channel as channel


PRODUCT = "com.takeruf.anDrop"
BETA = PRODUCT + ".beta"
CONTENTS = Path("/fixture/anDrop Beta.app/Contents")
ENGINE = CONTENTS / "Resources/Engine/anDropEngine"


def sized_id(size):
    return PRODUCT + "." + "a" * (size - len(PRODUCT) - 1)


@contextmanager
def frozen_host(data, executable=ENGINE):
    def read_plist(path, mode):
        if path != CONTENTS / "Info.plist" or mode != "rb":
            raise AssertionError("unexpected host lookup")
        if data is None:
            raise FileNotFoundError
        return BytesIO(data)

    host = SimpleNamespace(frozen=True, executable=str(executable))
    with patch.object(channel, "sys", host), patch.object(Path, "open", read_plist):
        yield


class OwnBundleTests(unittest.IsolatedAsyncioTestCase):
    def test_source_default(self):
        with patch.object(channel, "sys", SimpleNamespace()):
            self.assertEqual(channel.bundle_id(), PRODUCT)

    async def test_host_id_in_service_request_and_response(self):
        class ObservedChannel(channel.LyraChannel):
            async def _write_logical(self, kind, payload):
                if kind in (1, 2):
                    identity = channel.fields(payload)[3 if kind == 1 else 2]
                    self.local_id = channel.fields(identity)[2]
                await super()._write_logical(kind, payload)

        for value in (PRODUCT, BETA, PRODUCT + ".qa-1", sized_id(127)):
            data = plistlib.dumps({"CFBundleIdentifier": value}, fmt=plistlib.FMT_BINARY)
            with self.subTest(value=value), frozen_host(data):
                self.assertEqual(channel.bundle_id(), value)
                left, right = pair()
                async with asyncio.timeout(2):
                    sender, receiver = await asyncio.gather(
                        ObservedChannel.open(left), ObservedChannel.accept(right))
                self.assertEqual(sender.local_id, value.encode())
                self.assertEqual(receiver.local_id, value.encode())

    async def assert_stops_before_io(self, **options):
        for start in (channel.LyraChannel.open, channel.LyraChannel.accept):
            with self.subTest(role=start.__name__):
                with self.assertRaisesRegex(channel.LyraChannelError, "^lyra_sync$"):
                    await start(object(), **options)  # Any transport access fails this test.

    async def test_frozen_engine_requires_known_layout(self):
        for path in (CONTENTS / "Elsewhere/anDropEngine", ENGINE.with_name("other"),
                     "/fixture/Resources/Engine/anDropEngine", "Contents/Resources/Engine/anDropEngine"):
            with self.subTest(path=path), frozen_host(None, path):
                with self.assertRaises(ValueError):
                    channel.bundle_id()
                await self.assert_stops_before_io()

    async def test_missing_malformed_or_invalid_host(self):
        for data in (None, b"broken", b'<?xml version="1.0"?><plist>', plistlib.dumps({}),
                     plistlib.dumps({"CFBundleIdentifier": 1}),
                     plistlib.dumps({"CFBundleIdentifier": "org.example.app"})):
            with self.subTest(data=data), frozen_host(data):
                await self.assert_stops_before_io()

    async def test_explicit_id_cannot_replace_frozen_host(self):
        with frozen_host(plistlib.dumps({"CFBundleIdentifier": BETA})):
            await self.assert_stops_before_io(bundle_id=PRODUCT)

    async def test_128_byte_local_id_is_never_sent_or_truncated(self):
        value = sized_id(128)
        with frozen_host(plistlib.dumps({"CFBundleIdentifier": value})):
            with self.assertRaises(ValueError):
                channel.bundle_id()
            await self.assert_stops_before_io()
        await self.assert_stops_before_io(bundle_id=value)
