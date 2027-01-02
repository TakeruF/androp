# SPDX-License-Identifier: GPL-3.0-only
"""Source packaging and license checks with synthetic files only."""
from pathlib import Path
import hashlib
import json
import plistlib
import runpy
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import source_manifest as manifest  # noqa: E402
CHECK = runpy.run_path(str(ROOT/'scripts/check-license-compliance.py'))
RUST = runpy.run_path(str(ROOT/'scripts/collect-rust-licenses.py'))
PACKAGE = runpy.run_path(str(ROOT/'scripts/package-corresponding-source.py'))
ENGINE = runpy.run_path(str(ROOT/'scripts/check-engine.py'))
ARM = b'\xcf\xfa\xed\xfe\x0c\x00\x00\x01'


def git(folder, *args):
    return subprocess.check_output(['git', '-C', str(folder), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                                    '-c', 'commit.gpgsign=false', *args], text=True).strip()


class ManifestTests(unittest.TestCase):
    def test_only_listed_files_are_allowed(self):
        for name in ('build.py', 'Sources/main.swift', 'NativeMi/Cargo.lock', 'ThirdPartyNotices/mtapy-LICENSE'):
            self.assertTrue(manifest.allowed(name), name)
        for name in ('build/local/main.swift', 'tests/test_files.py', 'Sources/debug.log', 'Resources/signing.p12',
                     'Sources/private/note.py', 'captures/a.pcap', '.env', 'Resources/notes.key', 'dist/state.json'):
            self.assertFalse(manifest.allowed(name), name)

    def test_private_data_is_found(self):
        samples = {
            'private key': b'-----BEGIN PRIVATE KEY-----\n' + b'A' * 64,
            'access token': b'ghp_' + b'a' * 36,
            'signing identity': b'Developer ID Application: ' + b'Example Person (ABCDE12345)',
            'hardware address': b'addr = a4:5e' + b':60:11:22:33',
            'home directory': b'/Users/' + b'example/project',
        }
        for label, data in samples.items():
            self.assertEqual(manifest.secrets('x', data), [f'x: {label}'])
        self.assertEqual(manifest.secrets('x', b'02:00:00:00:00:00 /Users/runner/work BEGIN PRIVATE KEY'), [])

    def test_repository_inputs_contain_no_private_data(self):
        found = [item for name, data in manifest.from_tree(ROOT).items() for item in manifest.secrets(name, data)]
        self.assertEqual(found, [])

    def test_commit_and_tree_agree_and_changes_block_release_builds(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root/'Sources').mkdir()
            (root/'Sources/main.swift').write_text('let a = 1\n')
            (root/'release.json').write_text(json.dumps({
                'repository': 'example/app', 'source': {'page': 'https://example.invalid/{version}-{build}'}}))
            (root/'notes.txt').write_text('ignored\n')
            git(root, 'init', '-q')
            git(root, 'add', '.')
            git(root, 'commit', '-qm', 'x')
            commit = git(root, 'rev-parse', 'HEAD')
            self.assertEqual(manifest.from_commit(root, commit), manifest.from_tree(root))
            self.assertNotIn('notes.txt', manifest.from_commit(root, commit))
            source = manifest.record(root, '1.0.0', '7', official=True)
            self.assertEqual((source['commit'], source['modified'], source['page']),
                             (commit, [], 'https://example.invalid/1.0.0-7'))
            (root/'Sources/main.swift').write_text('let a = 2\n')
            (root/'Sources/new.swift').write_text('\n')
            local = manifest.record(root, '1.0.0', '7')
            self.assertEqual(local['modified'], ['Sources/main.swift', 'Sources/new.swift'])
            # A local build must not point to somebody else's release page.
            self.assertEqual(local['page'], 'https://github.com/example/app')
            with self.assertRaises(SystemExit):
                manifest.record(root, '1.0.0', '7', official=True)

    def test_archive_keeps_its_commit_only_while_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'release.json').write_text(json.dumps({'repository': 'example/app', 'source': {'page': 'https://e.invalid'}}))
            info = {'commit': 'a' * 40, 'source_digest': manifest.digest(manifest.from_tree(root))}
            (root/'SOURCE-INFO.json').write_text(json.dumps(info))
            self.assertEqual(manifest.record(root, '1.0.0', '7')['modified'], [])
            (root/'LICENSE').write_text('edited')
            self.assertEqual(manifest.record(root, '1.0.0', '7')['modified'], ['edited source archive'])


class EngineTests(unittest.TestCase):
    def test_only_the_code_is_compared(self):
        def compiled(text, name):
            return ENGINE['normal'](compile(text, name, 'exec'))
        first = compiled('def a():\n    return {1, 2} if b else 3\n', '/build/one.py')
        self.assertEqual(first, compiled('def a():\n    return {1, 2} if b else 3\n', 'two.py'))
        self.assertNotEqual(first, compiled('def a():\n    return {1, 2} if b else 4\n', 'two.py'))


class RustLicenseTests(unittest.TestCase):
    def test_license_expressions(self):
        for value in ('MIT', 'MIT/Apache-2.0', 'GPL-2.0-only OR MIT', '(MIT OR X) AND Unicode-3.0',
                      'Apache-2.0 WITH LLVM-exception'):
            self.assertTrue(RUST['acceptable'](value), value)
        for value in ('GPL-2.0-only', 'MIT AND Proprietary', 'Apache-2.0 WITH Other'):
            self.assertFalse(RUST['acceptable'](value), value)
        with self.assertRaises(ValueError):
            RUST['acceptable']('(MIT')

    def test_build_tools_are_not_reported_as_linked(self):
        def package(name, kind='lib'):
            return {'id': name, 'targets': [{'kind': [kind]}]}

        def dep(name, kind=None):
            return {'pkg': name, 'dep_kinds': [{'kind': kind}]}
        metadata = {'packages': [package('app', 'bin'), package('lib'), package('macro', 'proc-macro'), package('syn'),
                                 package('cc'), package('test')],
                    'resolve': {'root': 'app', 'nodes': [
                        {'id': 'app', 'deps': [dep('lib'), dep('macro'), dep('cc', 'build'), dep('test', 'dev')]},
                        {'id': 'lib', 'deps': []}, {'id': 'macro', 'deps': [dep('syn')]}, {'id': 'syn', 'deps': []},
                        {'id': 'cc', 'deps': []}, {'id': 'test', 'deps': []}]}}
        self.assertEqual(RUST['graph'](metadata), ({'app', 'lib'}, {'macro', 'syn', 'cc'}))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.inputs = {name: b'x\n' for name in CHECK['SOURCE_FILES'] if not name.startswith('SOURCE-')}
        self.inputs['LICENSE'] = (ROOT/'LICENSE').read_bytes()
        self.digest = manifest.digest(self.inputs)

    def archive(self, **changes):
        files = dict(self.inputs, **{'SOURCE-README.txt': b'x', 'SOURCE-INFO.json': json.dumps(
            {'version': '1.0.0', 'build': '7', 'commit': 'c', 'source_digest': self.digest}).encode()})
        files.update({name.replace('__', '/'): data for name, data in changes.items()})
        path = self.folder/'anDrop-1.0.0-7-source.zip'
        PACKAGE['write_zip'](path, files)
        return path

    def problems(self, path, app=None):
        report = CHECK['Report']()
        apps = [dict({'arch': 'arm64', 'digest': self.digest, 'commit': 'c', 'mi': None}, **(app or {}))]
        CHECK['check_source'](path, '1.0.0', '7', apps, report)
        return report.problems

    def test_matching_archive_passes_and_is_reproducible(self):
        first = self.archive().read_bytes()
        self.assertEqual(self.problems(self.archive()), [])
        self.assertEqual(self.archive().read_bytes(), first)

    def test_wrong_source_private_data_and_other_files_are_reported(self):
        self.assertTrue(any('same source' in p for p in self.problems(self.archive(), {'digest': 'other'})))
        self.assertTrue(any('digest in' in p for p in self.problems(self.archive(**{'build.py': b'changed'}))))
        self.assertTrue(any('only allowed' in p for p in self.problems(self.archive(**{'dist__private__state.json': b'{}'}))))
        leaked = self.archive(**{'Sources__main.swift': b'/Users/' + b'example/x'})
        self.assertTrue(any('private data' in p for p in self.problems(leaked)))

    def test_unsafe_names_are_reported(self):
        path = self.folder/'bad.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('../outside', b'x')
        report = CHECK['Report']()
        CHECK['read_zip'](path, report)
        self.assertEqual(report.problems, ['bad.zip: file names are safe'])

    def test_vendored_crates_must_match_cargo_lock(self):
        crate = self.folder/'vendor/demo-1.0.0'
        crate.mkdir(parents=True)
        (crate/'lib.rs').write_text('pub fn a() {}\n')
        package = 'a' * 64
        (crate/'.cargo-checksum.json').write_text(json.dumps(
            {'package': package, 'files': {'lib.rs': hashlib.sha256((crate/'lib.rs').read_bytes()).hexdigest()}}))
        lock = f'checksum = "{package}"\n'
        self.assertEqual(len(PACKAGE['vendored'](self.folder/'vendor', lock)), 2)
        with self.assertRaises(SystemExit):
            PACKAGE['vendored'](self.folder/'vendor', lock + f'checksum = "{"b" * 64}"\n')
        (crate/'lib.rs').write_text('changed')
        with self.assertRaises(SystemExit):
            PACKAGE['vendored'](self.folder/'vendor', lock)

    def test_release_and_site_metadata(self):
        path = self.archive()
        item = {'file': path.name, 'license': 'GPL-3.0-only', 'bytes': path.stat().st_size,
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        release = {'version': '1.0.0', 'build': 7, 'sources': [item]}
        metadata, site = self.folder/'source-7.json', self.folder/'site.json'
        metadata.write_text(json.dumps(release))
        for changes, expected in (({}, 0), ({'build': 8}, 1), ({'sources': []}, 1),
                                  ({'sources': [dict(item, sha256='0' * 64)]}, 1)):
            site.write_text(json.dumps(dict(release, **changes)))
            report = CHECK['Report']()
            CHECK['check_release'](metadata, self.folder, '1.0.0', '7', report)
            CHECK['check_site'](site, release, report)
            self.assertEqual(len(report.problems), expected, changes)


class AppTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = Path(temporary.name)/'Demo.app'
        self.resources = self.app/'Contents/Resources'
        (self.app/'Contents/MacOS').mkdir(parents=True)
        (self.app/'Contents/MacOS/anDrop').write_bytes(ARM)
        (self.app/'Contents/Info.plist').write_bytes(plistlib.dumps(
            {'CFBundleShortVersionString': '1.0.0', 'CFBundleVersion': '7'}))
        for name in CHECK['APP_FILES']:
            (self.resources/name).parent.mkdir(parents=True, exist_ok=True)
            (self.resources/name).write_text('x')
        (self.resources/'LICENSE').write_bytes((ROOT/'LICENSE').read_bytes())
        self.source = {'version': '1.0.0', 'build': '7', 'commit': 'c', 'source_digest': 'd', 'official': True, 'modified': []}

    def problems(self, **source):
        (self.resources/'Source.json').write_text(json.dumps(dict(self.source, **source)))
        report = CHECK['Report']()
        with patch.dict(CHECK['check_app'].__globals__, {'sys': type('S', (), {'platform': 'test'})}):
            CHECK['check_app'](self.app, '1.0.0', '7', report)
        return report.problems

    def test_app_without_helper(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.problems(modified=['build.py']), ['app arm64: built from committed files: build.py'])
        (self.resources/'Mi-AGPL.txt').write_text('x')
        self.assertEqual(self.problems(), ['app arm64: no anDropMi files without anDropMi: Mi-AGPL.txt'])

    def test_helper_needs_its_license_files(self):
        (self.app/'Contents/MacOS/anDropMi').write_bytes(ARM)
        self.assertTrue(any('license files: Mi-AGPL.txt' in p for p in self.problems()))

    def test_missing_notice_is_reported(self):
        (self.resources/'NOTICE.md').unlink()
        self.assertEqual(self.problems(), ['app arm64: license files: NOTICE.md'])


if __name__ == '__main__':
    unittest.main()
