#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026-2027 anDrop contributors
"""Build anDropMi from source with its notices and source archive.

The output folder can be passed to build.py through ANDROP_MI_DIR. With a
vendor/ folder, as in a published source archive, no crate is downloaded.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import platform
import runpy
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import source_manifest as manifest  # noqa: E402

TARGETS = {'arm64': 'aarch64-apple-darwin', 'x86_64': 'x86_64-apple-darwin'}
# These scripts are needed to rebuild the helper from Mi-source.zip alone.
TOOLS = ('scripts/build-mi.py', 'scripts/collect-rust-licenses.py', 'scripts/source_manifest.py')
README = '''anDropMi {version} ({build}): source code

License: AGPL-3.0-only. See LICENSE. This program comes without warranty.
Upstream: {name} {upstream_version}, {url}
Commit: {commit}
Changes: see NativeMi/CHANGES.md

NativeMi/             host adapter, preparation script, Cargo.toml and Cargo.lock
build/mi-upstream/    unmodified upstream files at the commit above
build/native-mi/      generated source tree that was compiled; recreated by NativeMi/prepare.py
vendor/               source of every locked crate (only in the complete anDropMi source archive)

Build on macOS with Xcode, Python 3.11 or later and stable Rust ({rustc} was used):

    rustup target add aarch64-apple-darwin x86_64-apple-darwin
    python3 scripts/build-mi.py --arch arm64 --arch x86_64

The result is build/mi/<arch>/androp-mi. Without vendor/, Cargo downloads the
crates fixed by Cargo.lock from crates.io. The complete archive is at:
{page}
'''


def tools_environment():
    env, tools = dict(os.environ), ROOT/'build/mi-tools'
    if (tools/'cargo/bin/cargo').is_file():
        env.update(CARGO_HOME=str(tools/'cargo'), RUSTUP_HOME=str(tools/'rustup'),
                   PATH=str(tools/'cargo/bin') + os.pathsep + env['PATH'])
    if not shutil.which('cargo', path=env['PATH']):
        raise SystemExit('Install stable Rust with Cargo to build anDropMi.')
    return env


def write_zip(path, files):
    """Write a reproducible archive from {name: bytes}."""
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(files):
            item = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            item.external_attr = 0o100644 << 16
            archive.writestr(item, files[name])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--arch', action='append', choices=TARGETS)
    parser.add_argument('--output', type=Path, default=ROOT/'build/mi')
    parser.add_argument('--version')
    parser.add_argument('--build')
    parser.add_argument('--vendor-only', type=Path, metavar='FOLDER', help='only store the source of every locked crate')
    args = parser.parse_args()
    if args.vendor_only:
        folder = args.vendor_only.resolve()
        if folder.exists() and not (folder/'adler2/.cargo-checksum.json').is_file():
            raise SystemExit(f'Not a vendor folder, refusing to replace it: {folder}')
        if folder.exists():
            shutil.rmtree(folder)
        subprocess.run([sys.executable, '-B', ROOT/'NativeMi/prepare.py'], check=True)
        subprocess.run(['cargo', 'vendor', '--locked', '--manifest-path', ROOT/'build/native-mi/Cargo.toml', folder],
                       check=True, env=tools_environment(), stdout=subprocess.DEVNULL)
        return
    config = json.loads((ROOT/'release.json').read_text())
    version = args.version or os.environ.get('ANDROP_VERSION', config['version'])
    build = args.build or os.environ.get('ANDROP_BUILD', str(config['build']))
    archs = list(dict.fromkeys(args.arch or [platform.machine()]))
    subprocess.run([sys.executable, '-B', ROOT/'NativeMi/prepare.py'], check=True)
    env, project = tools_environment(), ROOT/'build/native-mi'
    vendor, options = ROOT/'vendor', []
    if vendor.is_dir():
        options = ['--offline', '--config', 'source.crates-io.replace-with="vendored"',
                   '--config', f'source.vendored.directory={json.dumps(str(vendor))}']
    cargo_home = env.get('CARGO_HOME', str(Path.home()/'.cargo'))
    # Keep local folder names out of the shipped helper's panic messages.
    flags = [f'--remap-path-prefix={cargo_home}=/cargo', f'--remap-path-prefix={ROOT}=/androp']
    env.update(MACOSX_DEPLOYMENT_TARGET=os.environ.get('ANDROP_MIN_OS', config['minimum_macos']),
               CARGO_ENCODED_RUSTFLAGS='\x1f'.join(flags),
               CARGO_TARGET_DIR=env.get('CARGO_TARGET_DIR', str(ROOT/'build/mi-target')))
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    helpers = {}
    for arch in archs:
        subprocess.run(['cargo', 'build', '--release', '--locked', *options, '--target', TARGETS[arch],
                        '--manifest-path', project/'Cargo.toml'], check=True, env=env)
        helper = output/arch/'androp-mi'
        helper.parent.mkdir(exist_ok=True)
        shutil.copyfile(Path(env['CARGO_TARGET_DIR'])/TARGETS[arch]/'release/androp-mi', helper)
        helper.chmod(0o755)
        helpers[arch] = hashlib.sha256(helper.read_bytes()).hexdigest()
    licenses = runpy.run_path(str(ROOT/'scripts/collect-rust-licenses.py'))['collect']
    summary = licenses(project/'Cargo.toml', output/'ThirdPartyNotices', options=options, env=env)

    sdk = manifest.upstream(ROOT)
    links = {key: value.format(version=version, build=build) for key, value in config['source'].items()}
    values = dict(version=version, build=build, name=sdk['name'], upstream_version=sdk['version'], url=sdk['url'],
                  commit=sdk['commit'], rustc=summary['rustc'], **links)
    adapter = {name: data for name, data in manifest.from_tree(ROOT).items()
               if name.startswith('NativeMi/') or name in TOOLS or name == 'release.json'}
    files = dict(adapter)
    for line in (ROOT/'NativeMi/upstream-files.txt').read_text().splitlines():
        name = 'build/mi-upstream/' + line.split('  ', 1)[1]
        files[name] = (ROOT/name).read_bytes()
    for path in project.rglob('*'):
        if path.is_file() and (path.parent == project or project/'src' in path.parents):
            files[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    files['LICENSE'] = files['build/mi-upstream/LICENSE']
    files['README.txt'] = README.format(**values).encode()
    leaks = [item for name, data in files.items() if not name.startswith('build/mi-upstream/')
             for item in manifest.secrets(name, data)]
    if leaks:
        raise SystemExit('Remove private data before packaging source:\n' + '\n'.join(leaks))
    write_zip(output/'Mi-source.zip', files)
    shutil.copyfile(ROOT/'build/mi-upstream/LICENSE', output/'Mi-AGPL.txt')
    notice = (ROOT/'NativeMi/NOTICE.md').read_text()
    for key, value in values.items():
        notice = notice.replace('{' + key + '}', value)
    (output/'Mi-Notice.md').write_text(notice)
    (output/'Mi-build.json').write_text(json.dumps({
        'format': 1, 'version': version, 'build': build, 'license': 'AGPL-3.0-only', 'upstream': sdk,
        'adapter_digest': manifest.digest({n: d for n, d in adapter.items() if n.startswith('NativeMi/')}),
        'cargo_lock_sha256': hashlib.sha256(files['NativeMi/Cargo.lock']).hexdigest(),
        'source_sha256': hashlib.sha256((output/'Mi-source.zip').read_bytes()).hexdigest(),
        'rustc': summary['rustc'], 'helpers': helpers}, indent=2) + '\n')
    print(output)


if __name__ == '__main__':
    main()
