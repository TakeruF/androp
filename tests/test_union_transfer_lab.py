# SPDX-License-Identifier: GPL-3.0-only
import base64
import hashlib
import hmac
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import ClientSession, Fingerprint

from scripts.research.union_fixture_server import Session, fixture, serve
from scripts.research.union_lan_lab import Pair, UNION_UUID, lab_service, matches, uuid


class TransferLabTests(unittest.TestCase):
    def setUp(self):
        self.receiver = Session()
        key = self.receiver.public
        digest = hashlib.sha256(base64.b64decode(key)).digest()
        tag = int.from_bytes(digest[:2], "big") % 10000
        self.code = f"{tag:04d}00000001"
        self.status = dict(transferLab=1, key=key, state=0, mac="02:00:00:00:00:00")

    def test_only_explicit_transfer_advertisements(self):
        tag = self.code[:4]
        token = int(tag).to_bytes(2, "big")
        name = b"anDropXfer".ljust(16, b"\0") + b"\1"
        for key in ("011e", "0314", "038c"):
            mi = key == "011e"
            primary = token + bytes(4) if mi else b"AB" + tag.encode()
            response = bytes(8) + token if mi else b"01234567CD"
            model = uuid("ffff" if mi else "0000")
            fields = {uuid(key): primary, model: response + name}
            self.assertTrue(matches(self.code, [UNION_UUID], fields))
            self.assertFalse(matches(self.code, [], fields))
            other = f"{(int(tag)+1)%10000:04d}" + self.code[4:]
            self.assertFalse(matches(other, [UNION_UUID], fields))
            fields[model] = response + b"anDropLab".ljust(16, b"\0") + b"\1"
            self.assertFalse(matches(self.code, [UNION_UUID], fields))

    def test_rejects_busy_normal_and_mismatched_receivers(self):
        for change in (dict(state=1), dict(transferLab=None), dict(mac=""), dict(key="AA==")):
            with self.assertRaises(ValueError):
                Pair(self.code, self.status | change)
        with self.assertRaises(ValueError):
            Pair(str((int(self.code[0]) + 1) % 10) + self.code[1:], self.status)

    def test_one_time_handoff_fits_gatt(self):
        pair = Pair(self.code, self.status)
        raw = pair.offer("192.168.100.100", 65000, bytes(32))
        self.assertLessEqual(len(raw), 512)
        payload = json.loads(raw)
        self.assertNotIn(self.code.encode(), raw)
        for k, data in (("ssid", b"DIRECT-ab-Lab"), ("psk", b"test-fixture"),
                        ("mac", b"02:00:00:00:00:00")):
            self.assertEqual(self.receiver.crypt(payload["key"], base64.b64decode(payload[k])), data)
        shared = self.receiver.shared(payload["key"])
        auth = hmac.digest(shared, b"transfer-lab-v1/" + self.code.encode(), "sha256")
        message = "|".join(str(payload[k]) for k in ("ssid", "psk", "mac", "host", "port", "pin"))
        self.assertEqual(hmac.digest(auth, message.encode(), "sha256"), base64.b64decode(payload["proof"]))
        self.assertNotIn(pair.bearer.encode(), raw)


class ServiceSelectionTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def service():
        return SimpleNamespace(uuid=uuid("9955"), characteristics=[
            SimpleNamespace(uuid=uuid("9954"), properties=["read"]),
            SimpleNamespace(uuid=uuid("9953"), properties=["write"]),
        ])

    async def test_two_services_keep_read_and_write_together(self):
        other, lab = self.service(), self.service()
        for services in ([other, lab], [lab, other]):
            async def read(c):
                return b'{"transferLab":1}' if c is lab.characteristics[0] else b'{"state":0}'
            client = SimpleNamespace(services=services, read_gatt_char=read)
            status, write = await lab_service(client)
            self.assertEqual(status["transferLab"], 1)
            self.assertIs(write, lab.characteristics[1])

    async def test_ambiguous_lab_services_fail_closed(self):
        client = SimpleNamespace(services=[self.service(), self.service()],
                                 read_gatt_char=AsyncMock(return_value=b'{"transferLab":1}'))
        with self.assertRaises(ValueError):
            await lab_service(client)

    async def test_separate_incomplete_services_cannot_be_combined(self):
        read, write = self.service(), self.service()
        read.characteristics.pop()
        write.characteristics.pop(0)
        client = SimpleNamespace(services=[read, write], read_gatt_char=AsyncMock())
        with self.assertRaises(ValueError):
            await lab_service(client)
        client.read_gatt_char.assert_not_awaited()


class FixtureServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_refuse_custom_files_and_unpaired_lan(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                await serve(Path(root), "../file", b"x", None)
            with self.assertRaises(ValueError):
                await serve(Path(root), *fixture(False), None, host="192.168.1.2")
            self.assertFalse(list(Path(root).iterdir()))

    async def test_pinned_session_and_download_checks(self):
        async def handover(port, pin):
            base = f"https://127.0.0.1:{port}"
            auth = {"Authorization": "Bearer fixture"}
            async with ClientSession() as client:
                async def get(path, expected, headers=auth):
                    async with client.get(base + path, ssl=Fingerprint(pin), headers=headers) as resp:
                        self.assertEqual(resp.status, expected)
                        return await resp.read()

                await get("/websocket", 403, {})
                await get("/download", 403)
                async with client.ws_connect(base + "/websocket", ssl=Fingerprint(pin), headers=auth) as ws:
                    self.assertTrue((await ws.receive_str()).startswith("action:0:versionNegotiation?"))
                    await ws.send_str("ack:0:versionNegotiation")
                    task = json.loads((await ws.receive_str()).split("?", 1)[1])["taskId"]
                    path = "/download?taskId=" + task
                    await get("/websocket", 409)
                    await get(path, 403, {})
                    await get(path + "b", 403)
                    body = await get(path, 200)
                    await get(path, 403)
                    name, data = fixture(False)
                    with zipfile.ZipFile(io.BytesIO(body)) as archive:
                        self.assertEqual(archive.namelist(), [name])
                        self.assertEqual(archive.read(name), data)
                    await ws.send_str("action:2:status?" + json.dumps(dict(taskId=task, type=1)))
                    self.assertEqual(await ws.receive_str(), "ack:2:status")
        with tempfile.TemporaryDirectory() as root:
            self.assertTrue(await serve(Path(root), *fixture(False), handover, bearer="fixture"))
