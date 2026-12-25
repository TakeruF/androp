# SPDX-License-Identifier: GPL-3.0-only
"""Strict bounded protobuf messages for Xiaomi AccountPair."""
from pathlib import Path
import plistlib
import re
import sys
from xml.parsers.expat import ExpatError


def _check(ok):
    if not ok:
        raise ValueError('account_protocol')


def _varint(n):
    _check(0 <= n < 1 << 64)
    out = bytearray()
    while n >= 128:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def pb(*fields):
    """Encode (tag, integer or bytes) pairs in order, skipping None values."""
    out = bytearray()
    for field, value in fields:
        _check(0 < field < 1 << 29)
        if value is None:
            continue
        if type(value) is int:
            out.extend(_varint(field << 3))
            out.extend(_varint(value))
        else:
            _check(isinstance(value, bytes))
            out.extend(_varint((field << 3) | 2))
            out.extend(_varint(len(value)))
            out.extend(value)
    return bytes(out)


def fields(data, *, repeated=()):
    """Decode one bounded protobuf record. Reject ambiguous singular fields."""
    _check(isinstance(data, bytes) and len(data) <= 65535)
    pos = 0

    def integer():
        nonlocal pos
        result = 0
        for shift in range(0, 64, 7):
            _check(pos < len(data))
            b = data[pos]
            pos += 1
            result |= (b & 127) << shift
            if b < 128:
                _check(result < 1 << 64 and (not shift or b))
                return result
        raise ValueError("invalid integer")

    record = {}
    while pos < len(data):
        tag, wire = divmod(integer(), 8)
        _check(0 < tag < 1 << 29 and (tag not in record or tag in repeated))
        _check(tag in record or len(record) < 64)
        if wire == 0:
            value = integer()
        else:
            _check(wire in (1, 2, 5))
            size = integer() if wire == 2 else (8 if wire == 1 else 4)
            _check(pos + size <= len(data))
            # Ignore unknown fixed-width fields without treating them as bytes.
            value = data[pos:pos + size] if wire == 2 else None
            pos += size
        if tag in repeated:
            values = record.setdefault(tag, [])
            _check(len(values) < 1024)
            values.append(value)
        else:
            record[tag] = value
    return record


def _check_network_info(raw):
    """K90 physical sync metadata only. Never use it to select a connection."""
    info = fields(raw)
    for tag in (1, 2):
        value = info.get(tag, 0)
        _check(type(value) is int and value < 1 << 32)
    _check(info.get(3, 0) in (0, 1))
    if 5 in info:  # OptionalBool, including an empty message for false.
        _check(fields(info[5]).get(1, 0) in (0, 1))


def bundle_id(app_id=None):
    """A frozen engine must use its host's ID, even with an explicit ID."""
    if getattr(sys, "frozen", False):
        binary = Path(sys.executable)
        _check(binary.is_absolute() and binary.parts[-4:] == (
            "Contents", "Resources", "Engine", "anDropEngine"))
        try:
            with (binary.parents[2] / "Info.plist").open("rb") as source:
                info = plistlib.load(source)
        except (OSError, ExpatError):
            raise ValueError("invalid Lyra host") from None
        _check(isinstance(info, dict))
        value = info.get("CFBundleIdentifier")
        _check(app_id is None or app_id == value)
    else:
        value = "com.takeruf.anDrop" if app_id is None else app_id
    # K90 MiConnect copies at most 127 bytes of UserInfo.appId (peer-id.md).
    # The local ID grammar is ASCII. Never truncate it to fit.
    _check(isinstance(value, str) and len(value) <= 127
           and re.fullmatch(r"com\.takeruf\.anDrop(?:\.[A-Za-z0-9-]+)*", value))
    return value
