# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic profile policy and staged host checks. No signing tools or stores."""
import ast
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import plistlib
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research/xiaomi-beta'))
import account_profile as ap
sys.path.pop(0)

TEAM, PREFIX = 'TEAM000001', 'PREFIX0001'
IDENTITY = f'Developer ID Application: Synthetic ({TEAM})'
APP_ID = PREFIX + '.' + ap.BUNDLE
CLAIMS = {ap.APP_ID: APP_ID, ap.TEAM: TEAM}


class AccountProfileTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ap.subprocess, 'run', side_effect=AssertionError))
        self.enterContext(patch.object(ap.ct, 'CDLL', side_effect=AssertionError))
        self.now = datetime.now(timezone.utc)
        start, end = self.now - timedelta(days=1), self.now + timedelta(days=1)
        self.profile = dict(Platform=['OSX'], ProvisionsAllDevices=True,
                            CreationDate=start.replace(tzinfo=None), ExpirationDate=end.replace(tzinfo=None),
                            ApplicationIdentifierPrefix=[PREFIX], TeamIdentifier=[TEAM],
                            Entitlements={**CLAIMS, 'keychain-access-groups': [PREFIX + '.*']},
                            DeveloperCertificates=[b'fake-leaf'])
        self.cert = SimpleNamespace(
            subject=ap.x509.Name([ap.x509.NameAttribute(ap.x509.NameOID.COMMON_NAME, IDENTITY),
                                  ap.x509.NameAttribute(ap.x509.NameOID.ORGANIZATIONAL_UNIT_NAME, TEAM)]),
            extensions=[SimpleNamespace(oid=ap.DEVELOPER_ID)],
            not_valid_before_utc=start, not_valid_after_utc=end)
        self.enterContext(patch.object(ap.x509, 'load_der_x509_certificate', return_value=self.cert))

    def test_opt_in_only(self):
        source = (ROOT / 'build.py').read_text()
        branch = next(n for n in ast.parse(source).body if isinstance(n, ast.If)
                      and 'ANDROP_XIAOMI_ACCOUNT_PROFILE' in ast.unparse(n.test))
        gate = compile(ast.Expression(branch.test), 'profile-gate', 'eval')
        for beta in (False, True):
            for named in (False, True):
                for supplied in (False, True):
                    env = {'ANDROP_XIAOMI_ACCOUNT_PROFILE': '/synthetic'} if supplied else {}
                    active = eval(gate, dict(os=SimpleNamespace(environ=env), XIAOMI_ACCOUNT_BETA=beta,
                                             IDENTITY=IDENTITY if named else '-'))
                    self.assertEqual(active, beta and (named or supplied))
        for bundle, name, path in [(ap.BUNDLE, '-', '/synthetic'), (ap.BUNDLE, IDENTITY, None),
                                   (ap.BUNDLE, IDENTITY, 'relative'), ('other', IDENTITY, '/synthetic'),
                                   (ap.BUNDLE, 'Apple Development: Synthetic', '/synthetic')]:
            with self.assertRaises(SystemExit):
                ap.prepare(bundle, name, path)

    def test_cms_requires_one_trusted_signer_before_decoding(self):
        security = Mock()
        security.SecPolicyCreateOSXProvisioningProfileSigning.return_value = 1

        def output(pointer, value):
            pointer._obj.value = value
            return 0

        security.CMSDecoderCreate.side_effect = lambda p: output(p, 2)
        security.CMSDecoderCopyContent.side_effect = lambda _, p: output(p, 3)
        security.CMSDecoderUpdateMessage.return_value = security.CMSDecoderFinalizeMessage.return_value = 0
        with patch.object(ap.ct, 'CDLL', return_value=security), patch.object(ap, 'tool') as decode:
            decode.return_value = plistlib.dumps({'synthetic': True})
            security.CFDataGetLength.return_value = len(decode.return_value)
            security.CFDataGetBytePtr.return_value = decode.return_value
            for n, status in ((0, 1), (2, 1), (1, 0), (1, 3), (1, 4), (1, 1)):
                security.CMSDecoderGetNumSigners.side_effect = lambda _, p: output(p, n)
                security.CMSDecoderCopySignerStatus.side_effect = lambda *args: output(args[4], status)
                if (n, status) == (1, 1):
                    self.assertEqual(ap.verify_cms(b'cms'), {'synthetic': True})
                    self.assertIs(security.CMSDecoderCopySignerStatus.call_args.args[3], True)
                else:
                    with self.assertRaises(SystemExit):
                        ap.verify_cms(b'cms')
                    decode.assert_not_called()
            decode.assert_called_once_with('/usr/bin/security', 'cms', '-D', data=b'cms')
            decode.return_value = plistlib.dumps({'synthetic': False})
            with self.assertRaises(SystemExit):
                ap.verify_cms(b'cms')

    def test_explicit_app_id_with_independent_prefix(self):
        for groups in (None, [APP_ID], [PREFIX + '.*']):
            rights = dict(CLAIMS)
            if groups:
                rights['keychain-access-groups'] = groups
            self.assertEqual(ap.validate(dict(self.profile, Entitlements=rights), IDENTITY, self.now),
                             (CLAIMS, {b'fake-leaf'}))

    def test_wrong_platform_expiry_team_or_entitlements(self):
        instant = self.now.replace(tzinfo=None)
        for key, value in [('Platform', ['iOS']), ('ProvisionsAllDevices', 1), ('ProvisionedDevices', []),
                           ('ExpirationDate', instant), ('CreationDate', instant + timedelta(seconds=1)),
                           ('TeamIdentifier', [PREFIX]), ('ApplicationIdentifierPrefix', [TEAM]),
                           ('DeveloperCertificates', []), ('Entitlements', {}),
                           (ap.APP_ID, PREFIX + '.*'), (ap.APP_ID, APP_ID + '.Share'), (ap.TEAM, PREFIX),
                           ('application-identifier', 'other'), ('keychain-access-groups', [TEAM + '.*']),
                           ('get-task-allow', True), ('com.apple.security.get-task-allow', True)]:
            candidate = deepcopy(self.profile)
            (candidate if key in candidate or key == 'ProvisionedDevices' else candidate['Entitlements'])[key] = value
            with self.subTest(key=key), self.assertRaises(SystemExit):
                ap.validate(candidate, IDENTITY, self.now)

    def test_wrong_certificate(self):
        for field, value in [('extensions', []), ('not_valid_after_utc', self.now),
                             ('subject', ap.x509.Name([]))]:
            with patch.object(self.cert, field, value), self.assertRaises(SystemExit):
                ap.validate(self.profile, IDENTITY, self.now)

    def test_host_requires_xml_without_warnings(self):
        profile = ap.AccountProfile(b'original', self.profile, IDENTITY)
        app = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'Example.app'
        rights = {'com.apple.security.app-sandbox': True}
        xml = plistlib.dumps(rights)
        executable = b'Executable=/synthetic/Example.app/Contents/MacOS/Example\n'
        warning = b'warning: invalid blob\n'
        verification = ap.subprocess.CompletedProcess([], 0, b'', b'')

        def run(args, *, input, capture_output, check):
            self.assertTrue(capture_output and check)
            self.assertEqual(args[0], '/usr/bin/codesign')
            if args[1] == '--verify':
                self.assertEqual(args[2:4], ('--strict', '-R'))
                return verification
            self.assertEqual(args[1], '-d')
            self.assertTrue(args[2].startswith('--extract-certificates='))
            self.assertEqual(args[3:], ('--xml', '--entitlements', '-', app))
            Path(args[2].split('=', 1)[1] + '0').write_bytes(b'fake-leaf')
            return ap.subprocess.CompletedProcess(args, 0, stdout, stderr)

        self.enterContext(patch.object(ap.subprocess, 'run', side_effect=run))
        stdout = xml
        for stderr in (b'', executable):
            self.assertEqual(profile.check_host(app, rights), b'fake-leaf')
        for case, stdout, stderr in (
                ('abstract', b'[Dict]\n\t[Key] com.apple.security.app-sandbox\n\t[Bool] true\n', b''),
                ('empty', b'', b''), ('truncated', xml[:-10], b''),
                ('binary', plistlib.dumps(rights, fmt=plistlib.FMT_BINARY), b''),
                ('integer', plistlib.dumps({'com.apple.security.app-sandbox': 1}), b''),
                ('mixed stdout', xml + warning, b''), ('display warning', xml, executable + warning)):
            with self.subTest(case=case), self.assertRaises(SystemExit):
                profile.check_host(app, rights)
        stdout, stderr = xml, b''
        verification.stderr = warning
        with self.assertRaisesRegex(SystemExit, 'verification output'):
            profile.check_host(app, rights)

    def test_only_verified_bytes_and_exact_host_claims(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, app = root / 'synthetic', root / 'Example.app'
            source.write_bytes(b'original')
            (app / 'Contents').mkdir(parents=True)
            with patch.object(ap, 'verify_cms', return_value=self.profile):
                profile = ap.prepare(ap.BUNDLE, IDENTITY, str(source))
            source.write_bytes(b'changed')
            rights = {'com.apple.security.app-sandbox': True}
            leaf, extra = b'fake-leaf', {}

            def fake_codesign(*args):
                self.assertEqual(args[-1], app)
                if args[0] == '-d':
                    Path(args[1].split('=', 1)[1] + '0').write_bytes(leaf)
                    return plistlib.dumps(rights | extra)

            profile.codesign = fake_codesign
            profile.embed(app, rights)
            self.assertEqual(rights, {'com.apple.security.app-sandbox': True, **CLAIMS})
            self.assertEqual((app / ap.EMBEDDED).read_bytes(), b'original')
            profile.verify(app, rights)
            extra = {'keychain-access-groups': ['shared']}
            with self.assertRaises(SystemExit):
                profile.verify(app, rights)
            extra, leaf = {}, b'wrong-leaf'
            with self.assertRaises(SystemExit):
                profile.verify(app, rights)
            leaf = b'fake-leaf'
            (app / ap.EMBEDDED).write_bytes(b'changed')
            with self.assertRaises(SystemExit):
                profile.verify(app, rights)


if __name__ == '__main__':
    unittest.main()
