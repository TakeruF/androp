# SPDX-License-Identifier: GPL-3.0-only
"""Compare synthetic vivo PC ZIP shapes offline. No app or device required."""

import asyncio
import hashlib
import io
import json
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Sources"))
from android_files import receive_archive, receive_vivo_pc_archive


DATA = b"anDrop fixture\n"
PATH = "storage/emulated/0/Download/demo.txt"


def fixture(name, *, late_crc=False, damaged=False, bad_central=False):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr(name, DATA)
    raw = bytearray(output.getvalue())
    # Model a non-seekable STORED writer which learns CRC after putNextEntry.
    # Only the central directory will have the final value.
    if late_crc:
        struct.pack_into("<I", raw, 14, 0)
    if damaged:
        raw[raw.index(DATA)] ^= 1
    if bad_central:
        raw[raw.index(b"PK\x01\x02") + 16] ^= 1
    return bytes(raw)


async def receive(raw, receiver, **options):
    async def chunks():
        for offset in range(0, len(raw), 17):
            yield raw[offset:offset + 17]

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        dest = root / "received"
        dest.mkdir()
        saved = []
        result = "ok"
        try:
            await receiver(chunks(), root / "incoming.zip", dest, 1, len(DATA),
                           lambda *_: None, saved, **options)
        except (ValueError, zipfile.BadZipFile) as error:
            result = type(error).__name__
        files = list(dest.iterdir())
        if result == "ok":
            assert files == [dest / "demo.txt"] and files[0].read_bytes() == DATA
            assert saved[0]["sha256"] == hashlib.sha256(DATA).hexdigest()
        else:
            assert not files and not saved
        return result, len(saved)


async def compare(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entry, = archive.infolist()
        try:
            central_read_matches = archive.read(entry) == DATA
        except zipfile.BadZipFile:
            central_read_matches = False
    stream, saved = await receive(raw, receive_archive)
    pc, pc_saved = await receive(raw, receive_vivo_pc_archive,
                                 expected_files=[("demo.txt", len(DATA))])
    return dict(localCRC=struct.unpack_from("<I", raw, 14)[0], centralCRC=entry.CRC,
                centralReadMatches=central_read_matches, stream=stream, saved=saved,
                pc=pc, pcSaved=pc_saved)


async def main():
    for case, raw in [
        ("relative", fixture(PATH)),
        ("late-crc", fixture(PATH, late_crc=True)),
        ("late-crc-damaged", fixture(PATH, late_crc=True, damaged=True)),
        ("late-crc-central-damaged", fixture(PATH, late_crc=True, bad_central=True)),
        ("absolute", fixture("/" + PATH)),
        ("uri", fixture("content://media/external/42/demo.txt")),
    ]:
        outcome = await compare(raw)
        print(json.dumps({"case": case, **outcome}))
        assert outcome["saved"] == int(case == "relative")
        assert outcome["pcSaved"] == int(case in ("relative", "late-crc"))
        assert outcome["centralReadMatches"] == (not case.endswith("-damaged"))
        if case == "late-crc":
            assert outcome["stream"] == "CRC32IntegrityError" and outcome["pc"] == "ok"


if __name__ == "__main__":
    asyncio.run(main())
