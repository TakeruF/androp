# SPDX-License-Identifier: GPL-3.0-only
"""Offline peer-ID review. Read pinned APKs, never run them. See peer-id.md."""
import asyncio
import base64
from contextlib import contextmanager
import hashlib
import io
from pathlib import Path, PurePosixPath
import plistlib
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import package_history as history

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "Sources"), str(ROOT / "tests")]
import lyra_advertise as ad
import lyra_channel as channel
import lyra_receive as rx
import lyra_transfer as tx
from lyra_channel import LyraChannel, LyraChannelError, fields, pb
from test_lyra_channel import pair, ShareClient

IDS = ("com.takeruf.anDrop", "com.takeruf.anDrop.beta")
SERVICE = "miLyraShareTransfer"
APPLE = (history.APPLE + ":" + SERVICE).encode()
ANDROID = (history.ANDROID + ":" + SERVICE).encode()
CONFIRM = "com/xiaomi/continuity/channel/ConfirmInfoV2."
CONNECT = ("k90-ota/mi_connect_service.apk", None, history.K90_CONNECT)

# classes.dex byte offsets. Registration literal, receive factory code_item,
# proxy constructor call, listener registration call, predicate code_item,
# server predicate call, server result dispatch, WLAN client callback code_item.
K90 = (0x3AD8A6, 0x1C7C00, 0x1A58B4, 0x1A5962, 0x394020, 0x1A1F9C, 0x1A2140, 0x1A49BC)
SITES = (
    (history.ROM[0], (0x2966B0, 0x13F38C, 0x45D544, 0x45D5D6, 0x286E28, 0x45A0C0, 0x45A1E8, 0x45C6F8)),
    (history.STANDALONE[0], (0x29B37C, 0x48BD0C, 0x456C38, 0x456CCA, 0x286E4C, 0x453584, 0x453712, 0x455DEC)),
    (history.STANDALONE[1], (0x2A558C, 0x4B0E78, 0x47BA90, 0x47BB22, 0x290FDC, 0x4783F4, 0x478582, 0x47AC30)),
    (history.ROM[1], (0x2B1A3E, 0x14D2E0, 0x48F224, 0x48F2B6, 0x29C80C, 0x48BAE4, 0x48BC72, 0x48E360)),
    (history.K90, K90), (history.ROM[2], K90),
    (history.STANDALONE[2], (0x3B9776, 0x1CC8BC, 0x1A97F8, 0x1A98A6, 0x39F230, 0x1A5B68, 0x1A5D14, 0x1A8830)),
)
WLAN = (0x45D1D2, 0x4568C6, 0x47B71E, 0x48EE96, 0x1A5532, 0x1A5532, 0x1A945E)


def sample(entry, name="classes.dex"):
    path = history.BUILD / entry[0]
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != entry[2]:
            raise ValueError(f"unexpected sample: {path.name}")
        with ZipFile(source) as archive:
            return archive.read(name)


def word(data, at):
    return struct.unpack_from("<I", data, at)[0]


class Dex:
    """Only the reviewed instructions and short ASCII operands in these APKs."""
    def __init__(self, data):
        self.data = data
        self.offsets = {}
        for i in range(word(data, 96)):
            pos = word(data, word(data, 100) + i * 32 + 24)
            if not pos:
                continue

            def read():
                nonlocal pos
                value = 0
                for shift in range(0, 35, 7):
                    byte = data[pos]
                    pos += 1
                    value |= (byte & 127) << shift
                    if byte < 128:
                        return value
                raise ValueError("bad class_data")

            static, instance, direct, virtual = read(), read(), read(), read()
            for _ in range(2 * (static + instance)):
                read()
            for count in (direct, virtual):
                index = 0
                for _ in range(count):
                    index += read()
                    read()  # access flags
                    address = read()
                    if address:
                        self.offsets[address] = index

    def index(self, at):
        return struct.unpack_from("<H", self.data, at + 2)[0]

    def string(self, index):
        d = self.data
        p = word(d, word(d, 60) + index * 4)
        if d[p] >= 128 or d[p + 1 + d[p]]:
            raise ValueError("not a short DEX string")
        return d[p + 1:p + 1 + d[p]].decode("ascii")

    def literal(self, at):
        if self.data[at] != 0x1A:
            raise ValueError(f"expected const-string at {at:#x}")
        return self.string(self.index(at))

    def symbol(self, index, table=92):
        owner, _, name = struct.unpack_from("<HHI", self.data, word(self.data, table) + index * 8)
        descriptor = self.string(word(self.data, word(self.data, 68) + owner * 4))
        return descriptor[1:-1] + "." + self.string(name)

    def member(self, at):
        op = self.data[at]
        if op not in (*range(0x6E, 0x73), *range(0x74, 0x79), 0x52, 0x54, 0x59, 0x5B):
            raise ValueError(f"unexpected opcode at {at:#x}")
        return self.symbol(self.index(at), 84 if op < 0x60 else 92)

    def method(self, at):
        return self.symbol(self.offsets[at])

    def end(self, at):
        return at + 16 + 2 * word(self.data, at + 12)


class Stock(unittest.TestCase):
    def test_ordinary_server_and_wlan_client(self):
        for (entry, sites), wlan in zip(SITES, WLAN, strict=True):
            reg, factory, ctor, listen, gate, call, dispatch, client = sites
            with self.subTest(apk=entry[0]):
                raw = sample(entry)
                d = Dex(raw)
                self.assertEqual(d.literal(reg), SERVICE)
                self.assertEqual(d.literal(factory + 16), "miShareBasic")
                self.assertEqual(d.member(factory + 20), "java/lang/String.equals")
                # if-eqz skips the basic-channel constructor and returns the direct listener.
                self.assertEqual(raw[factory+28:factory+32], bytes.fromhex("38001100"))
                direct = d.member(factory + 0x42).split(".")[0]
                self.assertTrue(d.method(ctor - 0x18).startswith(direct + "."))
                self.assertEqual(d.method(listen - 0x32), direct + ".f")
                self.assertEqual(d.member(listen), d.member(reg + 12))
                server = max(at for at in d.offsets if at <= call)
                self.assertEqual(d.method(server), d.member(ctor).split(".")[0] + ".onChannelConfirmV2")
                self.assertLess(dispatch, d.end(server))
                self.assertEqual(d.index(call), d.offsets[gate])
                self.assertEqual(d.member(gate + 16), CONFIRM + "getAppPackage")
                self.assertEqual(d.member(gate + 24), CONFIRM + "getDevicePlatformType")
                self.assertEqual(raw[gate+22:gate+24], b"\x0c\x00")
                self.assertEqual(raw[gate+30:gate+32], b"\x0a\x07")
                # The non-Apple tests require other platforms, so neither
                # contributes a true result for a Darwin peer.
                self.assertEqual(raw[gate+44:gate+72], bytes.fromhex(
                    "12021213380106003337040001312802012112243347040001342802"))
                self.assertEqual(d.member(gate + 0x4A), "android/text/TextUtils.isEmpty")
                prefix = d.literal(gate + 0x56)
                self.assertEqual(prefix, history.APPLE)
                self.assertEqual(d.member(gate + 0x5A), "java/lang/String.startsWith")
                # v0.startsWith(v5), false on empty, mismatch or v7 != 5.
                self.assertEqual(raw[gate+0x4E:gate+0x58], bytes.fromhex("00000a0539050f001a05"))
                self.assertEqual(raw[gate+0x5E:gate+0x72], bytes.fromhex(
                    "50000a0038000700125033070400013728020127"))
                self.assertIn(raw[gate+0xBE:d.end(gate)], (
                    bytes.fromhex("39010600390404003807030001320f02"),
                    bytes.fromhex("39010800390406003807030028020f020f03")))
                # False -> const/16 v0, 888 -> goto -> if-nez v0 (skip acceptance).
                self.assertEqual(raw[call+6:call+17], bytes.fromhex("0a00390005001300780328"))
                target = call + 16 + 2 * raw[call + 17]
                self.assertEqual(raw[target:target+2], b"\x39\x00")
                self.assertEqual(raw[dispatch+5], 0)  # v0 is the final argument
                for app in (*IDS, "", "x" * 127, "x" * 128):
                    self.assertFalse(app.startswith(prefix))

                # The opposite direction stores ConfirmInfoV2, logs, then calls
                # the same manager with a literal zero. No synthetic approval.
                self.assertEqual(d.literal(entry[1]), history.APPLE)
                self.assertTrue(raw[wlan-20:wlan-16] == bytes.fromhex("13038000")
                                or raw[wlan-16:wlan-12] == bytes.fromhex("13058000"))
                self.assertEqual(d.member(wlan).split(".")[0], d.method(client).split(".")[0])
                self.assertTrue(d.method(client).endswith("$b.onChannelConfirmV2"))
                self.assertTrue(d.literal(client + 0x22).startswith("wlanConnect()"))
                result = d.end(client) - 20
                self.assertEqual(d.member(result), d.member(dispatch))
                self.assertEqual(raw[result-2:result+2], bytes.fromhex("12046e30"))
                self.assertEqual(raw[result+4:result+6], bytes.fromhex("5304"))
                # Walk instruction boundaries. Unexpected opcodes (including
                # conditionals) require review before accepting another build.
                widths = {0x0C: 2, 0x0E: 2, 0x12: 2, 0x1A: 4, 0x22: 4, 0x54: 4,
                          0x5B: 4, 0x6E: 6, 0x70: 6, 0x71: 6}
                a = client + 16
                while a < d.end(client):
                    if widths[raw[a]] == 6:
                        self.assertFalse(d.member(a).startswith(CONFIRM))
                        self.assertNotEqual(d.index(a), d.offsets[gate])
                    a += widths[raw[a]]
                self.assertEqual(a, d.end(client))

    def test_miconnect_callback_fields(self):
        d = Dex(sample(CONNECT))
        app = "com/xiaomi/continuity/netbus/appinfo/AppInfo."
        self.assertEqual(d.member(0x2C4FAA).split("/")[-1], "ConfirmInfoInner.getAppInfo")
        self.assertEqual(d.member(0x2C4FB2), app + "getAppId")
        self.assertEqual(d.member(0x2C4FD2), app + "getPlatformType")
        self.assertEqual(d.data[0x2C4FB8:0x2C4FBA], b"\x0c\x07")
        self.assertEqual(d.data[0x2C4FD8:0x2C4FDA], b"\x0a\x09")
        self.assertEqual(d.index(0x2C4FFC), d.offsets[0x2CD214])
        self.assertEqual(d.data[0x2C4FFC:0x2C5002], bytes.fromhex("760bfc4a0400"))
        for put, get, field in ((0x2CD232, 0x2CD030, "mAppPackage"),
                                (0x2CD23A, 0x2CCFD0, "mDevicePlatformType")):
            self.assertEqual(d.member(put), CONFIRM + field)
            self.assertEqual(d.member(get), CONFIRM + field)
        self.assertTrue(d.member(0x2C501A).endswith(".onChannelConfirmV2"))
        share = Dex(sample(history.K90))
        for at, field in ((0x3E4F88, "mAppPackage"), (0x3E4F28, "mDevicePlatformType")):
            self.assertEqual(share.member(at), CONFIRM + field)
        self.assertTrue(share.member(0x1ABA40).endswith("/ChannelListener.onChannelConfirmV2"))
        self.assertTrue(share.member(0x1ABACE).endswith("/ExpressChannelManager.confirmChannel"))
        self.assertTrue(share.member(0x1A503A).endswith("/ClientChannelOptionsV2.setUserData"))
        self.assertTrue(share.member(0x1A56EC).endswith("/DeviceManager.getDeviceInfo"))

    def test_k90_user_info_in_both_directions(self):
        so = sample(CONNECT, "lib/arm64-v8a/libmicontinuity.so")
        self.assertTrue(so.startswith(b"UserInfoProto.UserInfo.appId\0", 0xFC0E2))
        self.assertTrue(so.startswith(b"setAppId\0", 0x11F773))
        self.assertTrue(so.startswith(b"setPlatformType\0", 0x1858E3))
        self.assertTrue(so.startswith(b"ChannelClientHandler21HandleConfirmRequired",
                                      0x246BB0 + len(b"NSt6__ndk110__function6__funcIZN4lyra10continuity7channel20")))
        # AArch64 instructions from the reviewed serializer, decoder and two
        # callback paths. No load, execution or modification of the library.
        for at, expected in (
            (0x705800, 0x940264E7), (0x79EBB0, 0x52800108),  # varint tag 8 (field 1)
            (0x70581C, 0xF0FFCFA3), (0x705820, 0x91038863),  # &UserInfo.appId
            (0x705838, 0x52800041),  # appId field 2
            (0x7055F0, 0xB9004A80), (0x7A38EC, 0x7100491F),  # parse tag 8, compare tag 18
            (0x704508, 0xF9400BE8), (0x70450C, 0x91001260),  # +16 -> +4
            (0x704510, 0xB9404BE9), (0x70451C, 0xB9008669),  # +72 -> +132
            (0x704514, 0x52800FE2), (0x70452C, 0x9403277B), (0x7CE320, 0x14001018),  # 127, strncpy
            (0x68D0E4, 0x9401DCFA),  # server -> decoder at 7044cc
            (0x68A580, 0x9404DE63), (0x7C1F18, 0x17FD096D),  # client -> same
            (0x68D100, 0x9404AFAB), (0x68A59C, 0x9404BA84),  # both copy AppInfo
            (0x531D10, 0x910142E1), (0x531D74, 0xB940D2E3),  # JNI app ID and platform
            (0x615A9C, 0x52800041), (0x615AC4, 0x52800061),  # request 2, 3
            (0x615FF4, 0x94061952), (0x79C540, 0x52800041),  # response 2
            (0x5DAC34, 0xB4000048), (0x5DAC40, 0x34000368),  # length, status
        ):
            self.assertEqual(word(so, at), expected, hex(at))
        # PLT entry -> JUMP_SLOT -> symbol name, specific to this ELF64 sample.
        self.assertEqual(word(so, 0x7D2384), 0xF9437E11)
        self.assertEqual(word(so, 0xF3FC0), 0x8306F8)
        index = word(so, 0xF3FCC)
        section = word(so, 40)
        tables = range(section, section + 64 * struct.unpack_from("<H", so, 60)[0], 64)
        dynsym, = (off for off in tables if word(so, off + 4) == 11)
        strings = word(so, section + 64 * word(so, dynsym + 40) + 24)
        self.assertTrue(so.startswith(b"strncpy\0", strings + word(so, word(so, dynsym + 24) + 24 * index)))

    def test_mishare_sdk_handoff_is_native(self):
        # Evidence of the intermediate SDK layer, not proof that it preserves
        # these fields for every transport or accepts a particular peer.
        for entry, _ in SITES:
            with self.subTest(apk=entry[0]):
                sdk = sample(entry, "lib/arm64-v8a/libmicontinuity_sdk.so")
                express = sample(entry, "lib/arm64-v8a/libmiexpress-jni.so")
                for field in (b"mAppPackage", b"mDevicePlatformType", b"mSystemData"):
                    self.assertTrue(field + b"\0" in sdk, field)
                for method in (b"getAppPackage", b"getDevicePlatformType", b"getUserData"):
                    self.assertTrue(method + b"\0" in express, method)

    def test_business_fields(self):
        for entry, reason, listing in (
            (history.ROM[0], 0x1EAEB4, 0x140D1A),
            (history.STANDALONE[0], 0x490798, 0x48D686),
            (history.STANDALONE[1], 0x149268, 0x4B27F2),
            (history.ROM[1], 0x1F3CD0, 0x14BA4C),
            (history.K90, 0x1C9380, 0x1C6214),
            (history.STANDALONE[2], 0x1CE0E4, 0x1CAE3C),
        ):
            with self.subTest(apk=entry[0]):
                d = Dex(sample(entry))
                self.assertTrue(d.member(reason).endswith("$FileSendRequestResponse.getRejectReason"))
                self.assertTrue(d.member(listing).endswith("$FileSendRequest.getFileInfoList"))
        d = Dex(sample(history.K90))
        self.assertTrue(d.member(0x1C5B68).endswith("$FileSendRequest.getVersion"))
        self.assertIn("not support tapData", d.literal(0x1C5B76))
        self.assertTrue(d.member(0x1C5C06).endswith("$FileSendRequest.getPkgName"))
        self.assertTrue(d.member(0x1C5C42).endswith("/TapRecvData.<init>"))


ENGINE = "/fixture.app/Contents/Resources/Engine/anDropEngine"


@contextmanager
def synthetic_host(app, executable=ENGINE):
    """Exercise bundle_id() against memory only. Never open a real plist."""
    class MemoryPath(PurePosixPath):
        def open(self, mode):
            if str(self) != "/fixture.app/Contents/Info.plist" or mode != "rb":
                raise AssertionError("unexpected metadata lookup")
            return io.BytesIO(plistlib.dumps({"CFBundleIdentifier": app}))

    host = SimpleNamespace(frozen=True, executable=executable)
    with patch.object(channel, "Path", MemoryPath), patch.object(channel, "sys", host):
        yield


class Observer(LyraChannel):
    """Pass through the Mac's actual messages. Inspect only public metadata."""
    async def _sync(self, server, device):
        self.device = fields(device)
        await super()._sync(server, device)

    async def _write_logical(self, kind, payload):
        if kind == 5:
            self.route = fields(payload)
        if kind in (1, 2):
            self.service = fields(payload)
        await super()._write_logical(kind, payload)


class Phone(ShareClient):
    """A synthetic Android endpoint on two queues, not a MiShare implementation."""
    async def _sync(self, server, device):
        await super()._sync(server, pb((2, b"01020304"), (5, 1), (6, b"Fixture")))

    async def _service(self, server, identity):
        await super()._service(server, pb((2, b"local.fixture.phone"), (5, fields(identity)[5])))


class Synthetic(unittest.IsolatedAsyncioTestCase):
    async def test_frozen_identity_boundaries(self):
        max_id = (IDS[0] + ".").ljust(127, "x")
        for app in (*IDS, max_id):
            with self.subTest(app=app), synthetic_host(app):
                self.assertEqual(channel.bundle_id(), app)
                self.assertEqual(channel.bundle_id(app), app)

        for app, executable, override in (
            (IDS[1], "/fixture.app/Contents/Elsewhere/anDropEngine", None),
            (max_id + "x", ENGINE, None),
            (IDS[1], ENGINE, IDS[0]),
            (IDS[0], ENGINE, IDS[1]),
        ):
            with self.subTest(app=app, executable=executable, override=override), synthetic_host(app, executable):
                with self.assertRaises(ValueError):
                    channel.bundle_id(override)
                for start in (LyraChannel.open, LyraChannel.accept):
                    with self.subTest(direction=start.__name__):
                        link, _ = pair()
                        async with asyncio.timeout(3):
                            with self.assertRaises(LyraChannelError) as error:
                                await start(link, bundle_id=override)
                        self.assertEqual(error.exception.stage, "lyra_sync")
                        self.assertFalse(error.exception.service_negative)
                        self.assertFalse(link.sent)

    async def test_runtime_id_and_route_both_directions(self):
        for app in IDS:
            for incoming in (False, True):
                with self.subTest(app=app, incoming=incoming), synthetic_host(app):
                    self.assertEqual(channel.bundle_id(), app)
                    name = "共有 Mac"
                    left, right = pair()
                    device = "A1B2C3D4"
                    async with asyncio.timeout(3):
                        if incoming:
                            peer, mac = await asyncio.gather(
                                Phone.open(left), Observer.accept(right, name=name, device_id=device))
                            self.assertEqual(peer.negotiated[4], APPLE)
                            self.assertEqual(peer.service_reply, mac.service)
                            self.assertEqual((mac.service[1], mac.service[3]), (0, 1))
                            identity = fields(mac.service[2])
                        else:
                            # Loopback receiver only captures the request. It does not
                            # emulate the phone's allowlist or a file decision.
                            mac, _ = await asyncio.gather(
                                Observer.open(left, name=name, device_id=device), LyraChannel.accept(right))
                            self.assertEqual(mac.service[2], ANDROID)
                            self.assertEqual((mac.service[4], mac.service[6]), (48, 128))
                            identity = fields(mac.service[3])
                    self.assertEqual(mac.route[4], APPLE if incoming else ANDROID)
                    self.assertEqual(mac.route[2], 48)
                    self.assertEqual(identity, {1: 5, 2: app.encode(), 5: channel._EXPRESS})
                    self.assertEqual(mac.device, {2: device.encode(), 5: 14, 6: name.encode()})
                    self.assertNotIn(app.encode(), mac.route[4])

    async def test_bad_source_and_destination_are_distinct(self):
        for wrong in ("", "local.fixture", "com.takeruf.anDrop."):
            with self.subTest(app=wrong), synthetic_host(wrong):
                left, _ = pair()
                with self.assertRaises(LyraChannelError) as error:
                    await LyraChannel.open(left)
                self.assertEqual(error.exception.stage, "lyra_sync")
                self.assertFalse(left.sent)

        # Only service requests from a synthetic peer. No change to agreement,
        # trust level or the system's file consent flow.
        class EndOfInput(Exception):
            pass

        class BoundaryPhone(Phone):
            async def _service(self, server, identity):
                if valid:
                    await ShareClient._service(self, server, pb((2, package), (5, channel._EXPRESS)))
                    return
                info = pb((1, 1), (2, package), (5, channel._EXPRESS))
                await self._write_logical(1, pb((1, 1), (2, destination), (3, info), (4, 48), (6, 128)))
                raise EndOfInput

        for size, destination, valid in ((0, APPLE, False), (1, APPLE, True), (127, APPLE, True),
                                         (128, APPLE, True), (129, APPLE, False), (12, ANDROID, False)):
            with self.subTest(size=size, destination=destination):
                package = b"x" * size
                left, right = pair()
                async with asyncio.timeout(3):
                    peer, mac = await asyncio.gather(BoundaryPhone.open(left), Observer.accept(right),
                                                     return_exceptions=True)
                if valid:
                    self.assertIsInstance(mac, Observer)
                    self.assertIsInstance(peer, BoundaryPhone)
                else:
                    self.assertIsInstance(peer, EndOfInput)
                    self.assertIsInstance(mac, LyraChannelError)
                    self.assertEqual(mac.stage, "lyra_service")

    async def test_file_offer_is_separate_from_app_info(self):
        # Stop immediately after building the offer, before any transport.
        class OfferBuilt(Exception):
            pass

        def stop(stage):
            self.assertEqual(stage, "lyra_express")
            raise OfferBuilt

        item = SimpleNamespace(size=0, metadata=lambda: pb((1, b"a.pdf"), (2, 0), (3, b"1")))
        for app in IDS:
            with synthetic_host(app), patch.object(tx, "business", wraps=tx.business) as capture:
                with self.assertRaises(OfferBuilt):
                    await tx.send_files(SimpleNamespace(name="Fixture"), None, None, None, [item], stop)
                capture.assert_called_once()
                args = capture.call_args.args
            branch, envelope = tx.parse_frame(tx.business(*args))
            self.assertEqual(branch, 2)
            message = fields(tx.value(envelope, 1))
            body = fields(message[2], repeated=(5,))
            self.assertEqual((message[1], message[3], body.get(14, 0)), (1, 1, 0))
            self.assertEqual((body[2], body[7], body[10]), (b"Fixture", b"android.intent.action.SEND", app.encode()))
            self.assertEqual(rx.manifest(body), rx.manifest({k: v for k, v in body.items() if k not in (7, 10)}))

    def test_advertisement_contains_device_and_label(self):
        raw = ad._txt(4567, "A1B2C3D4", "Mac 共有")
        txt = raw[1:1+raw[0]]
        self.assertTrue(txt.startswith(b"AppData="))
        data = base64.b64decode(txt[8:], validate=True)
        self.assertEqual(data[:7], bytes.fromhex("00000ea1b2c3d4"))
        self.assertEqual(data[7:11], bytes.fromhex("01018002"))
        self.assertEqual(data[12:12+data[11]], "Mac 共有".encode())
        self.assertEqual(data[-3:], b"\x25\x01\x01")
        for name in (*IDS, history.APPLE, history.ANDROID, SERVICE):
            self.assertNotIn(name.encode(), data)


if __name__ == "__main__":
    unittest.main()
