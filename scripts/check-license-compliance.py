#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026-2027 anDrop contributors
"""Check that an app, its source archives and the download page belong together.

Run this before publishing. Every problem is listed and the exit status is 1.
"""
from pathlib import Path
import argparse
import hashlib
import json
import platform
import plistlib
import re
import subprocess
import sys
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import source_manifest as manifest  # noqa: E402

ARCHS = {0x0100000c: 'arm64', 0x01000007: 'x86_64'}
# SHA-256 of the unmodified license texts.
GPL = '3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986'
AGPL = '8486a10c4393cee1c25392769ddd3b2d6c242d6ec7928e1414efff7dfb2f07ef'
APP_FILES = ('LICENSE', 'NOTICE.md', 'NOTICE.en.md', 'ThirdPartyNotices/README.txt', 'ThirdPartyNotices/RUNTIMES.txt',
             'ThirdPartyNotices/Python-LICENSE.txt', 'ThirdPartyNotices/OpenSSL-LICENSE.txt',
             'ThirdPartyNotices/Sparkle-LICENSE.txt', 'ThirdPartyNotices/pyinstaller-COPYING.txt',
             'ThirdPartyNotices/cryptography-rust/LICENSES.txt')
MI_FILES = ('Mi-AGPL.txt', 'Mi-Notice.md', 'Mi-source.zip', 'ThirdPartyNotices/anDropMi/README.txt',
            'ThirdPartyNotices/anDropMi/LICENSES.txt', 'ThirdPartyNotices/anDropMi/rust-dependencies.json',
            'ThirdPartyNotices/anDropMi/Rust-standard-library-COPYRIGHT.html')
SOURCE_FILES = ('LICENSE', 'NOTICE.md', 'NOTICE.en.md', 'build.py', 'requirements.txt', 'release.json',
                'Sources/main.swift', 'Sources/engine.py', 'Sources/ShareViewController.swift',
                'ThirdPartyNotices/README.txt', 'SOURCE-README.txt', 'SOURCE-INFO.json')
MI_SOURCE_FILES = ('LICENSE', 'README.txt', 'NativeMi/main.rs', 'NativeMi/network.rs', 'NativeMi/prepare.py',
                   'NativeMi/Cargo.toml', 'NativeMi/Cargo.lock')


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Report:
    def __init__(self):
        self.problems, self.passed = [], []

    def check(self, condition, label, detail=''):
        (self.passed if condition else self.problems).append(label + (f': {detail}' if detail and not condition else ''))
        return bool(condition)


def architecture(path):
    header = path.read_bytes()[:8]
    return ARCHS.get(int.from_bytes(header[4:8], 'little')) if header[:4] == b'\xcf\xfa\xed\xfe' else None


def read_zip(path, report):
    """Return {name: bytes}; reject damaged, duplicate and unsafe entries."""
    with zipfile.ZipFile(path) as archive:
        names = [item.filename for item in archive.infolist() if not item.is_dir()]
        unsafe = [n for n in names if n.startswith('/') or '..' in Path(n).parts or '\\' in n]
        report.check(archive.testzip() is None, f'{path.name}: archive is intact')
        report.check(len(names) == len(set(names)) and not unsafe, f'{path.name}: file names are safe')
        return {name: archive.read(name) for name in names}


def check_app(app, version, build, report, legacy=False):
    """Check the files inside one app. Return what the source archives must match."""
    app = Path(app)
    resources, info = app/'Contents/Resources', plistlib.loads((app/'Contents/Info.plist').read_bytes())
    arch = architecture(app/'Contents/MacOS/anDrop')
    label = f'app {arch}'
    report.check(arch, f'{label}: known processor')
    report.check((info['CFBundleShortVersionString'], info['CFBundleVersion']) == (version, build),
                 f'{label}: version {version} ({build})', f"{info['CFBundleShortVersionString']} ({info['CFBundleVersion']})")
    helper = app/'Contents/MacOS/anDropMi'
    wanted = ('LICENSE', 'NOTICE.md', 'ThirdPartyNotices/README.txt') if legacy else APP_FILES
    if helper.is_file():
        wanted += MI_FILES[:3] if legacy else MI_FILES
        report.check(architecture(helper) == arch, f'{label}: anDropMi uses the same processor')
    else:
        extra = [name for name in MI_FILES if (resources/name).exists()]
        report.check(not extra, f'{label}: no anDropMi files without anDropMi', ', '.join(extra))
    missing = [name for name in wanted if not (resources/name).is_file() or not (resources/name).stat().st_size]
    report.check(not missing, f'{label}: license files', ', '.join(missing))
    if not missing:
        report.check(sha((resources/'LICENSE').read_bytes()) == GPL, f'{label}: complete GPL-3.0 text')
        if helper.is_file():
            report.check(sha((resources/'Mi-AGPL.txt').read_bytes()) == AGPL, f'{label}: complete AGPL-3.0 text')
    if sys.platform == 'darwin':
        result = subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app)], capture_output=True, text=True)
        report.check(not result.returncode, f'{label}: valid signature', result.stderr.strip())
    state = {'arch': arch, 'mi': (resources/'Mi-source.zip').read_bytes() if (resources/'Mi-source.zip').is_file() else None}
    if legacy:
        return state
    if not report.check((resources/'Source.json').is_file(), f'{label}: Source.json'):
        return state
    source = json.loads((resources/'Source.json').read_text())
    state.update(commit=source['commit'], digest=source['source_digest'], official=source['official'])
    report.check((source['version'], source['build']) == (version, build), f'{label}: Source.json version and build')
    report.check(not source['modified'], f'{label}: built from committed files', ', '.join(source['modified'][:6]))
    if helper.is_file():
        mi = source.get('mi') or {}
        report.check(state['mi'] and mi.get('source_sha256') == sha(state['mi']), f'{label}: Mi-source.zip matches Source.json')
        if not missing:
            notice = (resources/'Mi-Notice.md').read_text()
            commit = mi.get('upstream', {}).get('commit', 'missing')
            report.check(commit in notice and version in notice and build in notice,
                         f'{label}: Mi-Notice.md names this build')
        state['lock'] = mi.get('cargo_lock_sha256')
    return state


def check_private(name, files, report, skip=()):
    found = [item for path, data in files.items() if not path.startswith(skip) for item in manifest.secrets(path, data)]
    found += [f'{path}: file type' for path in files if not path.startswith(skip) and manifest.FORBIDDEN_NAMES.search(path)]
    report.check(not found, f'{name}: no private data', '; '.join(found[:8]))


def check_source(path, version, build, apps, report, repository=None, legacy=False):
    files = read_zip(path, report)
    missing = [name for name in SOURCE_FILES if name not in files and not (legacy and name == 'NOTICE.en.md')]
    if not report.check(not missing, f'{path.name}: required files', ', '.join(missing)):
        return
    info = json.loads(files['SOURCE-INFO.json'])
    inputs = {n: d for n, d in files.items() if n not in ('SOURCE-README.txt', 'SOURCE-INFO.json')}
    outside = [name for name in inputs if not manifest.allowed(name)]
    report.check(not outside, f'{path.name}: only allowed files', ', '.join(outside[:8]))
    digest = manifest.digest(inputs)
    report.check((info['version'], info['build']) == (version, build), f'{path.name}: version and build')
    report.check(info['source_digest'] == digest, f'{path.name}: digest in SOURCE-INFO.json')
    report.check(sha(files['LICENSE']) == GPL, f'{path.name}: complete GPL-3.0 text')
    check_private(path.name, files, report)
    for app in apps:
        if not legacy:
            report.check(app.get('digest') == digest and app.get('commit') == info['commit'],
                         f"{path.name}: same source as the {app['arch']} app")
    if repository:
        try:
            committed = manifest.digest(manifest.from_commit(repository, info['commit']))
        except subprocess.CalledProcessError:
            committed = None
        report.check(committed == digest, f"{path.name}: same files as commit {info['commit'][:12]}")


def blob(data):
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def check_mi_source(path, version, build, apps, report, legacy=False):
    files = read_zip(path, report)
    missing = [name for name in MI_SOURCE_FILES if name not in files and not (legacy and name == 'README.txt')]
    if not report.check(not missing, f'{path.name}: required files', ', '.join(missing)):
        return
    info = json.loads(files['SOURCE-INFO.json'])
    lock = files['NativeMi/Cargo.lock']
    report.check((info['version'], info['build']) == (version, build), f'{path.name}: version and build')
    report.check(sha(files['LICENSE']) == AGPL, f'{path.name}: complete AGPL-3.0 text')
    report.check(files.get('build/native-mi/Cargo.lock') == lock, f'{path.name}: one Cargo.lock')
    check_private(path.name, files, report, skip=('vendor/', 'build/mi-upstream/'))
    # Every locked crate must be present and unchanged.
    wanted = set(re.findall(r'^checksum = "([0-9a-f]{64})"', lock.decode(), re.M))
    seen, changed = set(), []
    for name in files:
        if name.startswith('vendor/') and name.count('/') == 2 and name.endswith('/.cargo-checksum.json'):
            crate, record = name.rsplit('/', 1)[0], json.loads(files[name])
            seen.add(record['package'])
            changed += [f'{crate}/{n}' for n, h in record['files'].items() if sha(files.get(f'{crate}/{n}', b'')) != h]
    report.check(seen == wanted and not changed, f'{path.name}: source of all {len(wanted)} locked crates', ', '.join(changed[:4]))
    if 'NativeMi/upstream-files.txt' in files:
        rows = [line.split('  ', 1) for line in files['NativeMi/upstream-files.txt'].decode().splitlines()]
        wrong = [name for object_id, name in rows if blob(files.get('build/mi-upstream/' + name, b'')) != object_id]
        report.check(not wrong, f'{path.name}: {len(rows)} unchanged upstream files', ', '.join(wrong[:4]))
        report.check(manifest.upstream(ROOT)['commit'].encode() in files['NativeMi/CHANGES.md'],
                     f'{path.name}: change list names the upstream commit')
    elif not legacy:
        report.check(False, f'{path.name}: upstream file list')
    for app in apps:
        if not report.check(app['mi'], f"{path.name}: the {app['arch']} app contains Mi-source.zip"):
            continue
        report.check(info['mi_source_sha256'] == sha(app['mi']), f"{path.name}: made from the {app['arch']} app's Mi-source.zip")
        if not legacy:
            report.check(app.get('lock') == sha(lock), f"{path.name}: same Cargo.lock as the {app['arch']} app")


def check_release(path, folder, version, build, report):
    """Check source-<build>.json, which the release notes and the download page use."""
    release = json.loads(path.read_text())
    report.check((release['version'], str(release['build'])) == (version, build), f'{path.name}: version and build')
    for item in release['sources']:
        file = folder/item['file']
        data = file.read_bytes() if file.is_file() else b''
        report.check((len(data), sha(data)) == (item['bytes'], item['sha256']), f"{path.name}: {item['file']} size and SHA-256")
    return release


def check_site(path, release, report):
    """Compare the download page metadata with the release metadata."""
    site = json.loads(path.read_text())
    report.check((site['version'], site['build']) == (release['version'], release['build']), 'download page: version and build')
    listed = {item['file']: (item['bytes'], item['sha256'], item['license']) for item in site.get('sources', [])}
    wanted = {item['file']: (item['bytes'], item['sha256'], item['license']) for item in release['sources']}
    report.check(listed == wanted, 'download page: source archives', ', '.join(sorted(wanted.keys() ^ listed.keys())))


def check_online(base, release, report):
    """Download each archive the way a visitor does."""
    third_party = release['third_party_source']
    rows = [(item, base + item['file']) for item in release['sources']]
    rows.append((dict(third_party, file=third_party['url'].rsplit('/', 1)[1]), third_party['url']))
    for item, url in rows:
        digest, size = hashlib.sha256(), 0
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'source-check'})
            with urllib.request.urlopen(request, timeout=60) as response:
                while chunk := response.read(1 << 20):
                    digest.update(chunk)
                    size += len(chunk)
        except OSError as error:
            report.check(False, f"online: {item['file']}", str(error))
            continue
        report.check((item.get('bytes', size), item['sha256']) == (size, digest.hexdigest()), f"online: {item['file']}")


def main():
    config = json.loads((ROOT/'release.json').read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', default=config['version'])
    parser.add_argument('--build', default=str(config['build']))
    parser.add_argument('--app', type=Path, action='append', default=[], help='repeat for each processor')
    parser.add_argument('--source', type=Path, default=ROOT/'build/source', help='folder with the source archives')
    parser.add_argument('--single-architecture', action='store_true', help='for a release with one processor')
    parser.add_argument('--release', action='store_true', help='also require Developer ID builds')
    parser.add_argument('--legacy', action='store_true', help='for apps built before Source.json existed')
    parser.add_argument('--site', type=Path, help='androp-beta.json of the download page')
    parser.add_argument('--online', action='store_true', help='download the published archives and compare them')
    args = parser.parse_args()
    report = Report()
    apps = [check_app(app, args.version, args.build, report, args.legacy) for app in args.app]
    archs = sorted(str(app['arch']) for app in apps)
    expected = [platform.machine()] if args.single_architecture else ['arm64', 'x86_64']
    if apps:
        report.check(archs == expected, 'apps: ' + ' and '.join(expected), ', '.join(archs))
        report.check(len({app['mi'] and sha(app['mi']) for app in apps}) == 1, 'apps: one Mi-source.zip')
    if args.release:
        report.check(apps and all(app.get('official') for app in apps), 'apps: Developer ID release builds')
    metadata = args.source/f'source-{args.build}.json'
    if report.check(metadata.is_file(), f'{metadata.name} exists'):
        release = check_release(metadata, args.source, args.version, args.build, report)
        names = [item['file'] for item in release['sources']]
        main_name = f'anDrop-{args.version}-{args.build}-source.zip'
        mi_name = f'anDropMi-{args.version}-{args.build}-source.zip'
        needs_mi = any(app['mi'] for app in apps) or mi_name in names
        report.check(names == [main_name] + [mi_name] * needs_mi, 'source archives for every bundled program', ', '.join(names))
        inside = manifest.git_state(ROOT)[0]
        if (args.source/main_name).is_file():
            check_source(args.source/main_name, args.version, args.build, apps, report, ROOT if inside else None, args.legacy)
        if needs_mi and (args.source/mi_name).is_file():
            check_mi_source(args.source/mi_name, args.version, args.build, apps, report, args.legacy)
        if args.site:
            check_site(args.site, release, report)
        if args.online:
            check_online(config['source']['download'].format(version=args.version, build=args.build), release, report)
    for label in report.passed:
        print('ok    ' + label)
    for label in report.problems:
        print('FAIL  ' + label)
    print(f'{len(report.passed)} checks passed, {len(report.problems)} failed.')
    if args.legacy:
        print('Apps without Source.json: this does not show that the archive is the source of the app. '
              'docs/LICENSE_AUDIT.md describes the comparison for those builds.')
    return 1 if report.problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
