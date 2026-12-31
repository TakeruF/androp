# SPDX-License-Identifier: AGPL-3.0-only
"""Assemble the local host from 14153, offline. Never edit a PR checkout."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
WORK = HERE.parent.parent
BASE = WORK.parent / "local-14153" / "mi"
OUT = WORK / "mi-unified"
ARCHIVE = BASE / "Mi-source.zip"
EXPECTED = "01bffec03f3c7cd6844ce6bfd526375d0edbd84c844f1b924196364cb500e832"
TARGETS = {"arm64": "aarch64-apple-darwin", "x86_64": "x86_64-apple-darwin"}


def unified_notice(text):
    previous = ("The Xiaomi account compatibility option uses a separate local sign-in. "
                "Turn it off to resume your existing link.")
    if text.count(previous) != 1:
        raise ValueError("Review the Xiaomi registration instructions")
    return text.replace(previous, "Xiaomi Account uses one local sign-in in anDrop. "
                        "After upgrading, scan once to link this Mac again. "
                        "The previous registrations are not used or removed.")


def main():
    if hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() != EXPECTED:
        raise SystemExit("Check the 14153 source archive and review adapter hooks before rebuilding")
    target_dir = Path(os.environ.get("CARGO_TARGET_DIR", WORK / "mi-target")).resolve()
    with tempfile.TemporaryDirectory(dir=WORK, prefix="mi-build-") as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(ARCHIVE) as archive:
            archive.extractall(root)
        generated = root / "build/native-mi/src"
        subprocess.run(["/usr/bin/patch", "-s", "-p1", "-F0", "-i", HERE / "host.patch"],
                       cwd=generated, check=True)
        shutil.copyfile(HERE / "delivery.rs", generated / "delivery.rs")
        notice = unified_notice((BASE / "Mi-Notice.md").read_text()).replace("(14153)", "(14154, local)")
        notice += ("\nThe local host passes the Mac name, installs the SDK's authenticated "
                   "same-account receive policy and hands completed files to anDrop. "
                   "NativeMi/ and the upstream SDK remain as shipped in 14153. "
                   "Build the prepared build/native-mi tree, which includes these host integrations.\n")
        readme = root / "README.md"
        readme.write_text(notice + "\n" + readme.read_text().split("\n\n", 1)[1])
        for arch, target in TARGETS.items():
            subprocess.run(["cargo", "build", "--offline", "--locked", "--release",
                            "--target", target, "--target-dir", target_dir,
                            "--manifest-path", generated.parent / "Cargo.toml"],
                           check=True, env=dict(os.environ, MACOSX_DEPLOYMENT_TARGET="14.0"))
            (OUT / arch).mkdir(parents=True, exist_ok=True)
            shutil.copy2(target_dir / target / "release/androp-mi", OUT / arch / "androp-mi")
        with zipfile.ZipFile(OUT / "Mi-source.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            for item in sorted(root.rglob("*")):
                if item.is_file():
                    archive.write(item, item.relative_to(root))
        (OUT / "Mi-Notice.md").write_text(notice)
        for name in ("Mi-dependencies.txt", "Mi-AGPL.txt"):
            shutil.copyfile(BASE / name, OUT / name)


if __name__ == "__main__":
    main()
