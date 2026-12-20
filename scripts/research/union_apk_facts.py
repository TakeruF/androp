#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Offline inventory of fixed sharing literals in Android DEX string tables."""

import argparse
import hashlib
import json
import re
import struct
import zipfile
from pathlib import Path

MARKERS = {
    "union3331": "00003331-0000-1000-8000-008123456789",
    **{key: f"0000{key}-0000-1000-8000-00805f9b34fb"
       for key in ("3333", "3334", "8181", "8182", "8881", "9953", "9954", "9955",
                   "9999", "9896", "9897", "9898")},
}
for marker in ("wlan_accept", "wlanBandwidth", "/websocket", "versionNegotiation",
               "sendRequest", "tapSendRequest", "miShareBasic", "miLyraShareTransfer",
               "miLyraShare", "com.xiaomi.hyperConnect", "com.hihonor.nearby.DTCP.DTCPService"):
    MARKERS[marker] = marker
LITERALS = {value.lower().encode("ascii"): label for label, value in MARKERS.items()}


def dex_matches(data):
    if data[:4] != b"dex\n" or len(data) < 112:
        raise ValueError("Unsupported DEX header")
    count, start = struct.unpack_from("<II", data, 56)
    if start + count * 4 > len(data):
        raise ValueError("Invalid DEX string table")
    for (offset,) in struct.iter_unpack("<I", memoryview(data)[start:start + count * 4]):
        # The allowlist contains short ASCII strings. Their UTF-16 length
        # always fits in one ULEB128 byte, and MUTF-8 encodes ASCII unchanged.
        if offset >= len(data):
            raise ValueError("Invalid DEX string offset")
        size = data[offset]
        if 0 < size < 128 and data[offset + size + 1:offset + size + 2] == b"\0":
            match = LITERALS.get(data[offset + 1:offset + size + 1].lower())
            if match:
                yield match


def inventory(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    matches = set()
    with zipfile.ZipFile(path) as apk:
        dex = [item for item in apk.infolist() if re.fullmatch(r"classes(?:[0-9]+)?\.dex", item.filename)]
        if not dex or sum(item.file_size for item in dex) > 512 * 1024**2:
            raise ValueError("Missing or oversized DEX set")
        for item in dex:
            matches.update(dex_matches(apk.read(item)))
    return dict(sha256=digest.hexdigest(), dexCount=len(dex), exactStrings=sorted(matches))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path, nargs="+")
    args = parser.parse_args()
    for apk in args.apk:
        print(json.dumps(inventory(apk)))
