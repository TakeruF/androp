# SPDX-License-Identifier: GPL-3.0-only
"""Recheck the signed MiShare samples and pinned DEX sites in package-history.md."""

import argparse
import hashlib
import os
from pathlib import Path
import plistlib
import re
import struct
import subprocess
from zipfile import ZipFile


BUILD = Path(__file__).resolve().parents[3] / "build"
ANDROID = "com.miui.mishare.connectivity"
APPLE = "com.xiaomi.hyperConnect"
SIGNER = "c9009d01ebf9f5d0302bc71b2fe9aa9a47a432bba17308a3111b75d7b2149025"
# Each offset is a const-string in the RemoteDevice transfer branch of classes.dex.
STANDALONE = (
    ("xiaomi-versions/MiShare407g.apk", 0x456748, "052ff63b0b5fcdda409f3f46cb4adc0b6c6224c7a974fa6b5d8665d35dd506b7"),
    ("xiaomi-versions/MiShare40101.apk", 0x47B59C, "51dc1720c9fccafe1910cd0205943ba98cd868cb83e291632a8560850e542135"),
    ("lightweight-13907/MiShare.apk", 0x1A92B8, "2af77172c368557f85df2286c955a9122de05210e9ccd340de2bf4d75c9209f8"),
)
ROM = (
    ("mi-package-history/annibale.apk", 0x45D054, "f17e150677a1168561805802512a94266791455fcb8ad82408c18e24101058a6"),
    ("mi-package-history/mist.apk", 0x48ED08, "22c4f6384dd34773d2f61d9ee5238d3e2a6a132daed6f3d8050acc68ed0b692f"),
    ("mi-package-history/venice.apk", 0x1A5394, "394d598428c25168c2958e6682809927002014a15786f0a89551d44e9813bc1d"),
)
K90 = ("k90-ota/MIShare.apk", 0x1A5394, "3b054d33c8f64eb5618e1ccb29b1ba022d0ac27a0b237cad835062dc3ba1383d")
K90_HEAD = "c9a5c334ed38a0eae4f46cb9ca735b5f540a472e7c17f1a23d8945d2bad6cfb1"
K90_CONNECT = "90abe04a3e06510fba98cb837cdbc2207d9866ce14cf49895c13268aa030caf4"


def check_branch(dex, offset):
    # Only the two short ASCII literals in these digest-pinned DEX files.
    table = struct.unpack_from("<I", dex, 60)[0]
    for site, name in ((offset, APPLE), (offset + 10, "pcmanager")):
        opcode, register, index = struct.unpack_from("<BBH", dex, site)
        start = struct.unpack_from("<I", dex, table + 4 * index)[0]
        literal = bytes([len(name)]) + name.encode("ascii") + b"\0"
        if opcode != 0x1A or register != dex[offset + 1] or not dex.startswith(literal, start):
            raise ValueError(f"unexpected const-string at {site:#x}")
    # if-eqz skips the Apple case. Its goto leads to new-instance. The
    # selected register becomes the second explicit constructor argument (35c).
    if (dex[offset - 4] != 0x38 or dex[offset - 2:offset] != b"\x05\0"
            or dex[offset + 4:offset + 6] != b"\x28\x08"
            or dex[offset + 20] != 0x22 or dex[offset + 46] != 0x70
            or dex[offset + 51] & 15 != dex[offset + 1]):
        raise ValueError(f"unexpected transfer branch at {offset:#x}")


def check_apk(sdk, path, offset, digest, *, package_id=ANDROID):
    apk = BUILD / path
    if hashlib.sha256(apk.read_bytes()).hexdigest() != digest:
        raise ValueError(f"{path}: unexpected sample")
    certs = subprocess.check_output([sdk / "apksigner", "verify", "--print-certs", apk], text=True)
    if f"Signer #1 certificate SHA-256 digest: {SIGNER}" not in certs.splitlines():
        raise ValueError(f"{path}: unexpected signer")
    info = subprocess.check_output([sdk / "aapt2", "dump", "badging", apk], text=True)
    package = re.search(r"^package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", info, re.M)
    target = re.search(r"^targetSdkVersion:'(\d+)'", info, re.M)
    if not package or package[1] != package_id or not target:
        raise ValueError(f"{path}: unexpected manifest")
    result = f"{path} {package[3]} ({package[2]}) target={target[1]} {package_id}"
    if offset is not None:
        with ZipFile(apk) as archive:
            check_branch(archive.read("classes.dex"), offset)
        result += f" -> {APPLE} @{offset:#x}"
    print(result)


def check_k90(sdk, compare_venice):
    head = (BUILD / "k90-ota/head.bin").read_bytes()
    if hashlib.sha256(head).hexdigest() != K90_HEAD:
        raise ValueError("unexpected K90 OTA prefix")
    # Stored META-INF/com/android/metadata in this pinned 1 MiB ZIP prefix.
    metadata = dict(line.split("=", 1) for line in head[69:69 + 724].decode().splitlines())
    print(f"K90 {metadata['post-build']} SDK={metadata['post-sdk-level']}")
    check_apk(sdk, *K90)
    check_apk(sdk, "k90-ota/mi_connect_service.apk", None, K90_CONNECT,
              package_id="com.xiaomi.mi_connect_service")
    if compare_venice:
        with ZipFile(BUILD / K90[0]) as k90, ZipFile(BUILD / "mi-package-history/venice.apk") as venice:
            for name in ("classes.dex", "classes2.dex"):
                if k90.read(name) != venice.read(name):
                    raise ValueError(f"K90 and venice differ in {name}")
        print("K90 and venice match in classes.dex and classes2.dex")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=Path(os.getenv("ANDROID_HOME", Path.home() / "Library/Android/sdk")) / "build-tools/36.0.0")
    parser.add_argument("--rom", action="store_true", help="also require all three public dump APKs")
    parser.add_argument("--k90", action="store_true", help="also check the Chinese K90 OTA prefix and both extracted APKs")
    parser.add_argument("--mac", type=Path, help="also check the Mac app's Contents/Info.plist")
    args = parser.parse_args()
    for entry in STANDALONE + (ROM if args.rom else ()):
        check_apk(args.sdk, *entry)
    if args.k90:
        check_k90(args.sdk, args.rom)
    if args.mac:
        with args.mac.open("rb") as stream:
            bundle = plistlib.load(stream)
        if bundle["CFBundleIdentifier"] != APPLE:
            raise ValueError("unexpected Mac bundle ID")
        print(f"macOS {bundle['CFBundleShortVersionString']} ({bundle['CFBundleVersion']}) {APPLE}")
