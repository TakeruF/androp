#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026-2027 anDrop contributors
"""Write the notices for the Rust code that is linked into anDropMi.

Cargo.lock also lists packages for other systems, build scripts and macros.
Only packages reachable through normal dependencies for the shipped Apple
targets are reported as linked. An unknown license or missing text is an error.
"""
from pathlib import Path
import argparse
import hashlib
import json
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ('aarch64-apple-darwin', 'x86_64-apple-darwin')
# Licenses that can be combined with AGPL-3.0-only when their notices are kept.
ACCEPTED = {'0BSD', 'AGPL-3.0-only', 'Apache-2.0', 'Apache-2.0 WITH LLVM-exception', 'BSD-2-Clause', 'BSD-3-Clause',
            'BSL-1.0', 'CC0-1.0', 'ISC', 'MIT', 'MIT-0', 'Unicode-3.0', 'Unlicense', 'Zlib'}
SUPPLEMENTS = {name: ('objc2-LICENSE.md', 'MIT.txt') for name in ('block2', 'dispatch2', 'objc2', 'objc2-encode')}
NOTICE = re.compile(r'^(LICEN[CS]E|COPYING|COPYRIGHT|NOTICE|UNLICENSE|PATENTS)', re.I)


def acceptable(expression):
    """Evaluate an SPDX expression. Cargo also permits the older MIT/Apache-2.0 form."""
    tokens = re.findall(r'\(|\)|[^\s()]+', expression.replace('/', ' OR '))

    def either():
        value = both()
        while tokens and tokens[0] == 'OR':
            tokens.pop(0)
            value = both() or value
        return value

    def both():
        value = single()
        while tokens and tokens[0] == 'AND':
            tokens.pop(0)
            value = single() and value
        return value

    def single():
        if not tokens:
            raise ValueError(expression)
        token = tokens.pop(0)
        if token == '(':
            value = either()
            if not tokens or tokens.pop(0) != ')':
                raise ValueError(expression)
            return value
        if len(tokens) > 1 and tokens[0] == 'WITH':
            tokens.pop(0)
            token += ' WITH ' + tokens.pop(0)
        return token in ACCEPTED

    value = either()
    if tokens:
        raise ValueError(expression)
    return value


def graph(metadata):
    """Return ({linked ids}, {build-time ids}) for one target."""
    packages = {p['id']: p for p in metadata['packages']}
    nodes = {n['id']: n for n in metadata['resolve']['nodes']}

    def macro(identifier):
        return any('proc-macro' in t['kind'] for t in packages[identifier]['targets'])

    linked, build, queue = set(), set(), [(metadata['resolve']['root'], True)]
    while queue:
        identifier, runtime = queue.pop()
        runtime = runtime and not macro(identifier)
        seen = linked if runtime else build
        if identifier in seen:
            continue
        seen.add(identifier)
        for dependency in nodes[identifier]['deps']:
            kinds = {kind['kind'] for kind in dependency['dep_kinds']}
            if None in kinds:
                queue.append((dependency['pkg'], runtime))
            if 'build' in kinds:
                queue.append((dependency['pkg'], False))
    return linked, build - linked


def collect(manifest, output, targets=TARGETS, options=(), cargo='cargo', env=None, component='anDropMi',
            own='included in Mi-source.zip', standard_notices=True):
    linked, build, packages = {}, {}, {}
    for target in targets:
        raw = subprocess.check_output([cargo, 'metadata', '--format-version', '1', '--locked', *options,
                                       '--manifest-path', str(manifest), '--filter-platform', target], env=env)
        metadata = json.loads(raw)
        packages.update({p['id']: p for p in metadata['packages']})
        for ids, rows in zip(graph(metadata), (linked, build)):
            for identifier in ids:
                rows.setdefault(identifier, []).append(target.split('-')[0])
    build = {i: t for i, t in build.items() if i not in linked}
    problems, texts, entries = [], {}, []
    for identifier in sorted(linked, key=lambda i: (packages[i]['name'], packages[i]['version'])):
        package = packages[identifier]
        label = f"{package['name']} {package['version']}"
        license_id, folder = package['license'], Path(package['manifest_path']).parent
        if not license_id or not acceptable(license_id):
            problems.append(f'{label}: review license {license_id!r}')
        files = []
        if package['source']:
            found = sorted(p for p in folder.iterdir() if p.is_file() and NOTICE.match(p.name))
            found += [ROOT/'NativeMi/licenses'/name for name in SUPPLEMENTS.get(package['name'], ()) if not found]
            if not found:
                problems.append(f'{label}: no license text in the package')
            for path in found:
                text = path.read_text(errors='replace').replace('\r\n', '\n').strip() + '\n'
                key = hashlib.sha256(text.encode()).hexdigest()
                texts.setdefault(key, (text, []))[1].append(f'{label} ({path.name})')
                files.append(path.name)
        entries.append({'name': package['name'], 'version': package['version'], 'license': license_id,
                        'authors': package['authors'], 'targets': linked[identifier], 'files': files,
                        'source': f"https://crates.io/crates/{package['name']}/{package['version']}"
                                  if package['source'] else own})
    sysroot = Path(subprocess.check_output(['rustc', '--print', 'sysroot'], text=True, env=env).strip())
    standard = sysroot/'share/doc/rust/COPYRIGHT-library.html'
    if standard_notices and not standard.is_file():
        problems.append('Rust standard library notices: install the rust-docs or default rustup profile')
    if problems:
        raise SystemExit('Rust license review needed:\n- ' + '\n- '.join(problems))
    compiler = subprocess.check_output(['rustc', '--version'], text=True, env=env).strip()
    output = Path(output)
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    if standard_notices:
        shutil.copyfile(standard, output/'Rust-standard-library-COPYRIGHT.html')
    lines = [f'{component}: third-party Rust code', '',
             f'{len(entries)} packages are linked into {component} for: {", ".join(targets)}.',
             'Full texts: LICENSES.txt. Identical texts are printed once, followed by every package that uses them.',
             f'It also links the Rust standard library ({compiler}). See Rust-standard-library-COPYRIGHT.html.'
             if standard_notices else
             'It also links the Rust standard library: MIT OR Apache-2.0, https://www.rust-lang.org/policies/licenses',
             '', 'Linked packages', '']
    lines += [f"{e['name']} {e['version']}: {e['license']}" + ('' if len(e['targets']) == len(targets) else
              f" [{', '.join(e['targets'])} only]") + (f"\n  Authors: {', '.join(e['authors'])}" if e['authors'] else '')
              + f"\n  {e['source']}" for e in entries]
    tools = sorted({f"{packages[i]['name']} {packages[i]['version']}: {packages[i]['license']}" for i in build})
    lines += ['', 'Used only while building (macros and build scripts, not linked)', '', *tools]
    (output/'README.txt').write_text('\n'.join(lines) + '\n')
    blocks = []
    for text, users in sorted(texts.values(), key=lambda row: row[1][0]):
        blocks.append('=' * 78 + '\n' + '\n'.join(users) + '\n' + '=' * 78 + '\n\n' + text)
    (output/'LICENSES.txt').write_text('\n'.join(blocks))
    summary = {'format': 1, 'rustc': compiler, 'targets': list(targets), 'linked': entries, 'build_only': tools}
    (output/'rust-dependencies.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1) + '\n')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=ROOT/'build/native-mi/Cargo.toml')
    parser.add_argument('--output', type=Path, default=ROOT/'build/mi/ThirdPartyNotices')
    parser.add_argument('--component', default='anDropMi')
    parser.add_argument('--own-source', default='included in Mi-source.zip')
    parser.add_argument('--without-standard-library', action='store_true', help='for a prebuilt library')
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    result = collect(args.manifest, args.output, options=['--offline'] if args.offline else [],
                     component=args.component, own=args.own_source,
                     standard_notices=not args.without_standard_library)
    print(f"Rust notices: {len(result['linked'])} linked packages, {len(result['build_only'])} build-only packages")
