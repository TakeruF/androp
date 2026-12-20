# SPDX-License-Identifier: GPL-3.0-only
"""Prepare public, synthetic application bytes, never capture transport data."""
from hashlib import sha256
from io import BytesIO

import huawei_dtcp as dtcp

files = (dtcp.OfferedFile("資料📄.pdf", 13), dtcp.OfferedFile("説明.txt", 7))
versions = {"peer_version": 901, "local_version": 901}
preview = dtcp.encode_preview(files, **versions)
# Independent JDK DataOutputStream fixture from ../dtcp.md.
if (sha256(preview).hexdigest() != "82449c2e2ba0a40cc46cf031ad2a927f3ed1ce490484e873fcdda0f0b09e0b0f"
        or dtcp.read_preview(BytesIO(preview), **versions).files != files):
    raise ValueError("DTCP preview fixture differs")


def pattern(offset, length):
    return bytes((offset + i) % 256 for i in range(length))


# These pairs exercise transport integrity only, not a complete DTCP exchange.
pairs = (
    (b"androp-ping!!", b"androp-pong!!"),
    (dtcp._greeting(901), dtcp._greeting(901)),
    (preview, b"previewOK\n"),
    (pattern(1, 1999), pattern(2, 1999)),
    (pattern(3, 2000), pattern(4, 2000)),
)
for i, pair in enumerate(pairs):
    for name, data in zip(("request", "reply"), pair, strict=True):
        print(f"static const uint8_t {name}{i}[] = {{", ",".join(map(str, data)), "};")
print("static const Message requests[] = {")
for i in range(len(pairs)):
    print(f"    {{ sizeof request{i}, request{i} }},")
print("}, replies[] = {")
for i in range(len(pairs)):
    print(f"    {{ sizeof reply{i}, reply{i} }},")
print("};")
