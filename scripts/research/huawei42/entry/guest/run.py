# SPDX-License-Identifier: GPL-3.0-only
"""HBN 4.2 entry tests. Only an explicit --guest may start the disposable lab."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = Path(__file__).resolve().parent
ENTRY = HERE.parent
ROOT = ENTRY.parents[3]
SCRATCH = ROOT / 'build/overnight-1219/job61'
SAMPLES = Path('build/rom-huawei-42/verified')
OUTPUT = Path('build/overnight-1219/job44')  # SelectEntry's relative path under a private cwd
SDK = Path.home() / 'Library/Android/sdk'
TOOLS = SDK / 'build-tools/36.0.0'
PLATFORM = SDK / 'platforms/android-36/android.jar'
DEXLIB = SDK / 'cmdline-tools/latest/lib/apkanalyzer-classpath.jar'
PACKAGE = 'local.androp.hbnentry'
PASS = 'PASS PublishListenerTransport / Parcel / DTCP 901 preview'
PINS = {
    'HwNearby.vdex': '2531b2315d58f6874e0c8c8c38ca1a8bf6da6e7d326a40f42c3c9a363708e185',
    'HuaweiShare.vdex': '4eb0022e4185fd1e1c124bb549da1ad89eded239928bf3f71d35bb63a517d163',
    'nearbysdk.vdex': '216b61a1d9d7c4d530ed7349b8e7cb695c5495e56397c9362bdfd155833e0ae2',
    'Hicom.apk': '3af9d6b36544c730191764741fc3aa8098461fa37f21c4321f09146fde7e62e8',
}
FIXTURE = 'df8cffabc549b722683e241209a1916cd6a431dd646840bd77b6ba456d5340e3'
OEM = 'd09c0322664faf4b06e383718fac7a5d80d59f0031042b5daf6fa36945fb9d64'


def require(ok):
    if not ok:
        raise ValueError()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pinned(path, expected):
    require(path.is_file() and not path.is_symlink())
    data = path.read_bytes()
    require(digest(data) == expected)
    return data


def environment(work):
    # No inherited Java options, SDK/ADB redirects, profiles, or existing user homes.
    javac = shutil.which('javac')
    require(javac and Path(javac).is_absolute())
    jdk = Path(javac).resolve().parent.parent
    for directory in ('home', 'tmp', 'user', 'runtime'):
        (work / directory).mkdir(mode=0o700)
    return dict(PATH=f'{jdk}/bin:/usr/bin:/bin:/usr/sbin:/sbin', JAVA_HOME=str(jdk),
                LANG='en_US.UTF-8', HOME=str(work / 'home'), TMPDIR=str(work / 'tmp'),
                WORK=str(work), ANDROID_HOME=str(SDK), ANDROID_SDK_ROOT=str(SDK),
                ANDROID_USER_HOME=str(work / 'user'), ANDROID_EMULATOR_HOME=str(work / 'user'),
                ANDROID_AVD_HOME=str(work / 'avd'), XDG_RUNTIME_DIR=str(work / 'runtime'))


def fixtures(work):
    # Import the sibling as a module to redirect only its fixture output. Never
    # run checks.py --fixtures against the real job44 or import build.py.
    sys.path.insert(0, str(ENTRY))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        import checks
        require(Path(checks.__file__).resolve() == ENTRY / 'checks.py')
        checks.OUT = work / OUTPUT
        tests = unittest.defaultTestLoader.loadTestsFromModule(checks)
        result = tests.run(unittest.TestResult())
        require(result.testsRun >= 14 and result.wasSuccessful() and not result.skipped)
        checks.fixtures()
    pinned(work / OUTPUT / 'EntryData.java', FIXTURE)
    return result.testsRun


def check_package(apk, test_dex, permissions):
    require(permissions.splitlines() == [b'package: ' + PACKAGE.encode()])
    with zipfile.ZipFile(apk) as z:
        names = z.namelist()
        require(len(names) == len(set(names)))
        require(sorted(name for name in names if name.endswith('.dex')) == ['classes.dex', 'classes2.dex'])
        require({name for name in names if not name.startswith('META-INF/')} - {'resources.arsc'}
                == {'AndroidManifest.xml', 'classes.dex', 'classes2.dex'})
        require(z.read('classes.dex') == test_dex and digest(z.read('classes2.dex')) == OEM)


def build(work, env):
    def command(*args, secret=None):
        child = env if secret is None else dict(env, LAB_PASS=secret)
        return subprocess.run(args, env=child, cwd=work, check=True, timeout=90,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL).stdout

    def jdk(tool, *args, secret=None):
        prefix = '' if tool == 'java' else '-J'
        options = ['-XX:-UsePerfData', '-Duser.home=' + env['HOME'], '-Djava.io.tmpdir=' + env['TMPDIR']]
        return command(Path(env['JAVA_HOME']) / 'bin' / tool, *(prefix + opt for opt in options),
                       *args, secret=secret)

    (work / SAMPLES).mkdir(parents=True)
    for name, expected in PINS.items():
        data = pinned(ROOT / SAMPLES / name, expected)
        if name.endswith('.vdex'):
            (work / SAMPLES / name).write_bytes(data)
    count = fixtures(work)
    print(f'checks {count}', flush=True)
    jdk('javac', '-proc:none', '-cp', DEXLIB, '-d', 'host', ENTRY / 'SelectEntry.java')
    jdk('java', '-cp', f'host:{DEXLIB}', 'SelectEntry')
    oem = pinned(work / OUTPUT / 'oem.dex', OEM)
    print('selected 37', flush=True)
    jdk('javac', '-proc:none', '-encoding', 'UTF-8', '--release', '11', '-cp', PLATFORM,
        '-d', 'classes', ENTRY / 'EntryProbe.java', OUTPUT / 'EntryData.java', HERE / 'Probe.java')
    (work / 'test').mkdir()
    jdk('java', '-cp', TOOLS / 'lib/d8.jar', 'com.android.tools.r8.D8',
        '--lib', PLATFORM, '--min-api', '33', '--output', 'test',
        *sorted((work / 'classes').rglob('*.class')))
    test_dex = (work / 'test/classes.dex').read_bytes()
    apk = work / 'test.apk'
    command(TOOLS / 'aapt2', 'link', '-I', PLATFORM, '--manifest', HERE / 'AndroidManifest.xml',
            '-o', apk)
    with zipfile.ZipFile(apk, 'a', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('classes.dex', test_dex)
        z.writestr('classes2.dex', oem)  # Never pass OEM definitions through D8.
    # Ephemeral test-only signing. No debug.keystore, personal keys or persistent APK.
    password = secrets.token_hex(24)
    jdk('keytool', '-genkeypair', '-alias', 'entry', '-keyalg', 'RSA', '-keystore', 'test.p12',
        '-storepass:env', 'LAB_PASS', '-validity', '1', '-dname', 'CN=Disposable', secret=password)
    signer = ('-jar', TOOLS / 'lib/apksigner.jar')
    jdk('java', *signer, 'sign', '--ks', 'test.p12', '--ks-pass', 'env:LAB_PASS', apk, secret=password)
    jdk('java', *signer, 'verify', apk)
    check_package(apk, test_dex, command(TOOLS / 'aapt2', 'dump', 'permissions', apk))
    print('built test-only', flush=True)
    return digest(apk.read_bytes())


def main(args):
    require(args in (['--build-only'], ['--guest'], ['--guest', '36'], ['--guest', '37']))
    guest = args[0] == '--guest'
    os.umask(0o077)
    if guest:
        require(not any(k == 'ANDROID_SERIAL' or k.startswith(('ADB_', 'ANDROID_ADB_'))
                        for k in os.environ))
        base = Path('/private/tmp')  # Multi-GB AVD only for the parent, as in honor-framework.
    else:
        base = SCRATCH
        require(base.resolve() == base)
        base.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base, prefix='androp-entry.') as directory:
        work = Path(directory)
        require(work.resolve() == work and work.parent == base)
        env = environment(work)
        package_hash = build(work, env)
        if guest:
            sys.path.insert(0, str(HERE))
            from isolated import trial
            trial(work, env, args[1] if len(args) == 2 else '36', package_hash)
    if guest:
        print(PASS)


def interrupted(*_):
    raise KeyboardInterrupt()


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        main(sys.argv[1:])
    except (Exception, KeyboardInterrupt):
        sys.exit('entry stopped')
