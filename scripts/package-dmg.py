#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Build the Finder installer using the same dmgbuild environment as the betas."""
import json
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile

import dmgbuild


def package(app, output):
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
    if app.name != 'anDrop.app' or info['CFBundleIdentifier'] != 'com.takeruf.anDrop':
        raise ValueError('Expected the anDrop application bundle')
    version = info['CFBundleShortVersionString']
    archs = subprocess.check_output(
        ['lipo', '-archs', app / 'Contents/MacOS/anDrop'], text=True).split()
    labels = {'arm64': 'Apple Silicon', 'x86_64': 'Intel'}
    architecture = ' + '.join(labels[key] for key in archs)
    with tempfile.TemporaryDirectory(prefix='androp-installer-') as temp:
        folder = Path(temp)
        subprocess.run(['xcrun', 'swift', Path(__file__).with_name('InstallerBackground.swift'),
                        folder, version, architecture], check=True)
        layout = json.loads((folder / 'layout.json').read_text())
        width, height = layout['width'], layout['height']
        x, y = layout['appX'], layout['iconY']
        dmgbuild.build_dmg(str(output), f'anDrop {version}', settings={
            'files': [str(app)], 'symlinks': {'Applications': '/Applications'},
            'format': 'UDZO', 'icon': str(app / 'Contents/Resources/AppIcon.icns'),
            'window_rect': ((120, 90), (width, height)),
            'icon_size': 96, 'text_size': 13,
            'icon_locations': {app.name: (x, y), 'Applications': (width - x, y)},
            # dmgbuild combines both scale factors into one multi-resolution TIFF.
            'background': str(folder / 'install.png'),
            'show_status_bar': False, 'show_tab_view': False, 'show_pathbar': False,
            'show_toolbar': False, 'show_sidebar': False, 'show_item_info': False,
            'default_view': 'icon-view', 'arrange_by': None,
        })


if __name__ == '__main__':
    package(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).absolute())
