# SPDX-License-Identifier: GPL-3.0-only
"""Static comparison of two pinned Lyra discovery filters. No native execution.

Start with a registered service and a medium already decoded for that service.
Use booleans for completed comparisons and normalized synthetic headers only.
The output is a contribution to the service map, never a trust decision.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from enum import IntFlag
import hashlib
from pathlib import Path
import struct
import zipfile

from mishare_route import BLE, BLE_APPLE, MDNS, WLAN, Channel, compare_mac_headers, mac_channels


class Match(IntFlag):
    ACCOUNT = 1
    GROUP = 2
    NO_GROUP = 4


SCAN = BLE | MDNS | BLE_APPLE
MDNS_INTERFACES = (32, 64, 128, 256, 8192, 16384, 32768, 1048576)
ANDROID = "37a67158cee923276fe51ceed5d9b88886f64e5a5a77e031e3404baac1adcb35"
MAC = "fce84d12b2b8507a73d0a6966d41677781b7a455821465af37cd26ce68c4d12f"


def contributes(medium: int, *, observed: int, required=Match(0), matched=Match(0)) -> bool:
    """One medium entry of GetFoundServiceInfos for ordinary MiShare 00270525."""
    if medium not in (BLE, MDNS, BLE_APPLE) or observed & medium == 0:
        return False
    return not required or bool(required & matched)


def update_media(
    selected: bytes, current: int, header: bytes, medium: int, *,
    removed: bool = False, local_id: bytes = b"", interface: int = WLAN.medium,
    disabled: int = 0,
) -> int:
    """Replay one service's discovery map for one synthetic, selected Mac.

    The service and payload are assumed valid. A removal means the SDK
    actually removed this advertising medium, not just a missed scan. The
    mDNS interface is local, independent of the peer TXT MediumType field.
    """
    if current & ~SCAN or medium not in (BLE, BLE_APPLE, MDNS):
        raise ValueError("Unexpected discovery medium")
    if local_id and len(local_id) != 4:
        raise ValueError("Expected a synthetic four-byte local ID")
    if compare_mac_headers(selected, header).relation != "same_id" or header[3:] == local_id:
        return current
    if removed:
        cleared = MDNS if medium == MDNS else (BLE | BLE_APPLE)
        return current & ~cleared
    if medium == MDNS and (interface not in MDNS_INTERFACES or interface & disabled):
        return current
    return current | medium


@dataclass(frozen=True)
class Selection:
    """A task's device reference at selection, assuming no explicit replacement."""

    model: int
    mask: int
    version: str

    def channels(self, *, reject_reason: int | None = None) -> tuple[Channel, ...]:
        plan = mac_channels(self.model, self.mask, reject_reason=reject_reason)
        if self.version == "5.5.0":
            return plan
        return tuple(replace(channel, timeout_ms=10000) for channel in plan)


class DiscoveryReplay:
    """One normalized Mac's current entry, separate from existing sender tasks.

    Only valid medium contributions are modelled. In particular, a synthetic
    zero-mask FOUND accepted by 4.0.7.global is not a usable route. Removing
    the last medium ends the replay and does not rewrite old snapshots.
    """

    def __init__(self, header: bytes, version: str = "5.5.0"):
        if version not in ("4.0.7.global", "4.1.1", "5.5.0"):
            raise ValueError("Unknown MiShare version")
        if compare_mac_headers(header, header).relation != "same_id":
            raise ValueError("Invalid synthetic Mac header")
        self._header = header
        self._version = version
        self._current: Selection | None = None

    def update(self, header: bytes, medium: int, *, removed: bool = False) -> None:
        mask = self._current.mask if self._current is not None else 0
        changed = update_media(self._header, mask, header, medium, removed=removed)
        if changed != mask:
            self._current = Selection(self._header[2], changed, self._version) if changed else None

    def select(self) -> Selection | None:
        return self._current


def _check_media(image: bytes, android: bool) -> None:
    """Check local mDNS interface values, add, self and removal instructions."""
    def word(offset):
        return struct.unpack_from("<I", image, offset)[0]

    if android:
        # CMP W8, #imm12 {, LSL #12} in the local mDNS interface check.
        values = []
        for offset in range(0x7125D8, 0x712618, 8):
            op = word(offset)
            if op & 0xFF8003FF != 0x7100011F:
                raise ValueError("Unexpected connection medium comparison")
            values.append(((op >> 10) & 4095) << (12 if op & (1 << 22) else 0))
        keys = (0x108086, 0xF7273, 0x10FD03, 0x11FEDE)
        checks = {0x54A784: 0xB9006660, 0x54A7B0: 0xB9008A60, 0x54A7E0: 0xF9004260,
                  0x591784: 0x6B0002BF, 0x591804: 0x2A19011A,
                  0x592994: 0x7140839F, 0x59299C: 0x7A421B84,
                  0x5929A8: 0x120EB91A, 0x5929BC: 0x0A3C011A,
                  0x59EB54: 0x52800088, 0x59EC04: 0x0A160116}
    else:
        # Two four-entry vectors compared in CheckMdnsConnectMediumType.
        values = struct.unpack_from("<8I", image, 0x855F00)
        keys = (0x9632CF, 0x963373, 0x9633A8, 0x9638CB)
        checks = {0x4C8744: 0xB9006660, 0x4C8788: 0xB9008A60, 0x4C87CC: 0xF9004260,
                  0xF7AA8: 0x6B0002FF, 0xF7EB4: 0x2A140116,
                  0xFB1E8: 0x7140829F, 0xFB1F0: 0x71000A9F,
                  0xFB1FC: 0x120EB918, 0xFB210: 0x0A340118,
                  0x10E9C0: 0x52800088, 0x10ED5C: 0x6A14011F}
    if tuple(sorted(values)) != MDNS_INTERFACES:
        raise ValueError("Unexpected connection medium set")
    for offset, key in zip(keys, (b"AppData=", b"MediumType=", b"CH=", b"TS=")):
        if not image.startswith(key + b"\0", offset):
            raise ValueError(f"Unexpected mDNS key at {offset:#x}")
    for offset, expected in checks.items():
        if word(offset) != expected:
            raise ValueError(f"Unexpected discovery instruction at {offset:#x}")


def _walk(image: bytes, start: int, include: int, skip: int, branches: dict[int, bool]) -> bool:
    """Read forward branch targets only. Conditions are manually mapped below.

    The exact image digest is mandatory. A changed branch, backward jump or
    unexpected destination invalidates the comparison. No calls or memory loads.
    """
    pc = start
    while pc not in (include, skip):
        if pc not in branches:
            pc += 4
            continue
        word, = struct.unpack_from("<I", image, pc)
        opcode = word >> 24
        if opcode in (0x34, 0x35, 0x54):  # cbz, cbnz, b.cond
            delta = (word >> 5) & 0x7FFFF
        elif opcode in (0x36, 0x37):  # tbz, tbnz
            delta = (word >> 5) & 0x3FFF
        elif opcode == 0x14:  # b (short forward)
            delta = word & 0x3FFFFFF
        else:
            raise ValueError(f"Unexpected branch at {pc:#x}")
        destination = pc + 4 * delta
        if not pc < destination <= skip:
            raise ValueError(f"Unexpected target at {pc:#x}")
        pc = destination if branches[pc] else pc + 4
    return pc == include


def verify(image: bytes) -> int:
    """Check the branch destinations against 512 fixed cases per SDK."""
    digest = hashlib.sha256(image).hexdigest()
    if digest not in (ANDROID, MAC):
        raise ValueError("Unknown SDK sample")
    _check_media(image, digest == ANDROID)
    count = 0
    for medium in (BLE, MDNS, BLE_APPLE, 128):
        for observed in (SCAN | 128, MDNS):
            for request in range(8):
                account, group, no_group = (bool(request & bit) for bit in (1, 2, 4))
                for result in range(8):
                    a, g, n = (bool(result & bit) for bit in (1, 2, 4))
                    # For group comparisons assume a nonzero local group value.
                    # An inactive group condition cannot produce a match.
                    if digest == ANDROID:
                        took = _walk(image, 0x5954DC, 0x595578, 0x59557C, {
                            0x5954E4: not medium & observed, 0x5954EC: not medium & SCAN,
                            0x595514: not account, 0x59551C: a, 0x595524: True,
                            0x59552C: not group, 0x595538: False, 0x59553C: not group,
                            0x595548: g, 0x59554C: True, 0x595554: not no_group,
                            0x59555C: False, 0x595564: not no_group, 0x595574: not n,
                        })
                    else:
                        took = _walk(image, 0xFCFE4, 0xFD05C, 0xFD060, {
                            0xFCFF8: not (medium & observed and medium & SCAN),
                            0xFD018: not account, 0xFD01C: not a, 0xFD020: True,
                            0xFD028: group, 0xFD030: not no_group, 0xFD044: group and g,
                            0xFD058: not (no_group and n),
                        })
                    expected = contributes(medium, observed=observed, required=Match(request), matched=Match(result))
                    if took != expected:
                        raise ValueError("Unexpected service filter result")
                    count += 1
    return count


def check_android(apk: Path) -> int:
    with zipfile.ZipFile(apk) as archive:
        so = archive.getinfo("lib/arm64-v8a/libmicontinuity.so")
        if so.file_size != 8584056:
            raise ValueError("Unexpected MiConnect library size")
        return verify(archive.read(so))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", required=True, type=Path, help="Pinned MiConnect APK")
    parser.add_argument("--mac", type=Path, help="Optional pinned micontinuity_sdk binary")
    args = parser.parse_args()
    print("Android discovery filter cases", check_android(args.apk))
    if args.mac:
        if args.mac.stat().st_size != 17818272:
            raise ValueError("Unexpected Mac SDK size")
        print("Mac discovery filter cases", verify(args.mac.read_bytes()))
