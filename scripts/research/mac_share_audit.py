# SPDX-License-Identifier: GPL-3.0-only
"""Print a repeatable comparison of the installed vivo and HONOR Mac bundles.

Run python3 -B scripts/research/mac_share_audit.py from the repository root.
Only the files selected in mac-share-evidence.json and bundle metadata are
measured. A matching digest says nothing about the rest of an application.
"""

import hashlib
import json
import plistlib
import struct
from pathlib import Path


BASELINE = Path(__file__).with_name("mac-share-evidence.json")
APPS = {"vivo": "pcsuite.app", "HONOR": "HonorConnect.app"}
VERSION_KEYS = ("CFBundleShortVersionString", "CFBundleVersion")
ASAR = "Resources/app.asar"


def bundled(root, name):
    path = (root / name).resolve(strict=True)
    path.relative_to(root)
    return path


def measure(root, entries):
    hashes = {}
    with bundled(root, ASAR).open("rb") as archive:
        # Electron ASAR stores a size pickle followed by a padded JSON pickle.
        magic, size, payload, length = struct.unpack("<4I", archive.read(16))
        if magic != 4 or size != payload + 4 or not 0 < length <= size - 8 <= 32 << 20:
            raise ValueError("Unexpected ASAR header")
        index = json.loads(archive.read(length))
        for name in entries:
            if not name.startswith(ASAR + "/"):
                hashes[name] = hashlib.sha256(bundled(root, name).read_bytes()).hexdigest()
                continue
            node = index
            for part in name[len(ASAR) + 1:].split("/"):
                node = node["files"][part]
            if node.get("unpacked") or node["size"] < 0 or int(node["offset"]) < 0:
                raise ValueError(f"Expected a packed ASAR file: {name}")
            archive.seek(8 + size + int(node["offset"]))
            data = archive.read(node["size"])
            if len(data) != node["size"]:
                raise ValueError(f"Truncated ASAR file: {name}")
            hashes[name] = hashlib.sha256(data).hexdigest()
            integrity = node.get("integrity", {})
            if integrity.get("algorithm") == "SHA256" and hashes[name] != integrity["hash"]:
                raise ValueError(f"ASAR integrity mismatch: {name}")
    return hashes


def audit(app, previous):
    root = (Path("/Applications") / app / "Contents").resolve(strict=True)
    info = plistlib.loads(bundled(root, "Info.plist").read_bytes())
    if info["CFBundleIdentifier"] != previous["CFBundleIdentifier"]:
        raise ValueError(f"Unexpected bundle identifier for {app}")
    extensions = {}
    for path in sorted(root.rglob("*.appex")):
        plist = bundled(root, path / "Contents/Info.plist")
        ext = plistlib.loads(plist.read_bytes())
        extensions[str(path.relative_to(root))] = {
            "CFBundleIdentifier": ext["CFBundleIdentifier"],
            "NSExtensionPointIdentifier": ext["NSExtension"]["NSExtensionPointIdentifier"],
        }
    hashes = measure(root, previous["sha256"])
    changed = [name for name, digest in hashes.items() if digest != previous["sha256"][name]]
    return {
        "CFBundleIdentifier": info["CFBundleIdentifier"],
        **{key: info[key] for key in VERSION_KEYS},
        "sha256": hashes,
        "extensions": extensions,
        "comparison": {
            "baseline": BASELINE.name,
            **{key: previous[key] for key in VERSION_KEYS},
            "changed": changed,
            "unchangedCount": len(hashes) - len(changed),
        },
    }


if __name__ == "__main__":
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    report = {brand: audit(app, baseline[brand]) for brand, app in APPS.items()}
    print(json.dumps(report, indent=2))
