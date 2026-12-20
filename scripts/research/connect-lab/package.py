# SPDX-License-Identifier: GPL-3.0-only
"""Sign only the isolated Connect Lab bundle. No URL handlers or sharing extensions."""
from pathlib import Path
import plistlib
import subprocess
import sys


def sign(path, permissions=None):
    args = ['codesign', '--force', '--sign', '-', '--timestamp=none']
    if permissions is not None:
        entitlements.write_bytes(plistlib.dumps({'com.apple.security.' + key: True for key in permissions}))
        args.extend(['--entitlements', entitlements])
    subprocess.run([*args, path], check=True)


app, stage = map(Path, sys.argv[1:])
entitlements = stage / 'rights.plist'
contents = app / 'Contents'
engine = contents / 'Resources' / 'Engine'
info = dict(CFBundleExecutable='ConnectLab', CFBundleIdentifier='local.androp.ConnectLab',
            CFBundleName='anDrop Connect Lab', CFBundleDisplayName='anDrop Connect Lab 0.5 β',
            CFBundleShortVersionString='0.5', CFBundleVersion='5', CFBundlePackageType='APPL',
            CFBundleIconFile='AppIcon', CFBundleDevelopmentRegion='ja', LSMinimumSystemVersion='14.0',
            NSBluetoothAlwaysUsageDescription='Bluetooth でスマホの共有信号や接続開始を調べます。',
            NSLocalNetworkUsageDescription='同じ LAN の共有信号を調べます。vivo では選択時だけ指定したスマホに応答します。',
            NSBonjourServices=['_lyra-mdns._udp', '_mi-connect._udp'])
(contents / 'Info.plist').write_bytes(plistlib.dumps(info))
zh = contents / 'Resources/zh-Hans.lproj'
zh.mkdir()
(zh / 'InfoPlist.strings').write_bytes(plistlib.dumps(dict(
    NSBluetoothAlwaysUsageDescription='通过蓝牙检测手机互传广播或连接请求。',
    NSLocalNetworkUsageDescription='检测局域网互传信号。仅在选择回复时向指定的 vivo 手机回复一次。')))
exe = engine / 'Listen'
for request, expected in [(b'self_check\n', b'checked\n'), (b'bad\n', b'invalid\n')]:
    if subprocess.check_output([exe], input=request, timeout=15) != expected:
        raise SystemExit('packaged helper failed')
for path in sorted(engine.rglob('*'), key=lambda p: -len(p.parts)):
    if path.is_symlink():
        continue
    if path.suffix == '.framework' and path.is_dir():
        sign(path)
    if path.is_file():
        with path.open('rb') as f:
            if f.read(4) in (bytes.fromhex('cffaedfe'), bytes.fromhex('cafebabe'), bytes.fromhex('cafebabf')):
                sign(path, ['app-sandbox', 'inherit'] if path == exe else None)
sign(app, ['app-sandbox', 'network.client', 'network.server', 'device.bluetooth'])
