# SPDX-License-Identifier: GPL-3.0-only
"""Build-only checks for the explicitly provisioned Xiaomi account beta host."""
from contextlib import ExitStack
import ctypes as ct
from datetime import datetime, timezone
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile

from cryptography import x509

BUNDLE = 'com.takeruf.anDrop.beta'
APP_ID = 'com.apple.application-identifier'
TEAM = 'com.apple.developer.team-identifier'
EMBEDDED = 'Contents/embedded.provisionprofile'
DEVELOPER_ID = x509.ObjectIdentifier('1.2.840.113635.100.6.1.13')


def require(ok, reason):
    if not ok:
        raise SystemExit('Xiaomi account beta: ' + reason)


def tool(*args, data=b''):
    try:
        result = subprocess.run(args, input=data, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit('Xiaomi account beta: signing or verification failed.') from None
    if args[:2] == ('/usr/bin/codesign', '--verify'):
        require(not result.stdout and not result.stderr, 'unexpected codesign verification output.')
    elif args[:2] == ('/usr/bin/codesign', '-d') and result.stderr:
        # Display may identify the executable on stderr even on success.
        require(re.fullmatch(rb'Executable=/[^\r\n]+\n?', result.stderr), 'unexpected codesign diagnostics.')
    return result.stdout


def verify_cms(raw):
    # Decoding a plist alone does not establish that Apple signed a Mac profile.
    # Require Apple's specific provisioning policy. Never fall back to basic X.509.
    security = ct.CDLL('/System/Library/Frameworks/Security.framework/Security')
    cf = ct.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    security.SecPolicyCreateOSXProvisioningProfileSigning.restype = ct.c_void_p
    decoder, count, status = ct.c_void_p(), ct.c_size_t(), ct.c_uint32()
    error = 'untrusted macOS provisioning profile.'
    with ExitStack() as resources:
        policy = ct.c_void_p(security.SecPolicyCreateOSXProvisioningProfileSigning())
        require(policy, error)
        resources.callback(cf.CFRelease, policy)
        require(security.CMSDecoderCreate(ct.byref(decoder)) == 0 and decoder, error)
        resources.callback(cf.CFRelease, decoder)
        require(security.CMSDecoderUpdateMessage(decoder, raw, ct.c_size_t(len(raw))) == 0
                and security.CMSDecoderFinalizeMessage(decoder) == 0
                and security.CMSDecoderGetNumSigners(decoder, ct.byref(count)) == 0
                and count.value == 1
                and security.CMSDecoderCopySignerStatus(decoder, ct.c_size_t(0), policy, True,
                                                       ct.byref(status), None, None) == 0
                and status.value == 1, error)  # kCMSSignerValid, including trust evaluation
        # Bind the tool's output to the actual attached content checked above.
        content = ct.c_void_p()
        require(security.CMSDecoderCopyContent(decoder, ct.byref(content)) == 0 and content, error)
        resources.callback(cf.CFRelease, content)
        cf.CFDataGetLength.restype = ct.c_long
        cf.CFDataGetBytePtr.restype = ct.c_void_p
        size = cf.CFDataGetLength(content)
        decoded = tool('/usr/bin/security', 'cms', '-D', data=raw)
        require(0 < size == len(decoded) and ct.string_at(cf.CFDataGetBytePtr(content), size) == decoded, error)
        return plistlib.loads(decoded)


def signer_team(identity):
    match = re.fullmatch(r'Developer ID Application: [^\r\n]+ \(([A-Z0-9]{10})\)', identity)
    require(match, 'specify the full Developer ID Application identity.')
    return match[1]


def validate(profile, identity, now):
    team = signer_team(identity)
    require(profile.get('Platform') in (['OSX'], ['macOS'])
            and profile.get('ProvisionsAllDevices') is True and 'ProvisionedDevices' not in profile,
            'a Developer ID profile for all Macs is required.')
    # plistlib returns naive UTC dates by default.
    start, end = profile.get('CreationDate'), profile.get('ExpirationDate')
    require(isinstance(start, datetime) and isinstance(end, datetime)
            and start <= now.replace(tzinfo=None) < end, 'profile is not currently valid.')
    prefixes = profile.get('ApplicationIdentifierPrefix')
    require(profile.get('TeamIdentifier') == [team] and isinstance(prefixes, list)
            and len(prefixes) == 1 and isinstance(prefixes[0], str)
            and re.fullmatch('[A-Z0-9]{10}', prefixes[0]), 'wrong team or App ID prefix.')
    app_id = prefixes[0] + '.' + BUNDLE
    claims = {APP_ID: app_id, TEAM: team}
    rights = profile.get('Entitlements')
    require(isinstance(rights, dict) and all(rights.get(k) == v for k, v in claims.items())
            and rights.get('application-identifier', app_id) == app_id
            and all(rights.get(k, False) is False for k in ('get-task-allow', 'com.apple.security.get-task-allow')),
            'profile must explicitly authorize the beta App ID and team without debugging.')
    # The host claims only its implicit private group. Never copy the profile's allowlist.
    if 'keychain-access-groups' in rights:
        groups = rights['keychain-access-groups']
        require(isinstance(groups, list) and (app_id in groups or prefixes[0] + '.*' in groups),
                'profile excludes the beta Keychain group.')
    certificates = profile.get('DeveloperCertificates')
    require(isinstance(certificates, list) and certificates, 'missing profile signing certificates.')
    allowed = set()
    for der in certificates:
        cert = x509.load_der_x509_certificate(der)
        if (cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME) ==
                [x509.NameAttribute(x509.NameOID.COMMON_NAME, identity)]
                and cert.subject.get_attributes_for_oid(x509.NameOID.ORGANIZATIONAL_UNIT_NAME) ==
                [x509.NameAttribute(x509.NameOID.ORGANIZATIONAL_UNIT_NAME, team)]
                and cert.not_valid_before_utc <= now < cert.not_valid_after_utc
                and any(ext.oid == DEVELOPER_ID for ext in cert.extensions)):
            allowed.add(der)
    require(allowed, 'profile does not authorize this Developer ID Application certificate.')
    return claims, allowed


class AccountProfile:
    def __init__(self, raw, profile, identity):
        self.raw, self.profile, self.identity = raw, profile, identity
        self.claims, self.allowed = validate(profile, identity, datetime.now(timezone.utc))

    @staticmethod
    def codesign(*args):
        return tool('/usr/bin/codesign', *args)

    def check_host(self, app, expected):
        requirement = (f'=anchor apple generic and identifier "{BUNDLE}" '
                       'and certificate 1[field.1.2.840.113635.100.6.2.6] exists '
                       'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists '
                       f'and certificate leaf[subject.OU] = "{self.claims[TEAM]}"')
        self.codesign('--verify', '--strict', '-R', requirement, app)
        with tempfile.TemporaryDirectory(dir=app.parent) as folder:
            prefix = Path(folder) / 'cert'
            signed = self.codesign('-d', f'--extract-certificates={prefix}', '--xml', '--entitlements', '-', app)
            leaf = (Path(folder) / 'cert0').read_bytes()
            require(leaf in self.allowed, 'signed host certificate differs from profile.')
            try:
                actual = plistlib.loads(signed, fmt=plistlib.FMT_XML)
            except Exception:
                raise SystemExit('Xiaomi account beta: invalid signed host entitlements.') from None
            # Python equality alone treats a plist integer 1 as true.
            require(actual == expected and all(type(actual[k]) is type(v) for k, v in expected.items()),
                    'unexpected signed host entitlements.')
            return leaf

    def embed(self, app, rights):
        self.leaf = self.check_host(app, rights)
        rights.update(self.claims)
        with (app / EMBEDDED).open('xb') as output:
            output.write(self.raw)

    def verify(self, app, rights):
        self.codesign('--verify', '--deep', '--strict', app)
        require((app / EMBEDDED).read_bytes() == self.raw, 'embedded profile changed.')
        claims, allowed = validate(self.profile, self.identity, datetime.now(timezone.utc))
        require(self.leaf in allowed and claims.items() <= rights.items()
                and self.check_host(app, rights) == self.leaf, 'host signature or profile changed.')


def prepare(bundle, identity, path):
    require(bundle == BUNDLE, 'unexpected host bundle ID.')
    require(identity != '-', 'ad-hoc QA cannot use an account profile.')
    signer_team(identity)
    require(path and Path(path).is_absolute(), 'set ANDROP_XIAOMI_ACCOUNT_PROFILE to an absolute profile path.')
    try:
        source = Path(path)
        require(source.is_file() and not source.is_symlink(), 'expected a regular profile file.')
        raw = source.read_bytes()
        return AccountProfile(raw, verify_cms(raw), identity)
    except Exception:
        raise SystemExit('Xiaomi account beta: cannot verify the specified macOS profile.') from None
