# SPDX-License-Identifier: GPL-3.0-only
"""Offline comparison of AD structures, absolute offsets and anDrop's classifier.

No radio, simulator, OEM code, packet captures or network dependencies. Inputs
are synthetic. Only structural results leave the process.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import sys
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "Sources"))
from peer_metadata import UNION_UUID, union_metadata


def check_sdk(sdk):
    headers = sdk / "System/Library/Frameworks/CoreBluetooth.framework/Headers"
    peripheral = (headers / "CBPeripheralManager.h").read_text()
    fields = (headers / "CBAdvertisementData.h").read_text()
    start = peripheral.index("@method startAdvertising:")
    section = peripheral[start:peripheral.index("*/", start)]
    keys = set(re.findall(r"CBAdvertisementData\w+Key", section))
    if keys != {"CBAdvertisementDataLocalNameKey", "CBAdvertisementDataServiceUUIDsKey"}:
        raise RuntimeError("Review startAdvertising documentation in this SDK")
    if "CBAdvertisementDataServiceDataKey;" not in fields:
        raise RuntimeError("Review advertisement fields in this SDK")
    print(f"{sdk.name}: startAdvertising documents LocalName + ServiceUUIDs only")


def ad(kind, payload):
    """AD Length includes Type but excludes Length itself."""
    return bytes([1 + len(payload), kind]) + payload


def structures(packet):
    if len(packet) > 31:
        raise ValueError("legacy payload exceeds 31 octets")
    pos = 0
    while pos < len(packet):
        length = packet[pos]
        if not length:
            if any(packet[pos:]):
                raise ValueError("nonzero data after padding")
            break
        end = pos + length + 1
        if end > len(packet):
            raise ValueError("truncated AD element")
        yield packet[pos + 1], packet[pos + 2:end]
        pos = end


def short_uuid(data):
    return f"{int.from_bytes(data, 'little'):08x}-0000-1000-8000-00805f9b34fb"


@dataclass(frozen=True)
class Result:
    size: int
    data_lengths: tuple
    category: str | None
    uuid_and_length: bool
    fixed_layout: bool


def inspect(adv, response=b""):
    ids, fields = [], {}
    for packet in (adv, response):
        for kind, payload in structures(packet):
            if 2 <= kind <= 7:
                width = {1: 2, 2: 4, 3: 16}[kind // 2]
                if not payload or len(payload) % width:
                    raise ValueError("invalid UUID list")
                for pos in range(0, len(payload), width):
                    value = payload[pos:pos + width]
                    ids.append(str(UUID(bytes=value[::-1])) if width == 16 else short_uuid(value))
            elif kind == 0x16:
                key = short_uuid(payload[:2])
                if len(payload) < 2 or key in fields:
                    raise ValueError("bad or repeated Service Data key")
                fields[key] = payload[2:]
    raw = adv + response
    # Necessary conditions observed in OShare, not a reimplementation of its parser.
    gate = UNION_UUID in ids and len(raw) >= 62
    aligned = (gate and raw[21:23] == bytes([9, 0x16]) and raw[31:33] == bytes([30, 0x16])
               and fields.get(short_uuid(raw[23:25])) == raw[25:31]
               and fields.get(short_uuid(raw[33:35])) == raw[35:62])
    category, _ = union_metadata(ids, fields)
    return Result(len(raw), tuple(sorted(map(len, fields.values()))), category, gate, aligned)


FLAGS = ad(1, b"\x06")
CUSTOM = ad(7, UUID(UNION_UUID).bytes[::-1])
NAME = ad(9, b"Lab")
SHORT = ad(3, b"\x31\x33")
EXTRA = ad(3, b"\x81\x88")
# Same synthetic test profile as ../virtual-union/oshare/Probe.java.
TOKEN = b"QTAxMDExQjJDM0Q0"
DATA6 = ad(0x16, b"\x14\x03" + TOKEN[:6])
DATA27 = ad(0x16, b"\0\0" + TOKEN[6:] + b"Virtual Fixture".ljust(16, b"\0") + b"\1")
PRIMARY = FLAGS + CUSTOM + DATA6


def check():
    if not __debug__:
        raise RuntimeError("Run without -O so all comparisons are active")
    cases = [
        ("reference", PRIMARY, DATA27, Result(62, (6, 27), "full", True, True)),
        ("reordered", FLAGS + DATA6 + CUSTOM, DATA27, Result(62, (6, 27), "full", True, False)),
        ("missing-response", PRIMARY, b"", Result(31, (6,), "partial", False, False)),
        ("short-3331", FLAGS + SHORT + DATA6, DATA27, Result(48, (6, 27), None, False, False)),
        ("uuid-and-name", FLAGS + CUSTOM + NAME, b"", Result(26, (), "partial", False, False)),
        ("name-in-response", FLAGS + CUSTOM, NAME, Result(26, (), "partial", False, False)),
        ("padded-name", (FLAGS + CUSTOM + NAME).ljust(31, b"\0"), bytes(31),
         Result(62, (), "partial", True, False)),
    ]
    print("case              octets  ServiceData  anDrop   UUID+length  offsets")
    for label, first, second, expected in cases:
        seen = inspect(first, second)
        assert seen == expected, label
        print(f"{label:<18}{seen.size:>5}   {str(seen.data_lengths):<13}"
              f"{str(seen.category):<9}{str(seen.uuid_and_length):<13}{seen.fixed_layout}")
    assert (len(FLAGS), len(CUSTOM), len(DATA6), len(DATA27)) == (3, 18, 10, 31)
    assert PRIMARY[23] == 20 and (FLAGS + CUSTOM + NAME)[23] == ord("L")
    assert len(PRIMARY + EXTRA) == 35
    # Changing name size, order or 16-bit service list does not change AD types.
    total = 0
    for uuid_type in (6, 7):
        for name_type in (8, 9):
            for extra in (b"", EXTRA):
                base = FLAGS + extra + ad(uuid_type, UUID(UNION_UUID).bytes[::-1])
                for n in range(1, 11):
                    name = ad(name_type, b"L" * n)
                    for first, second in ((base + name, b""), (base, name)):
                        if len(first) > 31:
                            continue
                        result = inspect(first, second)
                        assert not result.uuid_and_length and not result.data_lengths
                        assert result.category == "partial"
                        total += 1
    print(f"UUID + name controls: {total}, none contain Service Data")
    for invalid in (PRIMARY + EXTRA, PRIMARY[:-1], FLAGS + b"\0" + CUSTOM):
        try:
            inspect(invalid)
        except ValueError:
            continue
        raise AssertionError("invalid legacy layout accepted")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, help="optional local macOS SDK root")
    args = parser.parse_args()
    if args.sdk:
        check_sdk(args.sdk)
    check()
