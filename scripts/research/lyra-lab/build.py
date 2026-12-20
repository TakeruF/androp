#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build a local, sandboxed research app. Never modifies production packaging."""
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = ROOT/'build/native-13910'
FINAL = OUT/'anDrop Lyra Lab.app'
WORKER = OUT/'compiled/debug/nekodrop-xiaomi'
UPSTREAM = '583ee5bcac07503a1f341a458d14b8ecdbc17167'


def run(*args):
    subprocess.run(list(map(str, args)), check=True)


def build(stage):
    app = stage/'anDrop Lyra Lab.app'
    contents = app/'Contents'
    mac = contents/'MacOS'
    resources = contents/'Resources'
    mac.mkdir(parents=True)
    resources.mkdir()
    info = dict(CFBundleIdentifier='local.androp.LyraLab', CFBundleName='anDrop Lyra Lab',
                CFBundleExecutable='LyraLab', CFBundlePackageType='APPL', CFBundleVersion='13910',
                CFBundleShortVersionString='0.1', CFBundleDevelopmentRegion='ja',
                CFBundleLocalizations=['ja', 'zh-Hans'], CFBundleIconFile='AppIcon',
                LSMinimumSystemVersion='14.0', NSHighResolutionCapable=True,
                NSLocalNetworkUsageDescription='Find your Xiaomi or Redmi phone and transfer a 13-byte test file on your private Wi-Fi.',
                NSBonjourServices=['_lyra-mdns._udp', '_mi-connect._udp'])
    (contents/'Info.plist').write_bytes(plistlib.dumps(info))
    for name in ('AppIcon.icns', 'LICENSE', 'NOTICE.md'):
        shutil.copy2(ROOT/name, resources/name)
    shutil.copy2(HERE/'LICENSE.hyperclix.txt', resources/'LICENSE.hyperclix.txt')
    shutil.copy2(OUT/'nekodrop/LICENSE', resources/'LICENSE.nekodrop.txt')
    (resources/'Worker.txt').write_text(
        'Standalone nekodrop-xiaomi (GPL-2.0-only)\nhttps://github.com/zheznanohana/nekodrop/tree/'
        + UPSTREAM + '\nLocal changes for explicit single-device tests, December 2026.\n'
        + 'See scripts/research/lyra-lab/worker in the anDrop working tree.\n')
    run('xcrun', 'swiftc', '-swift-version', '6', '-default-isolation', 'MainActor',
        '-parse-as-library', '-target', 'arm64-apple-macos14.0', '-module-cache-path',
        ROOT/'build/module-cache', HERE/'LyraLab.swift', '-o', mac/'LyraLab')
    run(sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onedir', '--name', 'LyraController',
        '--distpath', stage/'dist', '--workpath', OUT/'py-work', '--specpath', OUT,
        '--paths', ROOT/'Sources', '--exclude-module', 'pytest', HERE/'bridge.py')
    controller = resources/'Controller'
    shutil.copytree(stage/'dist/LyraController', controller, symlinks=True)
    # A stock upstream binary would automatically attempt receive authentication
    # with other advertised peers. Require the scoped worker, including its offline check.
    if subprocess.check_output(['git', '-C', OUT/'nekodrop', 'rev-parse', 'HEAD']).decode().strip() != UPSTREAM:
        raise SystemExit('Wrong NekoDrop revision.')
    binary = WORKER.read_bytes()
    if not all(tag in binary for tag in (b'ANDROP_LYRA_ONLY_PEER', b'--lyra-check-identity',
                                         b'discovery_ready', b'discovery_failed')):
        raise SystemExit('Build the supervised worker first.')
    shutil.copy2(WORKER, controller/WORKER.name)
    run(sys.executable, ROOT/'scripts/check-runtime.py', app, '--minimum', '14.0', '--arch', 'arm64')
    run('xattr', '-cr', app)
    host = stage/'host.plist'
    child = stage/'child.plist'
    host.write_bytes(plistlib.dumps({'com.apple.security.app-sandbox': True,
                                      'com.apple.security.network.client': True,
                                      'com.apple.security.network.server': True}))
    child.write_bytes(plistlib.dumps({'com.apple.security.app-sandbox': True, 'com.apple.security.inherit': True}))
    magic = {b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xfe\xed\xfa\xcf', b'\xca\xfe\xba\xbf'}
    for path in sorted(controller.rglob('*'), key=lambda p: -len(p.parts)):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open('rb') as f:
            if f.read(4) not in magic:
                continue
        options = ['--entitlements', child] if path.parent == controller else []
        run('codesign', '--force', '--sign', '-', *options, path)
    run('codesign', '--force', '--sign', '-', '--entitlements', host, app)
    run('codesign', '--verify', '--strict', '--deep', app)
    if FINAL.exists():
        if FINAL.is_symlink() or (FINAL/'Contents/Info.plist').read_bytes() != (contents/'Info.plist').read_bytes():
            raise SystemExit('Unexpected existing app in build directory')
        FINAL.rename(stage/'previous.app')
    try:
        app.rename(FINAL)
    except OSError:
        if (stage/'previous.app').exists():
            (stage/'previous.app').rename(FINAL)
        raise
    print(FINAL)


if __name__ == '__main__':
    OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=OUT, prefix='package-') as tmp:
        build(Path(tmp))
