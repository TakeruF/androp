# SPDX-License-Identifier: GPL-3.0-only
"""Narrow checks of pinned, local MiShare/MiConnect instructions. No APK execution."""
import hashlib
from pathlib import Path
import struct
import sys
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/research/xiaomi-lyra-route"), str(ROOT / "Sources")]
try:
    import package_history as history
    import lyra_channel
finally:
    del sys.path[:2]


def sample(entry):
    path, _, digest = entry
    apk = ROOT / "build" / path
    if not apk.is_file():
        raise unittest.SkipTest(f"local sample unavailable: {path}")
    if hashlib.sha256(apk.read_bytes()).hexdigest() != digest:
        raise ValueError(f"unexpected sample: {path}")
    with ZipFile(apk) as archive:
        return archive.read("classes.dex")


def word(dex, at):
    return struct.unpack_from("<I", dex, at)[0]


def string(dex, index):
    at = word(dex, word(dex, 60) + 4 * index)
    # The referenced class descriptors, method names and literals are short ASCII.
    size = dex[at]
    if size >= 128 or dex[at + 1 + size] != 0:
        raise ValueError("unexpected DEX string")
    return dex[at + 1:at + 1 + size].decode("ascii")


def operand(dex, at):
    return struct.unpack_from("<H", dex, at + 2)[0]


def member(dex, at):
    # Only iget-object and method calls at the reviewed instruction boundaries.
    op = dex[at]
    if op not in (0x54, 0x6e, 0x70, 0x71, 0x72, 0x74):
        raise ValueError(f"unexpected DEX opcode at {at:#x}")
    table = word(dex, 84 if op == 0x54 else 92)
    owner, _, name = struct.unpack_from("<HHI", dex, table + 8 * operand(dex, at))
    return string(dex, word(dex, word(dex, 68) + 4 * owner)) + "." + string(dex, name)


class MiShareCallSites(unittest.TestCase):
    def test_destination_from_share_task_and_sdk_across_versions(self):
        # const-string for the task's service, then ServiceName.toMergeString code_item.
        entries = (*history.STANDALONE, *history.ROM, history.K90)
        sites = ((0x3151A8, 0x2BE268), (0x340F08, 0x2C8618), (0x5201A8, 0x3EDA2C),
                 (0x40BE8C, 0x2B93C4), (0x35664C, 0x2D9808), (0x510D98, 0x3E19D8),
                 (0x510D98, 0x3E19D8))
        for entry, (task, merge) in zip(entries, sites, strict=True):
            with self.subTest(apk=entry[0]):
                dex = sample(entry)
                package = entry[1]
                start = merge + 16
                self.assertEqual(member(dex, start), "Lcom/xiaomi/continuity/ServiceName;.packageName")
                self.assertEqual(member(dex, start + 28), "Lcom/xiaomi/continuity/ServiceName;.name")
                self.assertEqual([dex[x] for x in (package, start + 4, task)], [0x1a] * 3)
                apple, separator, service = (string(dex, operand(dex, x)) for x in (package, start + 4, task))
                android = (history.ANDROID + separator + service).encode()
                self.assertEqual(lyra_channel._SERVICE, android)
                self.assertEqual(set(lyra_channel._RECEIVE_SERVICES),
                                 {android, (apple + separator + service).encode()})

    def test_service_separator_reaches_native_client_and_listener(self):
        # MiConnect in the K90 OTA, not MiShare's SDK wrapper or a log string.
        dex = sample(("k90-ota/mi_connect_service.apk", None, history.K90_CONNECT))
        service = "Lcom/xiaomi/continuity/ServiceName;."
        native = "Lcom/xiaomi/continuity/nativelib/ContinuityConnectionManagerNative;.native"
        self.assertEqual(member(dex, 0x2C9738), service + "packageName")
        self.assertEqual(dex[0x2C9708:0x2C970A], b"\x1a\x01")
        self.assertEqual(string(dex, operand(dex, 0x2C9708)), ":")
        self.assertEqual(member(dex, 0x2C9748), service + "name")
        for at in (0x2C973C, 0x2C9742, 0x2C974C):
            self.assertEqual(member(dex, at), "Ljava/lang/StringBuilder;.append")
        # The merged service is the second argument on create, first on register.
        for at, register, shift, call in ((0x2C5D02, 0, 4, "CreateChannel"),
                                          (0x2C6112, 3, 0, "RegisterChannelListener")):
            self.assertEqual(member(dex, at), service + "toMergeString")
            self.assertEqual(dex[at + 6:at + 9], bytes([0x0c, register, 0x71]))
            self.assertEqual((dex[at + 12] >> shift) & 15, register)
            self.assertEqual(member(dex, at + 8), native + call)

    def test_ready_channel_dispatch_differs_between_mist_and_5x(self):
        # 4.13.7 jumps straight to the first file on this branch.
        mist = sample(history.ROM[1])
        self.assertEqual(member(mist, 0x1F595A), "Lb3/k;.U")
        self.assertEqual(member(mist, 0x1F45EA), "Lb3/k;.r")
        # 5.x has two paths even when the transfer channel is already ready.
        for entry, callback, wrapper, send, predicate, first in (
            (history.K90, 0x1CB454, 0x1CAF88, 0x1C9C18, "U", "V"),
            (history.STANDALONE[2], 0x1D01D8, 0x1CFCEC, 0x1CE97C, "V", "W"),
        ):
            with self.subTest(apk=entry[0]):
                dex = sample(entry)
                self.assertEqual(member(dex, callback + 0x44), "LT1/I;.d")
                self.assertEqual(member(dex, callback + 0x9A), "LT1/l;." + predicate)
                # if-eqz skips the second handshake. Otherwise l0(false, runnable).
                self.assertEqual(dex[callback + 0xA2:callback + 0xA6], bytes.fromhex("38031100"))
                self.assertEqual(dex[callback + 0xBA:callback + 0xBC], b"\x12\x03")
                self.assertEqual(member(dex, callback + 0xBC), "LT1/G;.l0")
                self.assertEqual(member(dex, callback + 0xC8), "LT1/l;." + first)
                self.assertEqual(member(dex, wrapper + 0x68), "LT1/l;." + ("S" if predicate == "U" else "T"))
                self.assertEqual(member(dex, send + 0x32), "LT1/l;." + predicate)
                self.assertEqual(member(dex, send + 0x58), "LT1/H;.a")
                self.assertEqual(member(dex, send + 0x72), "LI1/l;.f")

    def test_apple_and_file_type_predicates_for_second_offer(self):
        for entry, selector, apple, mime, callback, first in (
            (history.K90, 0x1C89F4, 0x45E808, 0x1CC468, 0x1CA810, "V"),
            (history.STANDALONE[2], 0x1CD6EC, 0x46ADB0, 0x1D11EC, 0x1CF574, "W"),
        ):
            with self.subTest(apk=entry[0]):
                dex = sample(entry)
                self.assertEqual(member(dex, selector + 0x1C), "Ld2/i;.x")
                self.assertEqual(member(dex, apple - 12), "Ld2/i;.w")
                models = {operand(dex, apple + 16 + 8 * i) for i in range(7)}
                self.assertEqual(models, set(range(11, 18)))
                self.assertIn(lyra_channel._MACBOOK, models)
                self.assertEqual(member(dex, selector + 0x52), "Ljava/util/stream/Stream;.allMatch")
                self.assertEqual(member(dex, selector - 0xA0), "LU1/b;.e")
                self.assertEqual([string(dex, operand(dex, mime + i)) for i in (0x24, 0x34)],
                                 ["image/*", "video/*"])
                self.assertEqual(member(dex, callback), "LT1/l;." + first)

    def test_normal_receipt_builds_immediately_after_id_wifi_sets_action(self):
        builder = ("Lcom/miui/mishare/message/proto/FileSendCompleteResponseOuterClass"
                   "$FileSendCompleteResponse$Builder;.")
        for entry, normal, wifi in ((history.K90, 0x1C5AD6, 0x1C6B7A),
                                    (history.STANDALONE[2], 0x1CA6EE, 0x1CB7AA)):
            with self.subTest(apk=entry[0]):
                dex = sample(entry)
                self.assertEqual(member(dex, normal), builder + "setRequestId")
                self.assertTrue(member(dex, normal + 8).endswith(";.build"))
                self.assertEqual(member(dex, wifi), builder + "setRequestId")
                self.assertEqual(string(dex, operand(dex, wifi + 8)), "wifi")
                self.assertEqual(member(dex, wifi + 12), builder + "setAction")
