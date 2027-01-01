#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026-2027 anDrop contributors
"""Create the source archives that accompany one anDrop build.

Files come from a commit through an explicit allowlist, never from a folder
scan. With --app, the archive must match the source digest inside each app.
"""
from pathlib import Path
import argparse
import hashlib
import json
import re
import runpy
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import source_manifest as manifest  # noqa: E402
write_zip = runpy.run_path(str(ROOT/'scripts/build-mi.py'))['write_zip']
README = '''anDrop {version} ({build}): Corresponding Source

License: GPL-3.0-only. See LICENSE and NOTICE.md. This program comes without warranty.
Commit: {commit}
SOURCE-INFO.json lists the digest of these files. The same digest is stored in
the app at Contents/Resources/Source.json.

Build a locally signed app on macOS with Xcode 26 or later and Python 3.14:

    python3.14 -m venv .venv
    .venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
    ANDROP_BUNDLE_ID=local.androp.source ANDROP_BUILD={build} ANDROP_VERSION={version} \\
        .venv/bin/python build.py

No Apple Developer account or existing anDrop app is needed. The first build
downloads the pinned Sparkle release. On an Intel Mac, follow the Intel section
in docs/building.en.md.
{helper}
Third-party sources: scripts/fetch-dependency-sources.py downloads the exact
versions pinned in scripts/dependency-sources.json. Our own copies are at
{third_party}

Release page: {page}
'''
HELPER = '''
anDropMi (AGPL-3.0-only) is a separate program in Contents/MacOS. This archive
contains its adapter in NativeMi/. build.py also builds it, which needs stable
Rust and downloads the upstream SDK and crates. To build offline, extract
build/mi-upstream/ and vendor/ from {mi_archive} into this folder first.
'''


def vendored(folder, lock):
    """Read crate sources and check them against the crates.io checksums in Cargo.lock."""
    wanted = set(re.findall(r'^checksum = "([0-9a-f]{64})"', lock, re.M))
    files, seen = {}, set()
    for crate in sorted(p for p in Path(folder).iterdir() if p.is_dir()):
        record = json.loads((crate/'.cargo-checksum.json').read_text())
        seen.add(record['package'])
        for name, expected in record['files'].items():
            data = (crate/name).read_bytes()
            if hashlib.sha256(data).hexdigest() != expected:
                raise SystemExit(f'Vendored crate was changed: {crate.name}/{name}')
            files[f'vendor/{crate.name}/{name}'] = data
        files[f'vendor/{crate.name}/.cargo-checksum.json'] = (crate/'.cargo-checksum.json').read_bytes()
    if seen != wanted:
        raise SystemExit(f'vendor/ does not match Cargo.lock: {len(wanted-seen)} missing, {len(seen-wanted)} extra')
    return files


def upstream_files(folder, present):
    """Return SDK files that are missing from present, verified against the pinned Git object IDs."""
    result = {}
    for line in (ROOT/'NativeMi/upstream-files.txt').read_text().splitlines():
        object_id, name = line.split('  ', 1)
        data = (folder/name).read_bytes()
        if hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest() != object_id:
            raise SystemExit(f'Upstream file was changed: {name}')
        if present.get('build/mi-upstream/' + name, data) != data:
            raise SystemExit(f'The shipped archive differs from the pinned commit: {name}')
        result['build/mi-upstream/' + name] = data
    return result


def checked(files):
    found = [item for name, data in files.items() for item in manifest.secrets(name, data)]
    found += [f'{name}: file type' for name in files if manifest.FORBIDDEN_NAMES.search(name)]
    if found:
        raise SystemExit('Remove private data before packaging source:\n' + '\n'.join(found))
    return files


def release_notes(release, base, repository):
    """Section for the GitHub release notes, in the language of the existing notes."""
    helper = any(item['license'] == 'AGPL-3.0-only' for item in release['sources'])
    lines = ['### 开源许可与源代码', '', 'anDrop 主程序采用 GPL-3.0-only 许可。' + (
        '小米同账号互传使用独立组件 anDropMi，该组件基于 [XiaomiInterconnect](https://github.com/YunZiA/xiaomi-interconnect) '
        '修改，采用 AGPL-3.0-only 许可。' if helper else ''), '', '本版本对应的完整源代码及构建说明可免费下载：', '']
    for item in release['sources']:
        lines += [f"- [{item['file']}]({base}{item['file']})（{item['license']}）  ", f"  SHA-256 `{item['sha256']}`"]
    third_party = release['third_party_source']
    lines += [f"- [第三方依赖源代码]({third_party['url']})（各组件适用其自身许可）  ", f"  SHA-256 `{third_party['sha256']}`"]
    if f'github.com/{repository}/' not in release['page']:
        lines += ['', '页面底部由 GitHub 自动生成的“Source code”是下载网站的源代码，不是 anDrop 的源代码。']
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', default='HEAD')
    parser.add_argument('--version', required=True)
    parser.add_argument('--build', required=True)
    parser.add_argument('--app', type=Path, action='append', default=[])
    parser.add_argument('--mi-source', type=Path, help='Mi-source.zip that was shipped in the app')
    parser.add_argument('--vendor', type=Path, help='output of cargo vendor --locked')
    parser.add_argument('--readme', type=Path, help='replacement instructions for an earlier build')
    parser.add_argument('--mi-readme', type=Path, help='additional instructions for an earlier anDropMi')
    parser.add_argument('--upstream', type=Path, help='SDK checkout; adds verified files that an earlier Mi-source.zip lacks')
    parser.add_argument('--output', type=Path, default=ROOT/'build/source')
    args = parser.parse_args()
    if bool(args.mi_source) != bool(args.vendor):
        parser.error('--mi-source and --vendor are used together')
    commit = manifest.subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', args.commit + '^{commit}'],
                                              text=True).strip()
    files = checked(manifest.from_commit(ROOT, commit))
    for required in ('LICENSE', 'NOTICE.md', 'build.py', 'requirements.txt', 'release.json', 'Sources/main.swift',
                     'Sources/engine.py', 'Sources/ShareViewController.swift', 'ThirdPartyNotices/README.txt'):
        if required not in files:
            raise SystemExit(f'Missing build input in {commit}: {required}')
    digest = manifest.digest(files)
    config = json.loads((ROOT/'release.json').read_text())
    page = config['source']['page'].format(version=args.version, build=args.build)
    for app in args.app:
        record = json.loads((app/'Contents/Resources/Source.json').read_text())
        expected = (args.version, args.build, commit, digest)
        if (record['version'], record['build'], record['commit'], record['source_digest']) != expected:
            raise SystemExit(f'{app} was not built from {commit}')
    args.output.mkdir(parents=True, exist_ok=True)
    name = f'anDrop-{args.version}-{args.build}-source.zip'
    mi_name = f'anDropMi-{args.version}-{args.build}-source.zip'
    helper = HELPER.format(mi_archive=mi_name) if args.mi_source else ''
    readme = args.readme.read_text() if args.readme else README
    readme = readme.format(version=args.version, build=args.build, commit=commit, page=page, helper=helper,
                           third_party=config['third_party_source']['url'])
    info = {'format': 1, 'version': args.version, 'build': args.build, 'license': 'GPL-3.0-only',
            'commit': commit, 'source_digest': digest, 'files': len(files)}
    files['SOURCE-README.txt'] = readme.encode()
    files['SOURCE-INFO.json'] = (json.dumps(info, indent=2) + '\n').encode()
    write_zip(args.output/name, files)
    outputs = [(name, 'GPL-3.0-only')]
    if args.mi_source:
        with zipfile.ZipFile(args.mi_source) as archive:
            inner = {item.filename: archive.read(item) for item in archive.infolist() if not item.is_dir()}
        checked({n: d for n, d in inner.items() if not n.startswith('build/mi-upstream/')})
        lock = inner['NativeMi/Cargo.lock'].decode()
        inner.update(vendored(args.vendor, lock))
        inner.update({name: data for name, data in files.items() if name.startswith('MiIntegration/')})
        if args.upstream:
            inner.update(upstream_files(args.upstream, inner))
        if args.mi_readme:
            inner['SOURCE-README.txt'] = args.mi_readme.read_text().format(
                version=args.version, build=args.build, commit=commit, page=page).encode()
        inner['SOURCE-INFO.json'] = (json.dumps({
            'format': 1, 'version': args.version, 'build': args.build, 'license': 'AGPL-3.0-only', 'commit': commit,
            'mi_source_sha256': hashlib.sha256(args.mi_source.read_bytes()).hexdigest(),
            'cargo_lock_sha256': hashlib.sha256(lock.encode()).hexdigest()}, indent=2) + '\n').encode()
        inner.setdefault('LICENSE', inner['build/mi-upstream/LICENSE'])
        write_zip(args.output/mi_name, inner)
        outputs.append((mi_name, 'AGPL-3.0-only'))
    release = {'version': args.version, 'build': int(args.build), 'commit': commit, 'page': page,
               'third_party_source': config['third_party_source'], 'sources': []}
    for item, license_id in outputs:
        data = (args.output/item).read_bytes()
        release['sources'].append({'file': item, 'license': license_id, 'bytes': len(data),
                                   'sha256': hashlib.sha256(data).hexdigest()})
        print(f'{hashlib.sha256(data).hexdigest()}  {item}  {len(data)}')
    (args.output/f'source-{args.build}.json').write_text(json.dumps(release, indent=2) + '\n')
    # Release assets work before the download page is updated.
    base = page.replace('/releases/tag/', '/releases/download/') + '/'
    (args.output/f'source-{args.build}.md').write_text(release_notes(release, base, config['repository']))


if __name__ == '__main__':
    main()
