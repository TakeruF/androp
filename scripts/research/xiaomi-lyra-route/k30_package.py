# SPDX-License-Identifier: GPL-3.0-only
"""Read the two pinned picasso APKs offline. See k30-package.md for provenance."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from struct import unpack_from
from zipfile import ZipFile


MISHARE = (18_839_240, "d6d0f0e9be4eb77cda3de3b7ffa2fd3ed96d9b7eb048dba071b5b87f577b0190")
MICONNECT = (30_017_485, "12d4add0b7210012da7239392e46b681ce429e30dca1712f90547305ac4f8725")


def declarations(xml):
    """Only the UTF-16 pool and first two elements in these digest-checked manifests."""
    pool_size, _, _, flags, start = unpack_from("<5I", xml, 12)
    if flags & 0x100:
        raise ValueError("expected UTF-16")

    def string(index):
        offset, = unpack_from("<I", xml, 36 + 4 * index)
        pos = 8 + start + offset
        units, = unpack_from("<H", xml, pos)
        return xml[pos + 2:pos + 2 + units * 2].decode("utf-16le")

    pos = 8 + pool_size
    for kind in (0x180, 0x100):  # resource map, start namespace
        tag, _, length = unpack_from("<HHI", xml, pos)
        if tag != kind:
            raise ValueError("unexpected manifest prefix")
        pos += length
    result = {}
    for element, fields in (
        ("manifest", ("package", "versionName", "versionCode", "compileSdkVersion")),
        ("uses-sdk", ("minSdkVersion", "targetSdkVersion")),
    ):
        tag, head, length = unpack_from("<HHI", xml, pos)
        name, first, step, count = unpack_from("<IHHH", xml, pos + head + 4)
        if tag != 0x102 or string(name) != element:
            raise ValueError(f"expected {element}")
        for i in range(count):
            at = pos + head + first + i * step
            index, kind, value = unpack_from("<I7xBI", xml, at + 4)
            key = string(index)
            if key in fields:
                if key in result or kind != (3 if key in ("package", "versionName") else 16):
                    raise ValueError(f"unexpected {key}")
                result[key] = string(value) if kind == 3 else value
        if not all(key in result for key in fields):
            raise ValueError(f"incomplete {element}")
        pos += length
    return result


def word_counts(dex):
    """Count ASCII matches in raw bytes, indexed strings and class descriptors."""
    count, strings, type_count, types = unpack_from("<4I", dex, 56)
    descriptors = {unpack_from("<I", dex, types + 4 * i)[0] for i in range(type_count)}
    folded = dex.lower()
    words = {term: term.lower().encode("ascii") for term in ("Lyra", "mDNS", "Union")}
    result = {term: dict(raw=folded.count(word),
                         in_strings=0, exact_strings=0, in_classes=0, exact_classes=0)
              for term, word in words.items()}
    for i in range(count):
        pos, = unpack_from("<I", dex, strings + 4 * i)
        while dex[pos] & 0x80:  # skip the ULEB128 UTF-16 length
            pos += 1
        value = folded[pos + 1:folded.index(b"\0", pos + 1)]
        for term, word in words.items():
            if word not in value:
                continue
            hits = result[term]
            hits["in_strings"] += 1
            hits["exact_strings"] += value == word
            if i in descriptors and value.startswith(b"l") and value.endswith(b";"):
                name = value[1:-1].rsplit(b"/", 1)[-1]
                hits["in_classes"] += word in name
                hits["exact_classes"] += name == word
    return result


def inspect(path, expected):
    size, digest = expected
    if path.stat().st_size != size:
        raise ValueError("unexpected APK size")
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("unexpected APK SHA-256")
    with ZipFile(BytesIO(data)) as apk:
        result = declarations(apk.read("AndroidManifest.xml"))
        result.update(bytes=len(data), sha256=digest)
        if expected == MISHARE:
            result["classes2.dex"] = word_counts(apk.read("classes2.dex"))
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mishare", type=Path)
    parser.add_argument("miconnect", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps([inspect(args.mishare, MISHARE), inspect(args.miconnect, MICONNECT)]))
    except (ValueError, OSError) as error:
        parser.error(str(error))
