# SPDX-License-Identifier: GPL-3.0-only
"""Exercise build.py with in-memory paths, synthetic inputs and no external tools."""
import ast
import json
from pathlib import Path, PurePosixPath
import plistlib
import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


BUILD = Path(__file__).resolve().parents[1] / 'build.py'
ACCOUNT = ('--xiaomi-beta', '--xiaomi-account-beta')
MODULES = {'lyra_account_auth', 'lyra_account_channel', 'lyra_account_binding'}
RESEARCH = PurePosixPath('/repo/scripts/research')
LICENSE = RESEARCH / 'lyra-lab/LICENSE.hyperclix.txt'
INPUTS = {RESEARCH / 'xiaomi-beta' / f'{name}.py' for name in MODULES | {'xiaomi_link'}}
INPUTS.update({RESEARCH / 'lyra-lab/identity.py', LICENSE})


def simulate(*options, inputs=INPUTS, engine_version=None, **env):
    # Supply every import locally. Never run build tools or read the caller's environment.
    tree = ast.parse(BUILD.read_text())
    tree.body = [node for node in tree.body if not isinstance(node, (ast.Import, ast.ImportFrom))]
    files = {PurePosixPath('/repo/release.json'): json.dumps(dict(
        version='1.0.0', build=100, bundle_identifier='com.takeruf.anDrop',
        minimum_macos='14.0', feed_url='synthetic')),
        PurePosixPath('/repo/Resources/UpdatePublicKey.txt'): 'synthetic'}
    if engine_version:
        env['ANDROP_ENGINE_APP'] = '/engine.app'
        files[PurePosixPath('/engine.app/Contents/Info.plist')] = plistlib.dumps(
            {'anDropDisplayVersion': engine_version})

    class MemoryPath(PurePosixPath):
        def resolve(self):
            return self

        def is_file(self):
            return self in inputs or self in files

        exists = is_file

        def read_text(self):
            return files[self]

        read_bytes = read_text

        def write_text(self, content):
            files[self] = content

        write_bytes = write_text

        def mkdir(self, **kwargs):
            pass

        def rglob(self, pattern):
            return ()

    tools, copies, prepare = Mock(), Mock(), Mock()
    tools.run.return_value = SimpleNamespace(returncode=0, stdout=b'Live Photo helper packaging check passed\n')
    staging = SimpleNamespace(name='/stage', cleanup=Mock())
    state = dict(__file__='/repo/build.py', Path=MemoryPath, json=json, plistlib=plistlib, re=re,
                 __builtins__=dict(str=str, len=len, sorted=sorted, SystemExit=SystemExit, print=Mock()),
                 sys=SimpleNamespace(argv=['build.py', *options], executable='python'),
                 os=SimpleNamespace(environ=env), platform=SimpleNamespace(machine=lambda: 'arm64'),
                 tempfile=SimpleNamespace(TemporaryDirectory=Mock(return_value=staging)),
                 subprocess=tools, shutil=copies, runpy=SimpleNamespace(run_path=lambda _: {
                     'fetch_sparkle': lambda: MemoryPath('/sparkle'), 'prepare': prepare}))
    exec(compile(tree, 'build.py', 'exec'), state)
    commands = [call.args[0] for call in tools.run.call_args_list]
    installer, = [cmd for cmd in commands if 'PyInstaller' in cmd]
    app = state['APP']
    return SimpleNamespace(info=plistlib.loads(files[app / 'Contents/Info.plist']),
                           share_info=plistlib.loads(files[state['ext'] / 'Contents/Info.plist']),
                           final=state['FINAL'], app=app, prepare=prepare, copies=copies,
                           flags=lambda flag: [b for a, b in zip(installer, installer[1:]) if a == flag])


class XiaomiAccountBuildTests(unittest.TestCase):
    def test_account_version_matches_swift(self):
        info = simulate(*ACCOUNT).info
        version, build = info['anDropDisplayVersion'], info['CFBundleVersion']
        for path, check in [
                ('Sources/XiaomiLinkKeychain.swift', f'version == "{version}" && build == "{build}"'),
                ('Sources/main.swift', f'#if XIAOMI_ACCOUNT_BETA precondition(applicationVersion == "{version}") '
                 f'precondition(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String == "{build}")'),
                ('tests/swift/XiaomiLinkKeychainTests.swift', f'let version = "{version}", build = "{build}"')]:
            with self.subTest(path=path):
                source = (BUILD.parent / path).read_text()
                self.assertTrue(check in ' '.join(source.split()), f'{path} must match {version} ({build})')

    def test_account_bundle(self):
        signer = 'Developer ID Application: Synthetic (TEAM000001)'
        result = simulate(*ACCOUNT, ANDROP_SIGN_IDENTITY=signer, ANDROP_XIAOMI_ACCOUNT_PROFILE='/fake',
                          ANDROP_OUTPUT='/repo/build/xiaomi-account-beta/anDrop Beta.app')
        self.assertEqual(result.info['CFBundleIdentifier'], 'com.takeruf.anDrop.beta')
        self.assertEqual(result.info['anDropDisplayVersion'], '1.4.0-xiaomi-account-beta.4')
        for info in (result.info, result.share_info):
            self.assertEqual(info['CFBundleShortVersionString'], '1.4.0')
            self.assertEqual(info['CFBundleVersion'], '14035')
        self.assertEqual(str(result.final), '/repo/build/xiaomi-account-beta-4/anDrop Beta.app')
        result.prepare.assert_called_once_with('com.takeruf.anDrop.beta', signer, '/fake')
        result.prepare.return_value.embed.assert_called_once()
        result.prepare.return_value.verify.assert_called_once()
        for module in MODULES | {'xiaomi_link', 'identity'}:
            self.assertIn(module, result.flags('--hidden-import'))
            self.assertNotIn(module, result.flags('--exclude-module'))
        for folder in ('xiaomi-beta', 'lyra-lab'):
            self.assertIn(str(RESEARCH / folder), result.flags('--paths'))
        self.assertEqual(result.flags('--runtime-hook'), [
            '/stage/xiaomi_account_beta.py', str(RESEARCH / 'xiaomi-beta/worker.py')])
        result.copies.copyfile.assert_any_call(LICENSE, result.app / 'Contents/Resources' / LICENSE.name)

    def test_other_editions_need_no_account_inputs(self):
        for args, build, directory in [
                ((), '100', 'anDrop.app'), (('--app-store',), '100', 'anDrop.app'),
                (('--app-store', '--radio-lab'), '100', 'anDrop.app'),
                (('--vendor-beta',), '14038', 'vendor-beta/anDrop Beta.app'),
                (('--xiaomi-beta',), '14031', 'xiaomi-beta/anDrop Beta.app')]:
            with self.subTest(args=args):
                env = {'ANDROP_BUNDLE_ID': 'example.lab'} if '--radio-lab' in args else {}
                result = simulate(*args, inputs=set(), ANDROP_XIAOMI_ACCOUNT_PROFILE='/fake', **env)
                self.assertEqual(str(result.final), '/repo/build/' + directory)
                self.assertEqual(result.info['CFBundleVersion'], build)
                result.prepare.assert_not_called()
                self.assertTrue(MODULES.issubset(result.flags('--exclude-module')))
                self.assertTrue(MODULES.isdisjoint(result.flags('--hidden-import')))
                for folder in ('xiaomi-beta', 'lyra-lab'):
                    self.assertNotIn(str(RESEARCH / folder), result.flags('--paths'))
                if '--xiaomi-beta' in args:
                    self.assertEqual(result.info['anDropDisplayVersion'], '1.4.0-xiaomi-beta.2')
                    self.assertTrue({'xiaomi_link', 'identity'}.issubset(result.flags('--exclude-module')))
                self.assertNotIn('/stage/xiaomi_account_beta.py', result.flags('--runtime-hook'))
                self.assertFalse(any(LICENSE in call.args for call in result.copies.copyfile.call_args_list))

    def test_missing_account_input_stops_packaging(self):
        for source in INPUTS:
            with self.subTest(source=source), self.assertRaisesRegex(SystemExit, re.escape(source.name)):
                simulate(*ACCOUNT, inputs=INPUTS - {source})

    def test_account_engine_cannot_be_reused(self):
        for suffix in ('.1', '.2', '.3', '.4'):
            with self.subTest(suffix=suffix), self.assertRaisesRegex(SystemExit, 'Cannot reuse'):
                simulate('--ui-only', engine_version='1.4.0-xiaomi-account-beta' + suffix)
        for args in [ACCOUNT[1:], (*ACCOUNT, '--ui-only'), (*ACCOUNT, '--vendor-beta')]:
            with self.subTest(args=args), self.assertRaisesRegex(SystemExit, 'only with --xiaomi-beta'):
                simulate(*args)


if __name__ == '__main__':
    unittest.main()
