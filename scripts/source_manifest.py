# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026-2027 anDrop contributors
"""Explicit allowlist of build inputs, shared by build.py and the source packager.

build.py records the digest of these files in the app. The packager publishes
the same files, so a source archive can be matched to an app byte for byte.
"""
from pathlib import Path
import hashlib
import json
import re
import subprocess

FILES = (
    '.gitignore', 'AppIcon.icns', 'AppIcon.icns.license', 'LICENSE', 'NOTICE.md', 'NOTICE.en.md',
    'README.md', 'README.en.md', 'build.py', 'collect-licenses.py', 'icon.swift', 'release.json',
    'requirements.txt',
    'docs/LICENSE_AUDIT.md', 'docs/LICENSE_AUDIT.en.md', 'docs/RELEASE_COMPLIANCE.md',
    'docs/RELEASE_COMPLIANCE.en.md', 'docs/architecture.md', 'docs/architecture.en.md',
    'docs/building.md', 'docs/building.en.md', 'docs/licensing.md', 'docs/licensing.en.md',
    'docs/xiaomi-account.md', 'docs/xiaomi-account.en.md',
    'scripts/InstallerBackground.swift', 'scripts/build-mi.py', 'scripts/check-engine.py',
    'scripts/check-license-compliance.py',
    'scripts/check-runtime.py', 'scripts/check-sandbox.py', 'scripts/collect-rust-licenses.py',
    'scripts/dependency-sources.json', 'scripts/fetch-dependency-sources.py', 'scripts/fetch-sparkle.py',
    'scripts/huawei-auth-probe.py', 'scripts/huawei-file-batch.py', 'scripts/huawei-receive-channels.py',
    'scripts/huawei-receive-probe.py', 'scripts/huawei-transfer-probe.py', 'scripts/install-intel-deps.sh',
    'scripts/package-corresponding-source.py', 'scripts/package-dmg.py', 'scripts/release.py',
    'scripts/source_manifest.py', 'scripts/test-source-build.py',
)
# Directory, allowed suffixes. An empty suffix matches files without one.
TREES = (
    ('Sources', {'.swift', '.py'}),
    ('Resources', {'.svg', '.png', '.json', '.md', '.txt'}),
    ('NativeMi', {'.rs', '.py', '.toml', '.lock', '.md', '.txt'}),
    ('MiIntegration', {'.rs', '.py', '.patch'}),
    ('ThirdPartyNotices', {'.txt', '.md', '.rst', '.APACHE', '.BSD', ''}),
)
FORBIDDEN_NAMES = re.compile(
    r'(^|/)(\.DS_Store|\.env(\..*)?|private|logs|captures|received|fixtures|__pycache__)(/|$)'
    r'|\.(p12|pfx|key|pem|cer|mobileprovision|provisionprofile|pcap|pcapng|log|jsonl|apk|har)$', re.I)
SECRETS = {
    'private key': re.compile(rb'-----BEGIN [A-Z ]*PRIVATE KEY-----[\\nr\s]+[A-Za-z0-9+/=]{40}'),
    'access token': re.compile(rb'\b(ghp_|gho_|github_pat_|sk-ant-|xox[bap]-|AKIA)[A-Za-z0-9_-]{16,}'),
    'signing identity': re.compile(rb'Developer ID (Application|Installer): [^\n"\']{2,80}\([A-Z0-9]{10}\)'),
    'Xiaomi credential': re.compile(rb'(serviceToken|passToken|ssecurity)["\']?\s*[:=]\s*["\'][A-Za-z0-9+/=_-]{24,}["\']'),
    'hardware address': re.compile(rb'(?<![0-9A-Fa-f:])(?!02:00:00|00:00:00|[Ff]{2}:[Ff]{2})(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])'),
    'home directory': re.compile(rb'/Users/(?!private\b|runner\b|Shared\b|<)[A-Za-z0-9._-]+/'),
}


def allowed(name):
    if FORBIDDEN_NAMES.search(name):
        return False
    if name in FILES:
        return True
    path = Path(name)
    return any(path.parts[0] == root and len(path.parts) > 1 and path.suffix in suffixes
               for root, suffixes in TREES)


def digest(files):
    """Order-independent digest of {relative name: bytes}."""
    rows = [f'{hashlib.sha256(files[name]).hexdigest()}  {name}\n' for name in sorted(files)]
    return hashlib.sha256(''.join(rows).encode()).hexdigest()


def secrets(name, data):
    found = [label for label, pattern in SECRETS.items() if pattern.search(data)]
    home = str(Path.home()).encode()
    if len(home) > 8 and home in data:
        found.append('current home directory')
    return [f'{name}: {label}' for label in found]


def from_tree(root):
    """Read allowed files from a working tree or an extracted source archive."""
    root, result = Path(root), {}
    names = [name for name in FILES if (root/name).is_file()]
    for folder, _ in TREES:
        if (root/folder).is_dir():
            names += [p.relative_to(root).as_posix() for p in (root/folder).rglob('*') if p.is_file()]
    for name in names:
        if (root/name).is_symlink():
            raise SystemExit(f'Source files must not be links: {name}')
        if allowed(name):
            result[name] = (root/name).read_bytes()
    return result


def from_commit(root, commit):
    """Read allowed files from a commit, independent of the working tree."""
    listing = subprocess.check_output(['git', '-C', str(root), 'ls-tree', '-r', '-z', commit]).split(b'\0')
    rows = []
    for row in filter(None, listing):
        meta, name = row.split(b'\t', 1)
        mode, kind, blob = meta.decode().split()
        name = name.decode()
        if allowed(name):
            if kind != 'blob' or mode == '120000':
                raise SystemExit(f'Source files must be regular files: {name}')
            rows.append((name, blob))
    output = subprocess.run(['git', '-C', str(root), 'cat-file', '--batch'], check=True, stdout=subprocess.PIPE,
                            input=''.join(blob + '\n' for _, blob in rows).encode()).stdout
    result, at = {}, 0
    for name, blob in rows:
        end = output.index(b'\n', at)
        size = int(output[at:end].split()[2])
        result[name] = output[end+1:end+1+size]
        at = end + size + 2
    return result


def git_state(root):
    """Return (commit, list of changed build inputs); commit is None outside this repository."""
    def git(*args):
        return subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True)
    top = git('rev-parse', '--show-toplevel')
    # A copy inside another checkout's ignored build folder must not borrow that checkout's commit.
    if top.returncode or Path(top.stdout.strip()).resolve() != Path(root).resolve():
        return None, []
    commit = git('rev-parse', 'HEAD').stdout.strip()
    committed, current = from_commit(root, commit), from_tree(root)
    return commit, sorted(name for name in committed.keys() | current.keys()
                          if committed.get(name) != current.get(name))


def upstream(root):
    """Describe the pinned SDK without trusting a label in the documentation."""
    script = Path(root)/'NativeMi/prepare.py'
    if not script.is_file():
        return None
    text = script.read_text()
    return {'name': 'XiaomiInterconnect', 'version': 'v0.1.0',
            'url': re.search(r"^URL = '([^']+)'", text, re.M).group(1),
            'commit': re.search(r"^REV = '([0-9a-f]{40})'", text, re.M).group(1),
            'license': 'AGPL-3.0-only'}


def record(root, version, build, official=False):
    """Source.json content for one app build."""
    root = Path(root)
    config = json.loads((root/'release.json').read_text())
    commit, changed = git_state(root)
    info = root/'SOURCE-INFO.json'
    if commit is None and info.is_file():
        # Building from a published archive keeps the identity of that archive.
        published = json.loads(info.read_text())
        commit = published.get('commit')
        if published.get('source_digest') != digest(from_tree(root)):
            changed = ['edited source archive']
    if official and (commit is None or changed):
        raise SystemExit('Developer ID builds must use committed sources so that their Corresponding Source can be '
                         'published. ' + ('Changed: ' + ', '.join(changed[:8]) if changed else 'No commit found.'))
    links = {key: value.format(version=version, build=build) for key, value in config['source'].items()}
    return {'format': 1, 'version': version, 'build': str(build), 'license': 'GPL-3.0-only',
            'commit': commit, 'modified': changed, 'source_digest': digest(from_tree(root)),
            # Local builds have no matching public release. Do not link them to one.
            'official': official, **(links if official else {'page': f'https://github.com/{config["repository"]}'})}
