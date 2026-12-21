# SPDX-License-Identifier: GPL-3.0-only
"""Create and test the opt-in beta ZIP independently of release.py and Sparkle."""
from pathlib import Path
import hashlib
import platform
import plistlib
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'build/vendor-beta'
APP = OUT / 'anDrop Beta.app'


def verify(app):
    contents = app / 'Contents'
    info = plistlib.loads((contents/'Info.plist').read_bytes())
    share = plistlib.loads((contents/'PlugIns/anDropShare.appex/Contents/Info.plist').read_bytes())
    if (info.get('CFBundleIdentifier') != 'com.takeruf.anDrop.beta'
            or share['CFBundleIdentifier'] != info['CFBundleIdentifier'] + '.Share'
            or any(key.startswith('NSLocation') for plist in (info, share) for key in plist)
            or info.get('anDropDisplayVersion') != '1.4.0-beta'
            or info['CFBundleURLTypes'][0]['CFBundleURLSchemes'] != ['androp-beta']
            or info['NSServices'][0]['NSPortName'] != 'anDrop Beta'
            or any(k.startswith('SU') for k in info)
            or any(plist['CFBundleShortVersionString'] != '1.4.0'
                   or plist['CFBundleVersion'] != '14044' for plist in (info, share))):
        raise ValueError('Unexpected beta identity or update channel')
    from PyInstaller.archive.readers import CArchiveReader
    engine = CArchiveReader(str(contents/'Resources/Engine/anDropEngine'))
    modules = set(engine.open_embedded_archive('PYZ.pyz').toc)
    if ('direct_receive' in modules or not {'lyra_receive', 'lyra_guest_receive', 'lyra_transfer', 'lyra_advertise',
            'lyra_discovery', 'lyra_kcp', 'lyra_channel', 'native_discovery', 'honor_native',
            'honor_discovery', 'honor_contact', 'honor_ble', 'vivo_discovery', 'vivo_receive', 'vivo_native', 'vivo_pc',
            'vivo_connbase', 'vivo_request', 'network_routes', 'android_files', 'huawei_runtime',
            'huawei_dtcp', 'huawei_onehop', 'peer_metadata', 'union_sender'} <= modules):
        raise ValueError('Unexpected beta transport modules')
    subprocess.run(['codesign', '--verify', '--strict', '--deep', app], check=True)
    subprocess.run([sys.executable, ROOT/'scripts/check-sandbox.py', app], check=True)
    subprocess.run([sys.executable, ROOT/'scripts/check-runtime.py', app,
                    '--minimum', '14.0', '--arch', platform.machine()], check=True)
    subprocess.run([contents/'MacOS/anDrop', '--beta-offline-check'], timeout=30, check=True)


def main():
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        stage = Path(folder)
        archive = stage / ('anDrop-1.4.0-beta-' + platform.machine() + '.zip')
        subprocess.run(['ditto', '-c', '-k', '--norsrc', '--keepParent', APP, archive], check=True)
        with zipfile.ZipFile(archive) as package:
            if package.testzip() or any(name.lower().endswith(('.dex', '.vdex', '.odex', '.smali', '.apk',
                                                              '.p12', '.keystore', 'libnstackx_dfile.dylib', 'libnstackx_dmsg.so', 'libnf_onehop.so'))
                                        or not name.startswith(APP.name + '/') for name in package.namelist()):
                raise ValueError('Unexpected beta archive contents')
        subprocess.run(['ditto', '-x', '-k', archive, stage/'unpacked'], check=True)
        verify(stage/'unpacked'/APP.name)
        target = archive.replace(OUT/archive.name)
        print(target.name, target.stat().st_size, hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()
