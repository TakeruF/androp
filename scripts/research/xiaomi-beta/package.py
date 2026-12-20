#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build the Xiaomi test ZIP separately from the public release and its updater."""
import argparse
import datetime
import hashlib
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from PyInstaller.archive.readers import CArchiveReader

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
VERSION, BUILD = '1.4.0-xiaomi-beta.2', '14031'
BUNDLE, NAME = 'com.takeruf.anDrop.beta', 'anDrop Beta'
DIST = ROOT / 'dist' / VERSION
PRIVATE = DIST / 'private'
ARCHIVE = PRIVATE / (NAME + '.xcarchive')
OPTIONS = PRIVATE / 'ExportOptions.plist'
APP = NAME + '.app'
BASENAME = 'anDrop-' + VERSION + '-arm64'
GUIDE = '小米互传测试说明.txt'


def run(*cmd):
    subprocess.run(cmd, check=True)


def require(test, message):
    if not test:
        raise SystemExit(message)


def verify(app, *, notarized):
    contents = app / 'Contents'
    extension = contents / 'PlugIns/anDropShare.appex'
    for path, suffix in ((app, ''), (extension, '.Share')):
        info = plistlib.loads((path / 'Contents/Info.plist').read_bytes())
        require(info.get('CFBundleIdentifier') == BUNDLE + suffix and info.get('CFBundleVersion') == BUILD
                and info.get('CFBundleShortVersionString') == VERSION.split('-')[0]
                and info.get('CFBundleDisplayName') == NAME and info.get('LSMinimumSystemVersion') == '14.0'
                and not any(k.startswith(('SU', 'NSLocation')) for k in info), 'Incorrect bundle metadata')
    info = plistlib.loads((contents / 'Info.plist').read_bytes())
    require(info['anDropDisplayVersion'] == VERSION
            and info['CFBundleURLTypes'][0]['CFBundleURLSchemes'] == ['androp-beta']
            and info['NSServices'][0]['NSPortName'] == NAME
            and set(info['NSBonjourServices']) == {'_lyra-mdns._udp', '_mi-connect._udp'}
            and info.get('NSLocalNetworkUsageDescription') and info.get('NSBluetoothAlwaysUsageDescription'),
            'Incorrect sharing or discovery settings')
    engine = contents / 'Resources/Engine/anDropEngine'
    image = CArchiveReader(str(engine))
    modules = set(image.open_embedded_archive('PYZ.pyz').toc)
    required = {'native_discovery', 'vendor_lan', 'network_routes', 'lyra_discovery', 'lyra_advertise',
                'lyra_receive', 'lyra_transfer', 'lyra_kcp', 'lyra_channel', 'huawei_runtime'}
    forbidden = {'honor_native', 'honor_contact', 'union_sender', 'union_probe', 'transfer_trial',
                 'direct_receive', 'listener', 'trial_samples'}
    require('worker' in image.toc and 'beta_worker' not in image.toc and required <= modules
            and not forbidden.intersection(modules) and not any(k.startswith('vivo_') for k in modules),
            'Incorrect engine profile')
    run('codesign', '--verify', '--deep', '--strict', app)
    run(sys.executable, ROOT / 'scripts/check-sandbox.py', app)
    run(sys.executable, ROOT / 'scripts/check-runtime.py', app, '--minimum', '14.0', '--arch', 'arm64')
    identities = set()
    for path in (app, extension, engine, contents / 'MacOS/anDropLivePhoto'):
        details = subprocess.check_output(['codesign', '-dv', '--verbose=4', path],
                                          stderr=subprocess.STDOUT, text=True)
        match = re.search(r'^Authority=(Developer ID Application: .+)$', details, re.M)
        team = re.search(r'^TeamIdentifier=([A-Z0-9]{10})$', details, re.M)
        require(match and team and 'runtime' in details and 'Timestamp=' in details, 'Developer ID signature required')
        identities.add((match[1], team[1]))
    require(len(identities) == 1, 'Inconsistent developer identities')
    if notarized:
        run('xcrun', 'stapler', 'validate', app)
        run('spctl', '--assess', '--type', 'execute', '--verbose=2', app)
    subprocess.run([contents / 'MacOS/anDrop', '--beta-offline-check'], check=True, timeout=30)
    return identities.pop()


def prepare():
    app = ROOT / 'build/xiaomi-beta' / APP
    identity, team = verify(app, notarized=False)
    require(not PRIVATE.exists(), 'The private archive already exists. Do not replace it.')
    target = ARCHIVE / 'Products/Applications' / APP
    target.parent.mkdir(parents=True)
    run('ditto', app, target)
    run('codesign', '--verify', '--deep', '--strict', target)
    props = dict(ApplicationPath='Applications/' + APP, CFBundleIdentifier=BUNDLE,
                 CFBundleShortVersionString=VERSION.split('-')[0], CFBundleVersion=BUILD,
                 SigningIdentity=identity, Team=team)
    info = dict(ArchiveVersion=2, CreationDate=datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None),
                Name=NAME, SchemeName=NAME, ApplicationProperties=props)
    (ARCHIVE / 'Info.plist').write_bytes(plistlib.dumps(info))
    OPTIONS.write_bytes(plistlib.dumps(dict(method='developer-id', destination='upload',
                                            signingStyle='manual', signingCertificate=identity, teamID=team)))


def submit():
    require(not (PRIVATE / 'submitted').exists(), 'This build was already submitted.')
    settings = plistlib.loads(OPTIONS.read_bytes())
    require(settings['method'] == 'developer-id' and settings['destination'] == 'upload', 'Notarization only')
    app = ARCHIVE / 'Products/Applications' / APP
    require(verify(app, notarized=False) == (settings['signingCertificate'], settings['teamID']),
            'Unexpected archive identity')
    run('xcodebuild', '-exportArchive', '-archivePath', ARCHIVE, '-exportPath', PRIVATE / 'upload',
        '-exportOptionsPlist', OPTIONS, '-allowProvisioningUpdates')
    (PRIVATE / 'submitted').write_text(BUILD)


def package():
    require((PRIVATE / 'submitted').read_text() == BUILD, 'Archive must be submitted first')
    require(not (DIST / 'public').exists(), 'Keep the existing package intact')
    with tempfile.TemporaryDirectory(dir=PRIVATE) as work:
        tmp = Path(work)
        app = tmp / 'stage' / BASENAME / APP
        app.parent.mkdir(parents=True)
        for attempt in range(21):
            export = tmp / f'export-{attempt}'
            result = subprocess.run(['xcodebuild', '-exportNotarizedApp', '-archivePath', ARCHIVE,
                                     '-exportPath', export], capture_output=True, text=True)
            if result.returncode == 0:
                break
            diagnostic = result.stdout + result.stderr
            if 'is processing and not ready for distribution' not in diagnostic or attempt == 20:
                raise SystemExit(diagnostic)
            print('Notarization is processing. Checking the same submission in 30 seconds.', flush=True)
            time.sleep(30)
        run('ditto', export / APP, app)
        verify(app, notarized=True)
        guide = HERE / 'guide.zh-CN.txt'
        shutil.copyfile(guide, app.parent / GUIDE)
        assets = tmp / 'assets'
        assets.mkdir()
        output = assets / (BASENAME + '.zip')
        run('ditto', '-c', '-k', '--norsrc', '--keepParent', app.parent, output)
        with zipfile.ZipFile(output) as entries:
            require(entries.testzip() is None, 'Invalid archive')
            for name in entries.namelist():
                require(name.startswith(BASENAME + '/') and not name.lower().endswith(
                    ('.apk', '.dex', '.vdex', '.p12', '.key', '.pem.key', '.log', '.xcarchive', '.dmg')),
                    'Unexpected file in beta ZIP')
        run('ditto', '-x', '-k', output, tmp / 'test')
        unpacked = tmp / 'test' / BASENAME
        require({item.name for item in unpacked.iterdir()} == {APP, GUIDE}
                and (unpacked / GUIDE).read_bytes() == guide.read_bytes(), 'Bad package contents')
        verify(unpacked / APP, notarized=True)
        checksum = hashlib.sha256(output.read_bytes()).hexdigest() + '  ' + output.name + '\n'
        (assets / 'SHA256SUMS.txt').write_text(checksum)
        print(checksum, end='')
        assets.rename(DIST / 'public')


if __name__ == '__main__':
    actions = {'prepare': prepare, 'submit': submit, 'package': package}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=actions)
    actions[parser.parse_args().action]()
