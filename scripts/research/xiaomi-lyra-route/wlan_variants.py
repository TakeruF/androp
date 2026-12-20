# SPDX-License-Identifier: GPL-3.0-only
"""Offline checks for wlan-variants.md. SyntheticChecks needs no SDK samples.

StaticChecks reads pinned SDK bytes as data only. Synthetic replies go through
the current anDrop parser without network I/O, device data or channel creation.
"""

import base64
import hashlib
from pathlib import Path
import struct
import sys
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[3]
FRAMEWORKS = Path("/Applications/小米互联服务.app/Contents/Resources/hyperconnect-addon/frameworks")
sys.path[:0] = [str(ROOT / "Sources"), str(ROOT / "tests")]
from lyra_discovery import LyraWLAN, classify_lyra_mdns, lyra_wlan_candidate
from test_lyra_discovery import INSTANCE, name, packet, record
from test_lyra_apple import MI, txt as dns_txt

HEADER = bytes.fromhex("00 00 03 00 00 00 01")
BIT = bytes.fromhex("01 01 80")
SERVICE = bytes.fromhex("25 01 01")


def pinned(data, digest):
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected sample, expected SHA-256 {digest}")
    return data


def framework(name, digest):
    return pinned((FRAMEWORKS / f"{name}.framework" / "Versions/A" / name).read_bytes(), digest)


def word(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def dex_string(data, index):
    p = word(data, word(data, 60) + 4 * index)
    while data[p] & 128:  # skip ULEB128 UTF-16 length, ASCII names only
        p += 1
    return data[p + 1:data.index(0, p + 1)].decode("ascii")


def cmp_immediate(code):
    """AArch64 cmp w8, #imm {, lsl #12}."""
    if code & 0xFF8003FF != 0x7100011F:
        raise ValueError("unexpected cmp")
    return ((code >> 10) & 4095) << (12 if code & (1 << 22) else 0)


def connect(port):
    """Android GenerateConnectInfo, restricted to a uint16 server result."""
    return struct.pack(">BBBH", 10, 3, 1, port) if port else b""


def parse_connect(field):
    """One optional TLV in a fresh normal ad, excluding the rest of the header."""
    if field is None:
        return 0
    if len(field) < 3 or field[0] != 10 or field[1] != len(field) - 2:
        raise ValueError("missing flag or bad envelope")
    if not field[2] & 1:
        return 0
    if len(field) < 5:
        raise ValueError("short port")
    return int.from_bytes(field[3:5], "big")


def txt(medium, body, *extra, **options):
    fields = () if medium is None else (b"MediumType=" + medium,)
    return dns_txt(*fields, b"AppData=" + base64.b64encode(HEADER + body), *extra, **options)


class StaticChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.read_samples()
        except FileNotFoundError as exc:
            raise unittest.SkipTest(f"Optional SDK sample missing: {exc.filename}") from exc

    @classmethod
    def read_samples(cls):
        with zipfile.ZipFile(ROOT / "build/k90-ota/mi_connect_service.apk") as apk:
            cls.dex = pinned(apk.read("classes.dex"),
                             "33af1d0f03dae934131e4e95439eba2cf21633610e40d485c2b381128a18407e")
            cls.a = pinned(apk.read("lib/arm64-v8a/libmicontinuity.so"),
                           "37a67158cee923276fe51ceed5d9b88886f64e5a5a77e031e3404baac1adcb35")
        cls.m = framework("micontinuity_sdk",
                          "fce84d12b2b8507a73d0a6966d41677781b7a455821465af37cd26ce68c4d12f")
        cls.h = framework("HyperConnectSDK",
                          "40bc90f867b8f2a6ddb4f60ab24b9227ac6b0497720fdbe8ee26ab83c817aaf6")
        cls.e = framework("miexpress",
                          "660431606532e907a66694ee59af4b7e833f3f85a67b2c1214b7348253e6af98")

    def check_words(self, data, expected):
        for p, code in expected.items():
            self.assertEqual(word(data, p), code, hex(p))

    def test_wifi_monitor(self):
        d = self.dex
        for p, method in (
            (0x338262, "isWifiEnable"), (0x33827C, "buildWifiLan1Detail"),
            (0x338288, "addConnectNetworkInterface"), (0x3371DA, "addConnectNetworkInterface"),
            (0x3371E2, "removeConnectNetworkInterface"), (0x335F7C, "getWifiIpAddress"),
            (0x33D71C, "getWlanNetworkDetailInfo"), (0x33D416, "getByName"),
            (0x336E5E, "setConnected"), (0x336E6C, "put"), (0x334C4E, "x"),
            (0x336860, "addConnectNetworkInterface"),
        ):
            self.assertIn(d[p], (0x6E, 0x70, 0x71, 0x72))
            index = struct.unpack_from("<H", d, p + 2)[0]
            self.assertEqual(dex_string(d, word(d, word(d, 92) + index * 8 + 4)), method)
        for p, value in ((0x33D412, "wlan0"), (0x335F92, "0.0.0.0"), (0x334A3E, "isPrimary")):
            self.assertEqual(d[p], 0x1A)
            self.assertEqual(dex_string(d, struct.unpack_from("<H", d, p + 2)[0]), value)
        # const/16 and if-eqz in the primary/secondary split.
        self.assertEqual(struct.unpack_from("<8H", d, 0x334B38),
                         (0x13, 256, 0x638, 4, 0x101, 0x328, 0x113, 512))
        self.assertEqual(struct.unpack_from("<2H", d, 0x33826E), (0x13, 256))
        self.assertEqual(struct.unpack_from("<2H", d, 0x3371BC), (0x113, 256))

    def test_interface_to_txt(self):
        self.check_words(self.a, {
            0x51A524: 0xB90017E0, 0x51A5CC: 0xB94017E8, 0x51A638: 0xB9002348,
            0x5772D0: 0x3940A288, 0x5772D4: 0x34000328, 0x7CA9D0: 0xB9402299,
            0x7CA9D8: 0x17FD1EFE, 0x577320: 0xB9000019, 0x54A0A4: 0x54000100,
            0x54A0A8: 0xB9403AE0,
        })
        allowed = [cmp_immediate(word(self.a, p)) for p in range(0x7125D8, 0x712618, 8)]
        self.assertEqual(allowed, [32, 64, 128, 256, 8192, 16384, 32768, 1048576])
        self.assertEqual(self.a[0xF7273:0xF727F], b"MediumType=\0")
        self.assertIn(256, allowed)
        self.assertNotIn(512, allowed)
        # Resolve the DEX split independently of the native interface comparisons.
        for primary in (False, True):
            target = 0x334B38 if primary else 0x334B3C + 2 * struct.unpack_from("<h", self.dex, 0x334B3E)[0]
            key = struct.unpack_from("<H", self.dex, target + 2)[0]
            self.assertEqual(key in allowed, primary)

    def test_mac_channel_options(self):
        self.check_words(self.h, {
            0x949674: 0x3717FF00, 0x949664: 0x94000221,
            0x949F4C: 0x90001488, 0x949F50: 0x3DC14D00, 0x949F54: 0x3D802FE0,
            0x94A06C: 0xF9401108, 0x94A078: 0x9102C3E4, 0x94A088: 0xD63F0100,
        })
        self.assertEqual(struct.unpack_from("<4I", self.h, 0xBD9530), (128, 48, 0, 0))
        selector = struct.unpack_from("<Q", self.h, 0xE78E90)[0] & 0xFFFFFFFF
        self.assertEqual(self.h[selector:selector + 9], b"deviceId\0")
        self.assertEqual(struct.unpack_from("<Q", self.e, 0x8DBC8)[0], 0x1A870)
        self.check_words(self.e, {
            0x1A894: 0xAA0403F6, 0x1A954: 0x3DC002C0, 0x1A958: 0x3C9503A0,
            0x1AB7C: 0xF9401108, 0x1AB80: 0xD102C3A4, 0x1AB98: 0xD63F0100,
        })
        self.assertEqual(struct.unpack_from("<Q", self.m, 0x9CC828)[0], 0x38040)
        self.check_words(self.m, {
            0x3CBD0: 0x3DC00000, 0x3CBD4: 0x3D800100, 0x8F9A8: 0x97FFE00F,
            0x87A04: 0x94007D16, 0xA6E5C: 0x7100803F, 0xA6E60: 0x54000148,
            0xA6E8C: 0x1A9F0028, 0xA6E94: 0x1A880021, 0xA6E98: 0xB9000001,
        })
        # Two CMP/CSELs on the unsigned >32 branch of ToConnectionMediumType.
        keep = []
        for p in (0xA6E88, 0xA6E90):
            code = word(self.m, p)
            self.assertEqual(code & 0xFF8003FF, 0x7100003F)
            keep.append(((code >> 10) & 4095) << (12 if code & (1 << 22) else 0))
        self.assertEqual(keep, [262144, 128])
        self.assertNotIn(256, keep)

    def test_mac_network_card_option(self):
        # createWifiChannel clears both ends of the vector at options+0x30.
        self.check_words(self.h, {
            0x949F14: 0x9102C3F7, 0x949F34: 0x6F00E400,
            0x949F3C: 0x3C8282E0, 0x949F40: 0x3C8382E0,
        })
        self.check_words(self.e, {0x1A988: 0xA9387FBF, 0x1A990: 0xA94322D9})
        # The manager, logical connection and controller each have a separate vtable.
        for table, slot, target in ((0x9DD748, 0x18, 0x1279BC), (0x9DF178, 0x50, 0x144110),
                                    (0x9E5618, 0x20, 0x194994)):
            self.assertEqual(struct.unpack_from("<Q", self.m, table + slot)[0], target)
        self.check_words(self.m, {
            0x3CC04: 0xA9837F3F, 0x3CC0C: 0xA94322D7, 0x87C5C: 0x528000F5,
            0x8801C: 0xB9002014, 0x88020: 0xB9002815, 0x3B37E8: 0x940003F2,
            0x3B481C: 0x97F5B406, 0x3B48F8: 0xB900201B, 0x3B3B54: 0x9105E3E5,
            0x127BDC: 0x97FFCC25, 0x11B0AC: 0x940019E2, 0x1221C0: 0xF9402908,
            0x12D92C: 0x94002CAC, 0x1323A0: 0x94001A0D, 0x132440: 0x97FFBCFD,
            0x132688: 0xD63F0100, 0x194F24: 0x97FE3244, 0x195BD0: 0x9400473E,
            0x1A78EC: 0x7100015F, 0x1A7914: 0x52800013, 0x1A79B0: 0x71000D5F,
            0x196188: 0x34000115, 0x196190: 0x94003E30, 0x196194: 0x2943A728,
            0x19619C: 0x7A4812A4, 0x1961A0: 0x7A4912A4, 0x1961A4: 0x54000D61,
        })
        # MOVZ option keys at the two insertion sites, independent of the medium.
        keys = []
        for p in (0x3CD20, 0x3B3380, 0x3B3498, 0x3B3608, 0x3B375C):
            code = word(self.m, p)
            self.assertEqual(code & 0xFFE00000, 0x52800000)
            keys.append((code >> 5) & 65535)
            if p != 0x3CD20:
                self.assertEqual(word(self.m, p + 4), 0xB9002008)
        self.assertEqual(keys, [10000, 8, 9, 10, 11])
        self.assertNotIn(0, keys)  # GetNetcardMediumType looks up key 0, type 3.

    def test_mac_pair(self):
        self.assertEqual(struct.unpack_from("<Q", self.m, 0x9E93B8 + 0x98)[0], 0x1E0294)
        self.assertEqual(struct.unpack_from("<Q", self.m, 0x9E93B8 + 0x108)[0], 0x1E337C)
        supported = struct.unpack_from("<11I", self.m, 0x899A5C)
        self.assertTrue({128, 256, 512} <= set(supported))
        self.check_words(self.m, {
            0x50B988: 0x52802008, 0x50BD50: 0x52804008,  # 256 then 512
            0x10E93C: 0xB9406020, 0x10E9CC: 0xB90087E0,
            0x10E9D0: 0xB9406660, 0x10E9D8: 0xB9008BE0,
            0x10ABB4: 0xFC404280, 0x10ABB8: 0xFD000660,  # +4,+8 -> +8,+12
            0xFC03C: 0xB9400A80, 0xFC040: 0xB9000260, 0xF82A8: 0x91002283,
            0x1984E0: 0xF841C37C, 0x1984E4: 0x91009375, 0x198510: 0x6B1C017F,
            0x1961AC: 0xB8424F08, 0x196204: 0xB9001268, 0x19620C: 0xF8014268,
            0x131FA8: 0xA947A668, 0x131FAC: 0xB940010A, 0x131FB0: 0xB9008FEA,
            0x14BF2C: 0xB9400319, 0x14BF44: 0xAA1903E2, 0x1D3C44: 0x9401AF64,
        })

    def test_mac_wlan_scoring(self):
        # Controller vtable slots called by RequestByUserAndDeviceId.
        for slot, target in ((0xC0, 0x19E638), (0xD0, 0x198450), (0x48, 0x195B0C)):
            self.assertEqual(struct.unpack_from("<Q", self.m, 0x9E5618 + slot)[0], target)
        scores = dict(struct.iter_unpack("<II", self.m[0x865720:0x865750] + self.m[0x865A68:0x865A70]))
        self.assertEqual(scores, {8192: 99, 256: 97, 128: 95, 64: 93, 32768: 91, 16384: 89, 1048576: 87})

        # Only the final create comparison, after all preliminary filters.
        def beats(local, peer, best, card=0):
            return card in (0, local, peer) and scores.get(local, 0) > best
        for peer in (128, 256):
            self.assertTrue(beats(256, peer, 96))
            self.assertFalse(beats(256, peer, 97))
            self.assertFalse(beats(128, peer, 96))
        self.assertTrue(beats(256, 128, 0, 128))
        self.assertFalse(beats(256, 256, 0, 128))

    def test_server_and_advertising_keys(self):
        for data, a, b, c, d in (
            (self.a, 0x6056D0, 0x6056DC, 0x605A74, 0x605A80),
            (self.m, 0x1C244C, 0x1C2458, 0x1C2BF4, 0x1C2C00),
        ):
            self.assertEqual([cmp_immediate(word(data, p)) for p in (a, b, c, d)], [4, 128, 4, 128])
        self.check_words(self.a, {
            0x7C6BA8: 0x2A1F03E1, 0x7BAB24: 0x52800081, 0x608244: 0x34000669,
            0x6056E4: 0x794082B5, 0x6056F4: 0x52800CA1, 0x6056F8: 0x2A1503E2,
            0x605A94: 0x52800CA1, 0x605A98: 0x2A1F03E2, 0x71698C: 0xB9008509,
            0x56B498: 0x52800CA1, 0x56B4AC: 0x52807DC0, 0x56F9CC: 0x52807DC0,
            0x5723F8: 0xB9049D13, 0x578D7C: 0x34000140,
        })
        index = 0x3EE - 0x3E9
        jump = struct.unpack_from("<H", self.a, 0x209956 + 2 * index)[0]
        self.assertEqual(0x57204C + 4 * jump, 0x5723A4)
        self.check_words(self.m, {0x1C2460: 0x794052B5, 0x1C2470: 0x52800CA1, 0x1C2C18: 0x52800002})

    def test_local_port_reuse(self):
        # Local server bind only. No cached remote address or socket operations.
        self.check_words(self.a, {
            0x64174C: 0x48DFFF48, 0x641750: 0x340003C8, 0x641754: 0x794072A8,
            0x641758: 0x35000388, 0x64176C: 0x7900B3E8, 0x641778: 0x36F803A0,
            0x641780: 0x5400022C, 0x6417D4: 0x37F80740, 0x6417E8: 0x489FFF48,
            0x641870: 0x9102C260,
        })
        self.check_words(self.m, {
            0x7653C: 0x48DFFF08, 0x76540: 0x34000088, 0x7654C: 0x34000760,
            0x76564: 0x37F801C0, 0x76584: 0x489FFF00, 0x76644: 0x48DFFF01, 0x7664C: 0x941C80B0,
            0x76700: 0x37FFF296, 0x72514: 0x940011F2, 0x758F4: 0x79003260,
        })
        # Follow CBZ/CBNZ and sign-bit branches in each binary.
        for data, cached, requested, result, ordinary, success, retry_path, fail, error in (
            # On Android the cached-port failure falls through a logging block
            # (0x64177c..0x6417c4) before the ordinary bind at 0x6417c8.
            (self.a, 0x641750, 0x641758, 0x641778, 0x6417C8, 0x6417EC, 0x64177C, 0x6417D4, 0x6418BC),
            (self.m, 0x76540, 0x7654C, 0x76700, 0x76550, 0x76704, 0x76550, 0x76564, 0x7659C),
        ):
            def branch(p, value):
                code = word(data, p)
                sign_test = (code & 0x7E000000) == 0x36000000
                bits = 14 if sign_test else 19
                high = 1 << (bits - 1)
                delta = (((code >> 5) & (2 * high - 1)) ^ high) - high
                flag = value < 0 if sign_test else bool(value)
                return p + 4 * delta if flag == bool(code & (1 << 24)) else p + 4

            self.assertEqual(branch(cached, 0), ordinary)
            self.assertEqual(branch(cached, 4660), cached + 4)
            self.assertEqual(branch(requested, 4660), ordinary)
            self.assertNotEqual(branch(requested, 0), ordinary)
            self.assertEqual(branch(result, 0), success)
            self.assertEqual(branch(result, -1), retry_path)
            self.assertEqual(branch(fail, -1), error)

    def test_single_advertisement_port(self):
        for data, table, base, target in ((self.a, 0x2099B6, 0x59D50C, 0x59D5EC),
                                          (self.m, 0x85A2E4, 0x10B0B0, 0x10B2B0)):
            self.assertEqual(base + 4 * data[table + 10], target)
        self.check_words(self.a, {
            0x591614: 0x790483FF, 0x59D5F4: 0x91028103, 0x59E4CC: 0x37000068,
            0x59E4D8: 0xF1000C5F, 0x5986DC: 0x79414288, 0x5986E8: 0x79006268,
            0x5ECDC4: 0x94009986, 0x5FD0C8: 0x340001F7,
        })
        self.check_words(self.m, {
            0xF7818: 0x7903A3FF, 0x10B2B4: 0x91020263, 0x10D6AC: 0x37000068,
            0x10D6B8: 0xF1000C5F, 0xFC158: 0x79410288, 0xFC15C: 0x79006268,
            0x1984EC: 0x940166D9, 0x1984F0: 0x34000860, 0x1D3C14: 0x340001F4,
        })

    def test_exhaustive_unsigned_port_check(self):
        for data, p, empty in ((self.a, 0x6134C8, 0x340000E8), (self.m, 0x1F2128, 0x34000128)):
            load, skip, half, sub, mov, cmp, lo = struct.unpack_from("<7I", data, p)
            self.assertEqual((load, skip, half), (0x39402268, empty, 0x79406268))
            self.assertEqual((sub & ~0x3FFC00, mov & ~0x1FFFE0, cmp, lo),
                             (0x51000108, 0x52800009, 0x6B09011F, 0x1A9F27E0))
            delta, bound = (sub >> 10) & 4095, (mov >> 5) & 65535
            # ldrh -> sub w8 -> cmp -> cset lo, assuming a nonempty address.
            for port in range(65536):
                self.assertEqual(((port - delta) & 0xFFFFFFFF) < bound, 1 <= port <= 65534)


class SyntheticChecks(unittest.TestCase):
    def test_transition(self):
        # Group here is the server's already grouped value, never the raw TXT.
        # Assume an existing entry, successful ledger write/read and regeneration.
        port = 0
        states = []
        for transport, group, value in [(5, 128, 10), (4, 256, 11), (4, 128, 0),
                                        (4, 128, 0x1234), (5, 128, 0), (4, 128, 0)]:
            if (transport, group) == (4, 128):
                port = value
            states.append(connect(port))
        field = bytes.fromhex("0a 03 01 12 34")
        self.assertEqual(states, [b"", b"", b"", field, field, b""])
        self.assertEqual([parse_connect(f or None) for f in states], [0, 0, 0, 4660, 4660, 0])

    def test_missing_and_short(self):
        for field in (None, b"\x0a\x01\x00", b"\x0a\x03\x02\x12\x34", b"\x0a\x03\x01\0\0"):
            self.assertEqual(parse_connect(field), 0)
        for field in (b"\x0a\0", b"\x0a\x01\x01", b"\x0a\x02\x01\x12", b"\x0a\x03\x01\x12"):
            with self.assertRaises(ValueError):
                parse_connect(field)
        self.assertEqual(parse_connect(b"\x0a\x03\x03\x12\x34"), 4660)

    def test_picker_medium_and_port(self):
        # beta.2 took only 128 and included 65535. Keep those observations in
        # wlan-variants.md and exercise the current picker on the same replies.
        for medium in (b"128", b"256", b"4", b"512", b"8192"):
            for port in (0, 1, 1023, 1024, 4660, 65534, 65535):
                with self.subTest(medium=medium, port=port):
                    # The SDK omits the field for 0. Explicit zero is tested below.
                    reply = packet(answers=[txt(medium, BIT + SERVICE + connect(port))])
                    valid = medium in (b"128", b"256") and 1024 <= port <= 65534
                    expected = LyraWLAN(port, None, 120, 3) if valid else None
                    self.assertEqual(lyra_wlan_candidate(reply), expected)
                    self.assertEqual(classify_lyra_mdns(reply, detailed=True), "share_service")
                    facts = []
                    detail = classify_lyra_mdns(reply, detailed=True, picker=True, on_detail=facts.append)
                    self.assertEqual(detail, "share_wlan" if valid else "share_service")
                    self.assertEqual("lan_lyra_share_256_port_valid" in facts, medium == b"256" and valid)
                    self.assertEqual("lan_lyra_port_invalid" in facts, port in (1, 1023, 65535))

    def test_medium_spelling_and_optional_service_data(self):
        body = BIT + connect(4660)  # No 0x25 service data.
        for owner in (INSTANCE, MI):
            for medium in (b"0128", b"128\0", b"0256", b"00256\0"):
                with self.subTest(owner=owner, medium=medium):
                    reply = packet(additional=[txt(medium, body, owner=owner, ttl=7)])
                    self.assertEqual(lyra_wlan_candidate(reply), LyraWLAN(4660, None, 7, 3))
                    self.assertEqual(classify_lyra_mdns(reply, detailed=True, picker=True), "share_wlan")
                    self.assertEqual(classify_lyra_mdns(reply, detailed=True), "share_bitmap")
        for medium in (None, b"", b"+256", b"256 ", b"256\0x", b"256\0\0", b"2560", b"0x100"):
            with self.subTest(medium=medium):
                reply = packet(answers=[txt(medium, body)])
                self.assertIsNone(lyra_wlan_candidate(reply))
                self.assertEqual(classify_lyra_mdns(reply, detailed=True, picker=True), "share_bitmap")

    def test_no_cross_record_repair(self):
        srv = record(INSTANCE, 33, bytes.fromhex("00 00 00 00 12 34") + name(b"lab", b"local"))
        for medium in (b"128", b"256"):
            other = txt(medium, connect(4660))
            mi = txt(medium, connect(4660), owner=MI)
            for field in (b"", b"\x0a\x03\x01\0\0", b"\x0a\x03\x00\x12\x34",
                          b"\x0a\0", b"\x0a\x02\x01\x12", b"\x0a\x03\x01\x12"):
                incomplete = txt(medium, BIT + SERVICE + field)
                for case, answers in (("alone", (incomplete,)), ("SRV", (incomplete, srv)),
                                      ("port first", (other, incomplete)), ("port last", (incomplete, other)),
                                      ("other service", (incomplete, mi))):
                    with self.subTest(medium=medium, field=field, case=case):
                        reply = packet(answers=answers)
                        self.assertIsNone(lyra_wlan_candidate(reply))
                        self.assertNotEqual(classify_lyra_mdns(reply, detailed=True, picker=True), "share_wlan")

    def test_independent_replies(self):
        for medium in (b"128", b"256"):
            share = BIT + SERVICE
            good = connect(4660)
            for body, detail, expected in ((share, "share_service", None), (good, "connect_info", None),
                                           (share + good, "share_wlan", LyraWLAN(4660, None, 120, 3)),
                                           (share, "share_service", None)):
                with self.subTest(medium=medium, body=body):
                    reply = packet(answers=[txt(medium, body)])
                    self.assertEqual(lyra_wlan_candidate(reply), expected)
                    self.assertEqual(classify_lyra_mdns(reply, detailed=True, picker=True), detail)

    def test_missing_port_and_explicit_zero_are_distinct(self):
        for medium in (b"128", b"256"):
            for field, missing in ((b"", True), (b"\x0a\x03\x00\x12\x34", True), (b"\x0a\x03\x01\0\0", False)):
                with self.subTest(medium=medium, field=field):
                    reply = packet(answers=[txt(medium, BIT + SERVICE + field)])
                    facts = []
                    detail = classify_lyra_mdns(reply, detailed=True, picker=True, on_detail=facts.append)
                    self.assertEqual(detail, "share_service")
                    self.assertEqual(f"lan_lyra_share_{medium.decode()}_port_missing" in facts, missing)
                    self.assertEqual("lan_lyra_port_invalid" in facts, not missing)

    def test_ineligible_or_ambiguous_records(self):
        good = connect(4660)
        body = BIT + good
        for medium, other in ((b"128", b"256"), (b"256", b"128")):
            live = txt(medium, body)
            for item in (txt(medium, SERVICE + good), txt(medium, b"\x01\x01\x40" + SERVICE + good),
                         txt(medium, BIT + body), txt(medium, body + good),
                         txt(medium, body, b"MediumType"), txt(medium, body, b"mediumtype=" + medium),
                         txt(medium, body, b"MediumType=" + other), txt(medium, body, ttl=0)):
                with self.subTest(medium=medium, item=item):
                    reply = packet(answers=[item])
                    self.assertIsNone(lyra_wlan_candidate(reply))
                    self.assertNotEqual(classify_lyra_mdns(reply, detailed=True, picker=True), "share_wlan")
            for reply in (packet(answers=[live], flags=0), packet(answers=[live], flags=0x8600),
                          packet(authority=[live]), packet(answers=[live])[:-1],
                          packet(answers=[live], additional=[txt(medium, body, ttl=0)])):
                with self.subTest(medium=medium, reply=reply):
                    self.assertIsNone(lyra_wlan_candidate(reply))

    def test_classification_does_not_resolve_conflicting_txt(self):
        body = BIT + SERVICE + connect(4660)
        first = txt(b"256", body)
        copy = txt(b"256", body, ttl=7)
        self.assertEqual(lyra_wlan_candidate(packet(answers=[first], additional=[copy])),
                         LyraWLAN(4660, None, 7, 3))
        for other in (txt(b"128", body), txt(b"256", BIT + SERVICE + connect(4661))):
            for a, b in ((first, other), (other, first)):
                with self.subTest(a=a, b=b):
                    reply = packet(answers=[a], additional=[b])
                    self.assertEqual(classify_lyra_mdns(reply, detailed=True, picker=True), "share_wlan")
                    self.assertIsNone(lyra_wlan_candidate(reply))


if __name__ == "__main__":
    unittest.main()
