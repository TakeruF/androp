#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Render documentation images from production SwiftUI views with mock data only."""
from pathlib import Path
import json
import plistlib
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RELEASE = json.loads((ROOT / 'release.json').read_text())
OUTPUT = ROOT / 'docs/images'
OUTPUT.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='androp-docs-') as temp:
    stage = Path(temp)
    app = stage / 'Documentation.app/Contents'
    (app / 'MacOS').mkdir(parents=True)
    (app / 'Resources').mkdir()
    (app / 'Info.plist').write_bytes(plistlib.dumps({
        'CFBundleExecutable': 'Documentation',
        'CFBundleIdentifier': 'org.androp.documentation-preview',
        'CFBundlePackageType': 'APPL',
        'CFBundleShortVersionString': RELEASE['version'],
        'CFBundleVersion': str(RELEASE['build']),
    }))
    shutil.copytree(ROOT / 'Resources/BrandLogos', app / 'Resources/BrandLogos')
    shutil.copytree(ROOT / 'Resources/FileIcons', app / 'Resources/FileIcons')
    shutil.copyfile(ROOT / 'AppIcon.icns', app / 'Resources/AppIcon.icns')
    source = (ROOT / 'Sources/main.swift').read_text()
    source = source.split('let app = NSApplication.shared')[0]
    # The settings view normally reads the system Computer Name. Replace it only
    # in this disposable documentation build; never read it into an image.
    original = 'var deviceName: String { Host.current().localizedName ?? ProcessInfo.processInfo.hostName }'
    assert original in source, 'Review the mock Computer Name override after a source change.'
    source = source.replace(original, 'var deviceName: String { "Studio Mac" }')
    # Expand only the mock Settings viewport so its update controls and footer
    # remain visible in one documentation image. Production remains scrollable.
    viewport = 'height: min(640, (NSScreen.main?.visibleFrame.height ?? 740) - 100)'
    assert viewport in source
    source = source.replace(viewport, 'height: 1100')
    # Show every mock recipient action without a screen-dependent scroll crop.
    # The production picker keeps its bounded, scrollable viewport.
    grid_limit = 'return min(300, max(96, visibleHeight - 220))'
    assert grid_limit in source
    source = source.replace(grid_limit, 'return 1000')
    source += (ROOT / 'scripts/DocumentationPreview.swift').read_text()
    generated = stage / 'main.swift'
    generated.write_text(source)
    executable = app / 'MacOS/Documentation'
    subprocess.run([
        'swiftc', '-swift-version', '6', '-default-isolation', 'MainActor',
        '-module-cache-path', str(stage / 'module-cache'),
        *[str(ROOT / 'Sources' / name) for name in
          ['AppUpdates.swift', 'FileAccess.swift', 'FileIcons.swift', 'FinderReveal.swift', 'PhotosImporter.swift', 'Localization.swift', 'Peer.swift', 'ReceiveAccessPolicy.swift', 'TransferProgress.swift', 'Diagnostics.swift', 'DiagnosticTrace.swift', 'HuaweiLANDiscovery.swift', 'TransferTrial.swift','AdvertisementRotation.swift','RadioTrialBeacon.swift', 'BrandLogos.swift']],
        str(generated), '-o', str(executable),
    ], check=True)
    # This renders views to PNGs without starting the app delegate, Bluetooth,
    # transfer engine, notifications, status item, login item or an actual transfer.
    subprocess.run([str(executable), str(OUTPUT)], check=True)

# AppKit may add EXIF resolution data. Keep only image/color chunks so no
# incidental text or EXIF metadata reaches the documentation repository.
for image in OUTPUT.glob('*.png'):
    data = image.read_bytes()
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    clean = bytearray(data[:8])
    offset = 8
    while offset < len(data):
        size = int.from_bytes(data[offset:offset + 4], 'big')
        end = offset + size + 12
        assert end <= len(data), f'Truncated PNG: {image.name}'
        if data[offset + 4:offset + 8] not in (b'tEXt', b'iTXt', b'zTXt', b'eXIf', b'tIME'):
            clean.extend(data[offset:end])
        offset = end
    image.write_bytes(clean)
