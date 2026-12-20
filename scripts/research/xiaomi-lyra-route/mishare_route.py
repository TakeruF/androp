# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Offline model for MiShare 5.5.0 service 00270525, after NetBus decoding.

One new peer, no competing discoveries, phone sending to a Mac. No radio,
device IDs, account inputs, traffic generation or Android code execution.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from pathlib import Path
import struct
import zipfile


BLE = 2
MDNS = 4
BLE_APPLE = 0x20000
APPLE = range(11, 18)
MAC = range(13, 18)
DEX_SHA256 = "32bbf222c29560a9b7c71945076bcf5e5e56c39a6423329d15b423dce010f3ff"


@dataclass(frozen=True)
class Channel:
    name: str
    medium: int
    timeout_ms: int


BASIC = Channel("miShareBasic", 0, 15000)
P2P = Channel("miLyraShareTransfer", 32, 75000)
WLAN = Channel("miLyraShareTransfer", 128, 15000)


@dataclass(frozen=True)
class MacComparison:
    """Only the relation and the BLE candidate's medium, never a device ID."""

    relation: str
    ble_candidate_medium: int | None = None


def compare_mac_headers(ble: bytes | None, mdns: bytes | None) -> MacComparison:
    """Compare two synthetic, normalized seven-byte NetBus common headers.

    Assume two simultaneous, independently accepted service 00270525 events.
    This is not a parser for UUIDs, AppData, or raw advertisements. Equal
    32-bit discovery keys do not establish physical identity or trust.
    """
    unknown = MacComparison("inconclusive")
    if not isinstance(ble, bytes) or not isinstance(mdns, bytes):
        return unknown
    for header in (ble, mdns):
        if len(header) != 7:
            return unknown
        if header[1] & 0x80 or header[2] not in MAC:
            return unknown
    ble_id = int.from_bytes(ble[3:7], "big")
    mdns_id = int.from_bytes(mdns[3:7], "big")
    # Conservative lab policy. The native medium map itself keys on the ID.
    if not ble_id or not mdns_id:
        return unknown
    if ble_id != mdns_id:
        return MacComparison("different_ids", BLE_APPLE)
    if ble[2] != mdns[2]:
        return unknown
    return MacComparison("same_id", BLE_APPLE | MDNS)


def first_update(device_type: int, medium: int, *, lyra_scan=True, xiaomi_only=False) -> str:
    """Result for a first onDeviceFound, with no cached data, on the Lyra path."""
    if not lyra_scan:
        return "scan_disabled"
    if device_type in (1, 2):
        return "await_discovery_data"
    if device_type == 4:
        return "forward"
    if device_type in APPLE:
        allowed = BLE | MDNS | BLE_APPLE
    elif device_type == 21:
        allowed = MDNS
    else:
        return "unsupported_type"
    if (medium & allowed) == 0:
        return "unsupported_medium"
    return "xiaomi_only" if xiaomi_only else "forward"


def _ble_only(medium: int) -> bool:
    return medium > 0 and (medium & (BLE | BLE_APPLE)) == medium


def mac_channels(
    device_type: int, medium: int, *, reject_reason: int | None = None,
    advanced_medium: int | None = None,
) -> tuple[Channel, ...]:
    """Predicted client setup using two snapshots of the selected peer.

    reject_reason=None means no FileSendRequestResponse yet. Only an accepted request on
    the basic connection can advance to another channel. The second mask
    models the object at J1.s.e, not an automatic refresh from the scanner.
    A lost or invalid selection stops this replay before channel creation.
    """
    if device_type not in MAC or medium <= 0 or first_update(device_type, medium) != "forward":
        return ()
    prefix = ()
    if _ble_only(medium):
        prefix = (BASIC,)
        if reject_reason != 0:
            return prefix
    current = medium if advanced_medium is None else advanced_medium
    if current <= 0 or first_update(device_type, current) != "forward":
        return prefix
    channel = P2P if _ble_only(current) else WLAN
    return prefix + (channel,)


def check_apk(apk: Path) -> None:
    """Cross-check model constants in one known DEX. Never unpacks or runs code."""
    with zipfile.ZipFile(apk) as archive:
        if archive.getinfo("classes.dex").file_size != 8021628:
            raise ValueError("Unexpected MiShare classes.dex size")
        dex = archive.read("classes.dex")
    if hashlib.sha256(dex).hexdigest() != DEX_SHA256:
        raise ValueError("Unexpected MiShare classes.dex digest")

    # Each entry is a byte offset of a Dalvik instruction, not an APK offset.
    # Only inspect const/16, const and and-int/lit8 operands in the pinned sample.
    def operand(offset, opcode, fmt="<H"):
        if dex[offset] != opcode:
            raise ValueError(f"Unexpected opcode at {offset:#x}")
        return struct.unpack_from(fmt, dex, offset + 2)[0]

    mac_types = [operand(at, 0x13) for at in range(0x404E2A, 0x404E83, 22)]
    if mac_types != list(MAC):
        raise ValueError("Unexpected Mac type set")
    types = {operand(at, 0x13) for at in range(0x46ADC0, 0x46ADF1, 8)}
    if types != set(APPLE):
        raise ValueError("Unexpected Apple type set")
    checks = (
        (operand(0x51A1EC, 0x14, "<I"), BLE | MDNS | BLE_APPLE),
        (operand(0x51A210, 0xDD) >> 8, MDNS),
        (operand(0x46AD50, 0x14, "<I"), BLE | BLE_APPLE),
        (operand(0x1A6426, 0x13), BASIC.timeout_ms),
        (operand(0x1A8744, 0x13), P2P.medium),
        (operand(0x1A944E, 0x13), WLAN.medium),
        (operand(0x1A8F0E, 0x13), P2P.medium),
        (operand(0x1A8F22, 0x14, "<I"), P2P.timeout_ms),
        (operand(0x1A8F30, 0x13), WLAN.timeout_ms),
    )
    for value, expected in checks:
        if value != expected:
            raise ValueError(f"Unexpected DEX constant {value:#x}, expected {expected:#x}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, help="Optional local MiShare 5.5.0 sample")
    args = parser.parse_args()
    if args.apk:
        check_apk(args.apk)
        print("Pinned MiShare DEX constants match")
    print("Synthetic MacBook, first update and channels if accepted")
    for mask in (0, BLE, BLE_APPLE, MDNS, BLE_APPLE | MDNS, BLE | BLE_APPLE | MDNS):
        steps = mac_channels(14, mask, reject_reason=0)
        route = " -> ".join(f"{s.name} ({s.medium}, {s.timeout_ms} ms)" for s in steps)
        print(f"{mask:#07x}", first_update(14, mask), route or "—")
    print("Synthetic normalized BLE and mDNS headers, BLE candidate only")
    ble = bytes.fromhex("00 00 0e 01 02 03 04")
    for mdns in (bytes.fromhex("00 04 0e 01 02 03 04"), bytes.fromhex("00 04 0e 01 02 03 05"), None):
        comparison = compare_mac_headers(ble, mdns)
        medium = comparison.ble_candidate_medium
        print(comparison.relation, hex(medium) if medium is not None else "—")
