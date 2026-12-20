# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Offline Xiaomi discovery and transfer-control fixtures, never registered.

The only inputs are fixed laboratory events. No peer discovery, credentials,
connection setup, authentication, filesystem transfer or production UI.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
from pathlib import Path
import struct
import sys
import unicodedata
from uuid import UUID

from mishare_route import MacComparison, compare_mac_headers

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "Sources"))
try:
    from file_types import file_mime_type
    from photo_preview import jpeg_thumbnail
    from lyra_discovery import XIAOMI_UUID, classify_lyra_mdns, classify_xiaomi_ble
finally:
    sys.path.pop(0)


# Fixed synthetic service and payload. A short service type or bitmap can
# collide with another service. Neither value selects a real peer.
SERVICE = 0x00270525
SHORT_TYPE = ((SERVICE >> 21) & 0x10) | ((SERVICE >> 20) & 15)
BITMAP = 1 << (2 + ((SERVICE >> 8) & 255))
MACBOOK = 14
SYNTHETIC_ID = 0x01020304
HEADER = struct.pack(">HBI", 0, MACBOOK, SYNTHETIC_ID)
RECORD_PREFIX = bytes.fromhex("02 01 06 03 03 66 fc 11 07")
LOCAL_NAME = b"\x04\x09Lab"
SERVICE_INFO = bytes([SERVICE & 255, 1, 1])
CONNECT_INFO = bytes.fromhex("0a 03 01 12 34")
BITMAP_INFO = bytes([1, 1, BITMAP])


@dataclass(frozen=True)
class Advertisements:
    scan_record: bytes
    app_data: bytes

    def txt_record(self) -> bytes:
        # MediumType describes the peer's connection interface. Discovery
        # metadata uses 4 for mDNS, separately from the WLAN value of 128.
        items = (b"AppData=" + self.app_data, b"MediumType=128", b"CH=2", b"TS=3")
        return b"".join(bytes([len(value)]) + value for value in items)

    def dns_response(self) -> bytes:
        # One self-contained live TXT answer. No SRV endpoint is published.
        owner = b"\x03lab\x0a_lyra-mdns\x04_udp\x05local\0"
        txt = self.txt_record()
        header = struct.pack("!6H", 0, 0x8400, 0, 1, 0, 0)
        return header + owner + struct.pack("!HHIH", 16, 0x8001, 120, len(txt)) + txt

    def compare(self) -> MacComparison:
        """Conservative check for this fixture layout, not a native parser."""
        unknown = MacComparison("inconclusive")
        if len(self.scan_record) != 30 or not 1 <= len(self.app_data) <= 192:
            return unknown
        if not self.scan_record.startswith(RECORD_PREFIX) or not self.scan_record.endswith(LOCAL_NAME):
            return unknown
        payload = self.scan_record[9:25][::-1]
        services = [XIAOMI_UUID, str(UUID(bytes=payload))]
        if classify_xiaomi_ble(services, {}, "Lab") != "ble_lyra_uuid_name":
            return unknown
        if payload[7:] != bytes.fromhex("11 01 f5 00 00 00 00 00 78") or payload[:2] != bytes(2):
            return unknown
        if classify_lyra_mdns(self.dns_response(), detailed=True) != "share_service":
            return unknown
        try:
            data = base64.b64decode(self.app_data, validate=True)
        except ValueError:
            return unknown
        if data[:2] != bytes(2) or data[7:] != BITMAP_INFO + CONNECT_INFO + SERVICE_INFO:
            return unknown
        return compare_mac_headers(payload[:7], data[:7])


def advertisements(*, different_id=False) -> Advertisements:
    """Mac-sized synthetic record with no account or optional identity fields."""
    # One short service field and one type-30 padding field fill 15 bytes.
    short = bytes([(SHORT_TYPE << 3) | 1, 1])
    padding = 15 - len(HEADER) - len(short) - 1
    primary = HEADER + short + bytes([(30 << 3) | padding]) + bytes(padding)
    uuid = primary + bytes([len(primary) << 3])
    scan = RECORD_PREFIX + uuid[::-1] + LOCAL_NAME
    mdns = struct.pack(">HBI", 0, MACBOOK, SYNTHETIC_ID + int(different_id))
    app = base64.b64encode(mdns + BITMAP_INFO + CONNECT_INFO + SERVICE_INFO)
    return Advertisements(scan, app)


# Proto3 default scalars are omitted. The field order matches the synthetic
# MiFileSend.checkDirections cases for the pinned MiShare P1.d codec.
NAME = "anDropFixture.txt"
CONTENT = b"anDropFixture"
FILE_HASH = "dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193"
JOB = "00000000-0000-4000-8000-000000000001"
FILE = "00000000-0000-4000-8000-000000000002"
REQUEST = 42


def _varint(number: int) -> bytes:
    if not 0 <= number <= 0x7fffffff:
        raise ValueError("out of fixture range")
    result = bytearray()
    while number >= 128:
        result.append((number & 127) | 128)
        number >>= 7
    result.append(number)
    return bytes(result)


def _fields(*pairs) -> bytes:
    result = bytearray()
    for number, value in pairs:
        if isinstance(value, int):
            if value:
                result.extend(_varint(number << 3) + _varint(value))
        elif value:
            body = value.encode() if isinstance(value, str) else value
            result.extend(_varint(number << 3 | 2) + _varint(len(body)) + body)
    return bytes(result)


@dataclass(frozen=True)
class Sample:
    filename: str
    size: int
    sha256: str
    request: int
    job: str
    file_id: str

    def message(self, tag, *fields):
        body = _fields((1, self.request), *fields)
        return _fields((1, tag), (2, body))

    @property
    def offer(self):
        # Retain the original binary interoperability vectors byte for byte.
        info = _fields((1, self.filename), (2, self.size), (3, self.file_id),
                       (4, self.sha256), (5, "application/octet-stream"))
        return self.message(1, (2, "Lab"), (3, self.job), (5, info))

    def typed_offer(self, items, *, previews=False):
        """Build MiShare FileInfo records from an ordered snapshot of lab inputs.

        Each entry is (file UUID, basename, bytes). Do not send a top-level
        thumbnail that would be associated with the first item of a mixed offer.
        Enabling previews discloses a downscaled image before file acceptance.
        """
        if not 1 <= len(items) <= 100:
            raise ValueError("invalid fixture count")
        seen_names, seen_ids = set(), set()
        fields = []
        for index, (file_id, name, data) in enumerate(items):
            if (not isinstance(name, str) or not name or name in (".", "..")
                    or any(c in "/\\:" or unicodedata.category(c) in ("Cc", "Cf") for c in name)
                    or len(name.encode()) > 240 or not isinstance(data, bytes)
                    or not isinstance(file_id, str) or str(UUID(file_id)) != file_id):
                raise ValueError("invalid fixture entry")
            key = unicodedata.normalize("NFC", name).casefold()
            if key in seen_names or file_id in seen_ids:
                raise ValueError("duplicate fixture entry")
            seen_names.add(key)
            seen_ids.add(file_id)
            mime = file_mime_type(name, fallback="application/octet-stream")
            thumb = None
            if previews and index < 3 and mime in {"image/jpeg", "image/png"}:
                thumb = jpeg_thumbnail(data, max_side=256, max_bytes=32768)
            info = _fields((1, name), (2, len(data)), (3, file_id),
                           (4, hashlib.sha256(data).hexdigest()), (5, mime),
                           (8, thumb), (9, int(bool(thumb))))
            fields.append((5, info))
        return self.message(1, (2, "Lab"), (3, self.job), *fields)

    @property
    def accept(self):
        return self.message(2, (3, 0))

    @property
    def reject(self):
        return self.message(2, (3, 1))

    @property
    def cancel(self):
        return tuple(self.message(3, (3, reason)) for reason in (0, 1))

    @property
    def cancelled(self):
        return tuple(self.message(4, (3, reason)) for reason in (0, 1))

    @property
    def complete(self):
        return self.message(7, (2, self.job))

    @property
    def done(self):
        return self.message(8)


SMALL = Sample(NAME, len(CONTENT), FILE_HASH, REQUEST, JOB, FILE)
FOLDER = Sample("資料 文件夹.zip", 532, "8c8abe64e592126eb4c2067e00d505bfe1531242e02decc9284b52ef475a9c4d", 45,
                "00000000-0000-4000-8000-000000000007", "00000000-0000-4000-8000-000000000008")
LARGE_SIZE = 100 * 1024 * 1024
LARGE_HASH = "06cbdec499146797c3f68760a97e87a1db7f53057cc34ffdbf6706c1a1ede1c3"
LARGE = Sample("anDropFixture.bin", LARGE_SIZE, LARGE_HASH, 43,
               "00000000-0000-4000-8000-000000000003", "00000000-0000-4000-8000-000000000004")
RETRY = Sample("anDropFixture.bin", LARGE_SIZE, LARGE_HASH, 44,
               "00000000-0000-4000-8000-000000000005", "00000000-0000-4000-8000-000000000006")

# Reference vectors for the Android parity check always use the 13-byte sample.
OFFER, ACCEPT, REJECT = SMALL.offer, SMALL.accept, SMALL.reject
CANCEL, CANCELLED = SMALL.cancel, SMALL.cancelled
COMPLETE, DONE, DONE_WIFI = SMALL.complete, SMALL.done, SMALL.message(8, (3, "wifi"))
FRAMES = (OFFER, ACCEPT, CANCEL[0], CANCELLED[0], REJECT, CANCEL[1], CANCELLED[1],
          COMPLETE, DONE, DONE_WIFI)


def fingerprint() -> str:
    """Link the Python fixtures and the JVM's independently built frames."""
    records = advertisements()
    items = (records.scan_record, records.txt_record(), *FRAMES)
    digest = hashlib.sha256()
    for item in items:
        digest.update(struct.pack(">H", len(item)))
        digest.update(item)
    return digest.hexdigest()
