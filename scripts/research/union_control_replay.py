# SPDX-License-Identifier: GPL-3.0-only
"""Compare control frames *after* the route exists, using localhost only.

Run as a standalone process. The existing integration fixtures simulate BLE and
approval, bind to loopback, and check ZIP contents. No OEM code is executed.
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import ClientWebSocketResponse

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "Sources")]
import engine
from test_android_files import zipped
import test_receive_integration as rx
import test_send_integration as tx


# Common subsets from the sampled sender and receiver handlers. These are
# synthetic frames, not packet captures, and exclude optional thumbnails.
PROFILES = {
    "mishare": ({"versions": [1], "version": 1}, {"version": 1, "threadLimit": 5}),
    "vivoshare": ({"versions": [1]}, {"version": 1}),
    "hnnearby": ({"versions": [1], "version": 1}, {"versions": [1], "version": 1}),
}


class Replay(unittest.IsolatedAsyncioTestCase):
    async def test_outbound_requires_bandwidth_ack(self):
        # Observe the actual TLS client, delaying only its first reply. Release
        # the reply after the observation window to verify the positive control.
        frames = []
        quiet = False
        pending = None
        original = ClientWebSocketResponse.receive

        async def observe(ws, *args, **kwargs):
            nonlocal quiet, pending
            if pending is None:
                msg = await original(ws, *args, **kwargs)
            else:
                msg = await pending
                pending = None
            if isinstance(msg.data, str):
                frames.append(engine.parse_wire(msg.data)[2])
                if len(frames) == 1:
                    # Cancelling receive() would also close the test socket.
                    pending = asyncio.create_task(original(ws))
                    ready, _ = await asyncio.wait([pending], timeout=0.7)
                    quiet = not ready
            return msg

        with patch.object(ClientWebSocketResponse, "receive", observe):
            await tx.SendIntegrationTests().transfer(ack_first=True)
        self.assertTrue(quiet)
        self.assertEqual(frames[:3], ["wlanBandwidth", "versionNegotiation", "sendRequest"])

    async def test_outbound_version_first_counterfactual(self):
        # Lab-only substitution of the opening frame. Keep the engine's
        # confirmation, peer address, task, download and completion checks.
        original = engine.wire
        for profile, (_, reply) in PROFILES.items():
            with self.subTest(profile=profile):
                actions = []

                def server(kind, index, name, payload=None):
                    if kind == "action":
                        if name == "wlanBandwidth":
                            name, payload = "versionNegotiation", {"versions": [1], "version": 1}
                        elif name == "sendRequest":
                            index = 1
                        actions.append((index, name))
                    return original(kind, index, name, payload)

                def client(kind, index, name, payload=None):
                    if kind == "ack" and name == "versionNegotiation":
                        payload = reply
                    return original(kind, index, name, payload)

                headers = {"Content-Type": "application/x-tar"} if profile == "mishare" else None
                with patch.object(engine, "wire", server), patch.object(tx, "wire", client):
                    await tx.SendIntegrationTests().transfer(ack_first=True, download_headers=headers)
                self.assertEqual(actions, [(0, "versionNegotiation"), (1, "sendRequest")])

    async def test_inbound_version_first(self):
        for profile, (hello, _) in PROFILES.items():
            for accept in (True, False):
                with self.subTest(profile=profile, approve=accept):
                    seen = []

                    def sender(kind, index, name, payload=None):
                        if kind == "action" and name == "versionNegotiation":
                            payload = hello
                        if kind == "action" and name == "sendRequest":
                            payload = {**payload, "mimeType": "file/*"}
                            if profile == "mishare":
                                payload["taskId"] = payload["id"]
                        return engine.wire(kind, index, name, payload)

                    def inspect(raw):
                        frame = engine.parse_wire(raw)
                        seen.append(frame)
                        return frame

                    with patch.object(rx, "wire", sender), patch.object(rx, "parse_wire", inspect):
                        await rx.ReceiveIntegrationTests().transfer(
                            early_version=True, version_index=0, udp_probes=False, decision=accept,
                            numbered_entries=profile == "mishare",
                            sender="AB0123456789CDEF", handshake_deadline=3)
                    self.assertEqual(seen[0][:3], ("ack", 0, "versionNegotiation"))
                    self.assertEqual(seen[0][3]["version"], 1)
                    if accept:
                        self.assertEqual(seen[1][:3], ("ack", 1, "sendRequest"))
                        self.assertTrue(any(f[2] == "status" and f[3].get("type") == 1 for f in seen))

    async def test_vivo_entry_shapes(self):
        # File and content URI branches of ChunkedFile. Model the names
        # separately from the common control test, which uses flat entries.
        for member in ("/storage/emulated/0/Download/demo.txt", "content://media/external/42/demo.txt"):
            with self.subTest(member=member), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                dest = root / "received"
                dest.mkdir()
                saved = []

                async def chunks():
                    yield zipped([(member, b"demo")], descriptor=True)

                with self.assertRaisesRegex(ValueError, "Unsafe archive path"):
                    await engine.receive_archive(chunks(), root / "in.zip", dest, 1, 4,
                                                 lambda *_: None, saved)
                self.assertEqual(saved, [])
                self.assertEqual(list(dest.iterdir()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
