#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Local ad-hoc build. Does not install or start either app."""
from pathlib import Path
import hashlib
import plistlib
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = ROOT/'build/native-union-13912'
APP = 'anDrop Native Lab.app'
ZIP = 'anDrop-Native-Lab-0.2-beta-arm64.zip'
BUNDLE = 'local.androp.NativeUnionLab'


def run(*args):
    subprocess.run(list(map(str, args)), check=True)


def build(stage):
    kit = stage/'anDrop Native Lab 0.2 beta'
    app = kit/APP
    contents = app/'Contents'
    mac = contents/'MacOS'
    resources = contents/'Resources'
    mac.mkdir(parents=True)
    resources.mkdir()
    location = 'Read the current Wi-Fi name to verify that the Mac can return to the same network after a test.'
    info = dict(CFBundleIdentifier=BUNDLE, CFBundleName='anDrop Native Lab', CFBundlePackageType='APPL',
                CFBundleExecutable='NativeLab', CFBundleVersion='13912', CFBundleShortVersionString="0.2",
                CFBundleDevelopmentRegion='ja', CFBundleLocalizations=['ja', 'zh-Hans'], CFBundleIconFile='AppIcon',
                LSMinimumSystemVersion='14.0', NSHighResolutionCapable=True,
                NSBluetoothAlwaysUsageDescription='Advertise a nearby receiver for one file sharing test.',
                NSLocalNetworkUsageDescription='Receive the 13-byte test file from your phone over a temporary Wi-Fi connection.',
                NSLocationUsageDescription=location, NSLocationWhenInUseUsageDescription=location)
    (contents/'Info.plist').write_bytes(plistlib.dumps(info))
    for name in ('AppIcon.icns', 'LICENSE', 'NOTICE.md'):
        shutil.copy2(ROOT/name, resources/name)
    shutil.copytree(ROOT/'ThirdPartyNotices', resources/'ThirdPartyNotices')
    run('xcrun','swiftc','-swift-version','6','-default-isolation','MainActor','-parse-as-library',
        '-module-cache-path',ROOT/'build/module-cache','-target','arm64-apple-macos14.0',
        HERE/'NativeLab.swift',HERE/'Radio.swift','-o',mac/'NativeLab')
    run(sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onedir', '--name', 'UnionController',
        '--distpath', stage/'dist', '--workpath', OUT/'py-work', '--specpath', OUT,
        '--paths', ROOT/'Sources', '--paths', HERE.parent/'virtual-p2p/device',
        '--exclude-module', 'pytest', HERE/'bridge.py')
    controller = resources/'Controller'
    shutil.copytree(stage/'dist/UnionController', controller, symlinks=True)
    run(sys.executable, ROOT/'scripts/check-runtime.py', app, '--minimum', '14.0', '--arch', 'arm64')
    run('xattr','-cr',app)
    run('codesign','--force','--deep','--sign','-',app)
    run('codesign','--verify','--strict','--deep',app)
    run(mac/'NativeLab','--offline-check')
    run(sys.executable, '-B', HERE/'smoke.py', controller/'UnionController')
    (kit/'anDropFixture.txt').write_bytes(b'anDropFixture')
    shutil.copy2(HERE/'test.zh-CN.md', kit/'test.zh-CN.md')
    run('ditto','-c','-k','--sequesterRsrc','--keepParent',kit,stage/ZIP)
    old = OUT/APP
    if old.exists():
        if old.is_symlink() or plistlib.loads((old/'Contents/Info.plist').read_bytes()).get('CFBundleIdentifier') != BUNDLE:
            raise RuntimeError('Unexpected existing bundle')
        old.rename(stage/'previous.app')
    try:
        app.rename(old)
    except OSError:
        if (stage/'previous.app').exists():
            (stage/'previous.app').rename(old)
        raise
    (stage/ZIP).replace(OUT/ZIP)
    (kit/'anDropFixture.txt').replace(OUT/'anDropFixture.txt')
    (OUT/'SHA256SUMS').write_text(''.join(
        hashlib.sha256((OUT/name).read_bytes()).hexdigest()+'  '+name+'\n' for name in (ZIP, 'anDropFixture.txt')))
    print(old)


if __name__ == '__main__':
    OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=OUT, prefix='package-') as tmp:
        build(Path(tmp))
