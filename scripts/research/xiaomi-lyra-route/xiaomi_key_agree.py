# SPDX-License-Identifier: GPL-3.0-only
"""Check two pinned SDKs as data and exercise Lyra key derivation offline.

No SDK execution, networking, credentials, actual peers or trust decisions.
The replay uses freshly generated keys. Never print the keys or comparison.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
from pathlib import Path
import secrets
import struct
import zipfile

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from xiaomi_discovery import ANDROID, MAC


def _expect(image: bytes, offset: int, *words: int) -> None:
    if not image.startswith(struct.pack(f"<{len(words)}I", *words), offset):
        raise ValueError(f"Unexpected SDK instruction at {offset:#x}")


def _mask_cases(image: bytes, android: bool) -> tuple[int, ...]:
    """Follow the level-48 jump table entry. Read immediates from MOVZ.

    Each binary has three tests, at +4 (bit 0), +0x81 and +0x80 on Mac,
    +4 (bit 0), +0x91 and +0x90 on Android. These inputs are *unknown*.
    Enumerate their possible results, never pick a policy for a live peer.
    """
    def immediate(pc: int) -> int:
        word, = struct.unpack_from("<I", image, pc)
        if word & 0xFFE00000 != 0x52800000:  # movz wD, #imm16
            raise ValueError(f"Unexpected authentication mask at {pc:#x}")
        return (word >> 5) & 0xFFFF

    slot = (48 - 16) >> 3
    if android:
        _expect(image, 0x77AC1C, 0x510042C8)
        _expect(image, 0x77AC2C, 0x13880EC9)
        _expect(image, 0x77AC34, 0x7100113F)
        pc = 0x77AC58 + 4 * image[0x20A088 + slot]
        _expect(image, pc, 0x39401288)
        _expect(image, pc + 8, 0x39424689, 0x7200011F)
        _expect(image, pc + 20, 0x1A880148)
        _expect(image, pc + 28, 0x2A0A010A, 0x7100013F, 0x1A880148, 0x14000011)
        _expect(image, 0x77ACF0, 0x39424289, 0x1200110A)
        _expect(image, 0x77ACFC, 0x7100013F, 0xB9400A89, 0x1A880148)
        base = immediate(pc + 4), immediate(pc + 16)
        extra = immediate(pc + 24)
    else:
        _expect(image, 0x1A1258, 0x7101001F, 0x1A9F07E0)  # auth required unless level 64
        _expect(image, 0x495AB0, 0x51004288, 0x13880E89, 0x7100113F)
        pc = 0x495ADC + 4 * image[0x8935C6 + slot]
        _expect(image, pc, 0x39401268, 0x7200011F)
        _expect(image, pc + 16, 0x1A880128, 0x39420669)
        _expect(image, pc + 28, 0x2A0A010A, 0x7100013F, 0x1A880148, 0x39420269,
                0x1200110A, 0x7100013F, 0x1A880140)
        base = immediate(pc + 12), immediate(pc + 8)
        extra = immediate(pc + 24)
        # ClientAuthHandler tries other schemes before bits 4 and 3.
        _expect(image, 0x5B76D0, 0x36100F08)
        _expect(image, 0x5B78B0, 0x36280F08)
        _expect(image, 0x5B7A90, 0x360808A8)
        _expect(image, 0x5B7BA4, 0x37200548, 0x36180A68)
        _expect(image, 0x5B7C28, 0x52800001, 0x97FFF841)
        _expect(image, 0x5B7CC8, 0x52800021, 0x97FFF819)
    return tuple((base[i & 1] | (0 if i & 2 else extra)) & (0xFFFF if i & 4 else 0x1F)
                 for i in range(8))


def _profile(image: bytes, digest: str) -> tuple[tuple[int, ...], bytes, bytes]:
    if digest not in (ANDROID, MAC) or hashlib.sha256(image).hexdigest() != digest:
        raise ValueError("Unknown SDK sample")
    cases = _mask_cases(image, digest == ANDROID)
    if digest == MAC:
        # EcdhKeyAgree, mbedTLS group 3 and its curve registry entry.
        _expect(image, 0x5A8FAC, 0x9406DC4E)
        _expect(image, 0x5A9318, 0x9406DB73)
        _expect(image, 0x7602AC, 0x52800061, 0x940293CF)
        _expect(image, 0x7606A0, 0x9402773B)
        _expect(image, 0x760720, 0x52800401)
        _expect(image, 0x760748, 0x940232E5)
        if (struct.unpack_from("<IHHQ", image, 0xA1A568) != (3, 23, 256, 0x9A7961)
                or not image.startswith(b"secp256r1\0", 0x9A7961)):
            raise ValueError("Unexpected curve")
        _expect(image, 0x5A5FF0, 0x52800400, 0x9406E5C1)
        for branch in (0x5A7CF8, 0x5A7E2C):
            _expect(image, branch, 0x34000088, 0x91092280, 0x91098281, 0x14000003,
                    0x91098280, 0x91092281)
        # Session and comparison each use a separate public 32-byte HKDF salt.
        _expect(image, 0x5A7D4C, 0xB0001802, 0x911BD842)
        _expect(image, 0x5A7D64, 0x52800403, 0xAA1603E4, 0x9406D9D3)
        _expect(image, 0x5A7E80, 0xB0001802, 0x911C5842)
        _expect(image, 0x5A7E94, 0x52800403, 0xAA1603E4, 0x9406D987)
        _expect(image, 0x75E550, 0x9401F743)
        if not image.startswith(b"SHA256\0", 0x99BD18):
            raise ValueError("Unexpected digest")
        _expect(image, 0x5A7EC4, 0x52800022, 0x9406D2AD)
        _expect(image, 0x5A7EE0, 0x528000C9)
        _expect(image, 0x5A7F38, 0x940A25D3)
        alphabet, = struct.unpack_from("<Q", image, 0xA16018)
        if not image.startswith(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_\0", alphabet):
            raise ValueError("Unexpected comparison alphabet")
        salt = 0x8A86F6
    else:
        _expect(image, 0x7633EC, 0x34000069, 0x94019777)
        _expect(image, 0x7633F8, 0x9401670B)
        _expect(image, 0x763448, 0x34000068, 0x94019760)
        _expect(image, 0x763454, 0x940166F4)
        _expect(image, 0x763408, 0xD0FFD863, 0x9108B463)
        _expect(image, 0x763418, 0x94016979)
        _expect(image, 0x763464, 0xD0FFD863, 0x91093463)
        _expect(image, 0x763474, 0x94016962)
        _expect(image, 0x7BDA00, 0x52800404)
        _expect(image, 0x7BDA0C, 0x17F543CD)
        _expect(image, 0x763480, 0x52800023)
        _expect(image, 0x763494, 0x528000C3)
        _expect(image, 0x7634C8, 0x94019BC3)
        salt = 0x27122D
    return cases, image[salt:salt + 32], image[salt + 32:salt + 64]


def _derive(secret: bytes, salt: bytes, client: bytes, server: bytes) -> bytes:
    if any(len(item) != 32 for item in (secret, salt, client, server)):
        raise ValueError("Invalid key agreement input length")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=client + server).derive(secret)


def _comparison(data: bytes) -> bytes:
    return base64.urlsafe_b64encode(data)[:6].upper()


def exercise(session: bytes, verification: bytes) -> None:
    """Two fresh endpoints. Check both HKDF outputs with a second implementation."""
    if session == verification:
        raise ValueError("Missing domain separation")
    client = ec.generate_private_key(ec.SECP256R1())
    server = ec.generate_private_key(ec.SECP256R1())
    first = client.exchange(ec.ECDH(), server.public_key())
    second = server.exchange(ec.ECDH(), client.public_key())
    c, s = secrets.token_bytes(32), secrets.token_bytes(32)
    for salt in (session, verification):
        actual = _derive(first, salt, c, s)
        # RFC 5869, section 2. One output block, SHA-256.
        prk = hmac.digest(salt, second, "sha256")
        expected = hmac.digest(prk, c + s + b"\x01", "sha256")
        if not hmac.compare_digest(actual, expected):
            raise ValueError("Synthetic peers disagree")
        if salt == verification:
            peer_display = base64.b64encode(expected, altchars=b"-_").upper()[:6]
            if not hmac.compare_digest(_comparison(actual), peer_display):
                raise ValueError("Synthetic comparison mismatch")
        if hmac.compare_digest(actual, _derive(second, salt, s, c)):
            raise ValueError("Unexpected nonce order equivalence")


def check(apk: Path, mac: Path) -> tuple[int, ...]:
    with zipfile.ZipFile(apk) as archive:
        entry = archive.getinfo("lib/arm64-v8a/libmicontinuity.so")
        if entry.file_size != 8584056 or mac.stat().st_size != 17818272:
            raise ValueError("Unexpected SDK size")
        android = _profile(archive.read(entry), ANDROID)
    desktop = _profile(mac.read_bytes(), MAC)
    if android != desktop:
        raise ValueError("SDK key agreement profiles differ")
    cases, session, verification = desktop
    exercise(session, verification)
    return cases


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", required=True, type=Path, help="Pinned MiConnect APK")
    parser.add_argument("--mac", required=True, type=Path, help="Pinned micontinuity_sdk binary")
    args = parser.parse_args()
    print("Level 48 mask combinations checked in both SDKs:", len(check(args.apk, args.mac)))
    print("Synthetic P-256 exchange and both HKDF outputs verified offline.")
