#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026-2027 anDrop contributors
"""Build a source archive in an empty folder, without this repository or a signing identity."""
from pathlib import Path
import argparse
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import zipfile


def extract(path, folder, keep=lambda name: True):
    with zipfile.ZipFile(path) as archive:
        for item in archive.infolist():
            if not item.is_dir() and keep(item.filename):
                archive.extract(item, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='anDrop-<version>-<build>-source.zip')
    parser.add_argument('--mi-source', type=Path, help='anDropMi source archive; builds the helper offline')
    parser.add_argument('--python', default=sys.executable, help='Python with requirements.txt installed')
    parser.add_argument('--option', action='append', default=[], help='extra build.py option')
    args = parser.parse_args()
    # Only --xiaomi-dev builds the helper, and build.py does not combine it with another option.
    options = args.option or (['--xiaomi-dev'] if args.mi_source else [])
    with tempfile.TemporaryDirectory(prefix='androp-source-test-') as temporary:
        folder = Path(temporary).resolve()/'source'
        extract(args.source, folder)
        if args.mi_source:
            extract(args.mi_source, folder, lambda name: name.startswith(('vendor/', 'build/mi-upstream/')))
        info = json.loads((folder/'SOURCE-INFO.json').read_text())
        # Signing settings and build shortcuts of this Mac must not reach the test.
        env = {key: value for key, value in os.environ.items() if not key.startswith(('ANDROP_', 'GIT_'))}
        env.update(ANDROP_BUNDLE_ID='local.androp.source', ANDROP_VERSION=info['version'], ANDROP_BUILD=info['build'],
                   PYTHONDONTWRITEBYTECODE='1', GIT_CEILING_DIRECTORIES=str(folder.parent))
        subprocess.run([args.python, '-B', folder/'build.py', *options], check=True, env=env, cwd=folder)
        apps = list((folder/'build').glob('*.app'))
        if len(apps) != 1:
            raise SystemExit(f'Expected one app, found {len(apps)}')
        app = apps[0]
        plist = plistlib.loads((app/'Contents/Info.plist').read_bytes())
        source = json.loads((app/'Contents/Resources/Source.json').read_text())
        expected = (info['version'], info['build'], info['commit'], info['source_digest'], [])
        actual = (plist['CFBundleShortVersionString'], plist['CFBundleVersion'], source['commit'], source['source_digest'],
                  source['modified'])
        if actual != expected:
            raise SystemExit(f'The app does not match the archive: {actual} instead of {expected}')
        helper = app/'Contents/MacOS/anDropMi'
        if args.mi_source and not helper.is_file():
            raise SystemExit('The app was built without anDropMi, so --mi-source was not tested.')
        subprocess.run(['codesign', '--verify', '--deep', '--strict', app], check=True)
    print(f"Built {info['version']} ({info['build']}) from the source archive{' with anDropMi' if args.mi_source else ''}, with a local signature.")


if __name__ == '__main__':
    main()
