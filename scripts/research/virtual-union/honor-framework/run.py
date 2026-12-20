# SPDX-License-Identifier: GPL-3.0-only
"""Build a disposable, receiver-only HNBKQ_21894 probe. Guest use is explicit."""
import hashlib
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
P2P = HERE.parents[1] / 'virtual-p2p'
ROM = ROOT / 'build/overnight-1219'
SCRATCH = ROM / 'job39'
SDK = Path(os.environ.get('ANDROID_HOME', Path.home() / 'Library/Android/sdk')).absolute()
TOOLS = SDK / 'build-tools/36.0.0'
NEARBY = 'BKQ-HnNearby.apk'
PACKAGE = 'com.hihonor.nearby'
PROBE = 'local.androp.honorframework'
PAGE_BYTES = {'36': '4096', '37': '16384'}
SIGNER = '483013ce65e1b0e10ad76a2eb80409a2a2b8b35ebe81a33b1f6edd7facbd64dc'
NEARBY_HASH = '64f29f7931395e035193377e4d17a702d12fa6575ddde3a7e73c1f905e70881c'
PICKER_HASH = '37b365695f0b0d6f1bf6f68deefb734a97276cfd5477adebaa4272c72e59ffd6'
# HNBKQ_21894 d0cebd5919fd69df85e2ab8f5edbadc789d43ed4, system/system.
# Order also defines the probe's binary integrity checklist.
FILES = {
    'assets/framework-magic.jar': 'ed4e2388b12d9485cc9b9d1423579412800e010313a6b2b747488d398db84c54',
    'lib/arm64-v8a/libefs_jni.so': '35214c51185aca29eeefafc380e362029f91cfa24035b65a5aa4096dbbcdec9e',
    'lib/arm64-v8a/libc_secshared.so': 'd57a98c99aecc9c20235cd0f92f9cbef0a66361cf2950bea7635dbba707eaf5c',
    'lib/arm64-v8a/libcrypto.so': '4478922a714291e0274a23933f23b98aa650c7817dd94d6e1d35ccd6b4fa8610',
    'lib/arm64-v8a/libc++.so': 'cb118e98c74d3454858921123b9b51ba13df9cad7dfa141dd892c453661a4d78',
}


def require(condition):
    if not condition:
        raise ValueError()


def command(args, *, check=True, timeout=90, stderr=subprocess.DEVNULL):
    return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=stderr, check=check, timeout=timeout)


def verify(path, expected):
    with path.open('rb') as f:
        require(hashlib.file_digest(f, 'sha256').hexdigest() == expected)


def check_signer(report):
    certs = [line for line in report.splitlines()
             if re.match(rb'^Signer #\d+ certificate SHA-256 digest:', line)]
    require(certs == [b'Signer #1 certificate SHA-256 digest: ' + SIGNER.encode()])


def verify_apk(path, expected):
    verify(path, expected)
    check_signer(command([TOOLS / 'apksigner', 'verify', '--print-certs', path]).stdout)


def opening():
    # Same synthetic extended clear greeting as tests/test_honor_contact.py.
    # No scan, peer input, account, or saved opening from another trial.
    if str(ROOT / 'Sources') not in sys.path:
        sys.path.insert(0, str(ROOT / 'Sources'))
    from honor_ble import Frame, encode_field
    fields = ((1, b'\x04'), (3, b'020000000042'), (240, b'opaque240'),
              (243, b'opaque243'), (5, b'\x02'))
    return Frame(0, b''.join(encode_field(*f) for f in fields)).encode()


def stage_rom(work, source):
    for member, digest in FILES.items():
        dest = work / member
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            data = (source / ('rom-' + dest.name)).read_bytes()
            require(hashlib.sha256(data).hexdigest() == digest)
        except (OSError, ValueError):
            # Only the fixed inventory name, never the input path or digest.
            raise ValueError(dest.name) from None
        dest.write_bytes(data)
    # The signed probe rechecks the installed APK, signer, JAR and extracted
    # libraries before creating either class loader.
    checklist = bytes.fromhex(NEARBY_HASH + SIGNER + ''.join(FILES.values()))
    (work / 'assets/digests.bin').write_bytes(checklist)
    (work / 'assets/opening.bin').write_bytes(opening())


def check_build(work):
    apk = work / 'app.apk'
    command([TOOLS / 'apksigner', 'verify', apk])
    with zipfile.ZipFile(apk) as z:
        required = {*FILES, 'assets/digests.bin', 'assets/opening.bin', 'classes.dex'}
        members = [name for name in z.namelist() if name.startswith(('assets/', 'lib/'))
                   or name.endswith('.dex')]
        require(sorted(members) == sorted(required))
        for name, digest in FILES.items():
            require(hashlib.sha256(z.read(name)).hexdigest() == digest)
        for name in ('assets/digests.bin', 'assets/opening.bin'):
            require(z.read(name) == (work / name).read_bytes())
    permissions = command([TOOLS / 'aapt2', 'dump', 'permissions', apk]).stdout
    require(PROBE.encode() in permissions and b'uses-permission' not in permissions)


STAGES = ('integrity', 'framework', 'resolve', 'context', 'device_lookup', 'device_create',
          'device_type', 'transport_lookup', 'transport_proxy', 'channel_lookup', 'channel_create',
          'parse', 'start', 'receive')
STATUS = ('missing_class', 'native', 'resource', 'denied', 'method_lookup', 'no_such_method',
          'initializer', 'initializer_null', 'initializer_state', 'initializer_argument',
          'initializer_denied', 'initializer_resource', 'initializer_missing_class',
          'initializer_native', 'initializer_other',
          'access', 'verify', 'linkage', 'invalid', 'error', 'unsolicited',
          'no_reply', 'written')


def result(output):
    """Never print raw instrumentation output, exceptions, command lines or logs."""
    rows = output.splitlines()
    progress = [s.removeprefix('INSTRUMENTATION_STATUS: stage=') for s in rows
                if s.startswith('INSTRUMENTATION_STATUS: stage=')]
    require(progress and tuple(progress) == STAGES[:len(progress)])
    stage = progress[-1]
    # am instrument -w -r prints each sendStatus(1, bundle) as a pair,
    # then finish(RESULT_OK, bundle) as one final pair. Allow no other rows.
    expected = [row for name in progress for row in
                (f'INSTRUMENTATION_STATUS: stage={name}', 'INSTRUMENTATION_STATUS_CODE: 1')]
    prefix = 'INSTRUMENTATION_RESULT: honor='
    if (rows[:-2] != expected or not rows[-2].startswith(prefix)
            or rows[-1] != 'INSTRUMENTATION_CODE: -1'):
        return f'{stage} interrupted unknown', False
    state, written = rows[-2].removeprefix(prefix).split(' ')
    require(state in STATUS and written in ('0', '1'))
    if state in ('written', 'no_reply'):
        require(stage == 'receive' and (state == 'written') == (written == '1'))
    if state == 'unsolicited':
        require(stage == 'start' and written == '1')
    return f'{stage} {state} {written}', state == 'written'


def unreachable(reply):
    # A lookup must fail for this precise reason. ADB errors and timeouts
    # are not evidence of isolation. ip writes its diagnostics to stderr.
    return (reply.returncode > 0 and re.fullmatch(
        rb'(?:ip: )?(?:RTNETLINK answers: )?Network is unreachable', reply.stdout.strip()) is not None)


def check_listeners(pid):
    # lab.sh execs the emulator. Both loopback listeners must belong to
    # that very process before even asking the console for its AVD name.
    fields = command(['lsof', '-nP', '-iTCP:5628-5629', '-sTCP:LISTEN', '-Fpn'],
                     timeout=5).stdout.splitlines()
    ports = set()
    owned = False
    for field in fields:
        if field.startswith(b'p'):
            if field != f'p{pid}'.encode():
                sys.exit('guest_identity stopped')
            owned = True
        if field.startswith(b'n'):
            match = re.fullmatch(rb'n(?:127\.0\.0\.1|\[::1\]):(5628|5629)', field)
            if not owned or not match:
                sys.exit('guest_identity stopped')
            ports.add(match[1])
    require(ports == {b'5628', b'5629'})


def check_packages(reply):
    # Require a working package manager in this fresh guest, even on exit 0.
    rows = reply.stdout.splitlines()
    require(reply.returncode == 0 and b'package:android' in rows
            and all(re.fullmatch(rb'package:[A-Za-z0-9_.]+', row) for row in rows)
            and all(b'package:' + name.encode() not in rows for name in (PROBE, PACKAGE)))


def trial(api, work, nearby):
    # lab.sh creates the AVD without snapshots, with netsim networking and
    # guest-to-host mDNS disabled. Never reuse a pre-existing AVD home.
    if any(k == 'ANDROID_SERIAL' or k.startswith(('ADB_', 'ANDROID_ADB_')) for k in os.environ):
        sys.exit('adb_environment stopped')
    home = work / 'avd'
    require(api in PAGE_BYTES and work.is_absolute() and not work.is_symlink()
            and os.environ.get('WORK') == str(work) and os.environ.get('ANDROID_AVD_HOME') == str(home))
    busy = command(['lsof', '-nP', '-iTCP:5628-5629', '-iTCP:26543', '-sTCP:LISTEN', '-t'],
                   check=False)
    require(busy.returncode == 1 and not busy.stdout)
    home.mkdir(mode=0o700)
    name = 'AndropHonor' + secrets.token_hex(8)
    avd = home / (name + '.avd')
    launch = 'set -e; source "$1"; launch_lab_avd "$3" 5628 "$2"'
    with subprocess.Popen(['bash', '-c', launch, 'honor-framework', P2P / 'lab.sh', api, name],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as emulator:
        def target():
            require(emulator.poll() is None)
            check_listeners(emulator.pid)
            if home.is_symlink() or avd.is_symlink() or not avd.is_dir():
                sys.exit('guest_identity stopped')
            adb = [SDK / 'platform-tools/adb', '-H', '127.0.0.1', '-P', '5037', '-s', 'emulator-5628']
            seen = command([*adb, 'emu', 'avd', 'name'], timeout=5).stdout.splitlines()
            if seen and seen not in ([name.encode()], [name.encode(), b'OK']):
                sys.exit('guest_identity stopped')
            require(seen and emulator.poll() is None)
            return adb

        def guest(*args):
            reply = command([*target(), *args], timeout=60, stderr=subprocess.STDOUT)
            return reply.stdout.decode('ascii', 'replace').rstrip('\r\n')

        def identity():
            if (guest('shell', 'getprop', 'sys.boot_completed') != '1'
                    or guest('shell', 'getprop', 'ro.hardware') != 'ranchu'
                    or guest('shell', 'getprop', 'ro.build.version.sdk') != api
                    or guest('shell', 'getconf', 'PAGE_SIZE') != PAGE_BYTES[api]):
                sys.exit('guest_identity stopped')

        def empty_packages():
            check_packages(command([*target(), 'shell', 'pm', 'list', 'packages', '-u', '--user', '0'],
                                   check=False, timeout=60, stderr=subprocess.STDOUT))

        def fresh_guest():
            identity()
            empty_packages()

        def initialize_offline():
            fresh_guest()
            print('empty', flush=True)
            guest('shell', 'cmd', 'connectivity', 'airplane-mode', 'enable')
            fresh_guest()
            guest('shell', 'svc', 'wifi', 'disable')
            # As in oem.sh, telephony can start after sys.boot_completed.
            # Only retry the data command, never a failed target check.
            for attempt in range(30):
                fresh_guest()
                data = command([*target(), 'shell', 'svc', 'data', 'disable'],
                               check=False, timeout=10, stderr=subprocess.STDOUT)
                if data.returncode == 0:
                    break
                if data.returncode < 0 or attempt == 29:
                    sys.exit('mobile_data stopped')
                time.sleep(1)
            time.sleep(3)

        def guard(*, settling=False):
            # Only a successful route selection during initial disconnect
            # may settle. Repeat the pair, never combine different rounds.
            attempts = 15 if settling else 1
            for attempt in range(attempts):
                identity()
                if guest('shell', 'cmd', 'connectivity', 'airplane-mode') != 'enabled':
                    sys.exit('airplane_mode stopped')
                for family, address in (('-4', '192.0.2.1'), ('-6', '2001:db8::1')):
                    route = command([*target(), 'shell', 'ip', family, 'route', 'get', address],
                                    check=False, timeout=10, stderr=subprocess.STDOUT)
                    if unreachable(route):
                        continue
                    if (attempt + 1 == attempts or route.returncode != 0
                            or not route.stdout.startswith(address.encode() + b' ')):
                        sys.exit('isolation ' + family[1] + ' stopped')
                    break
                else:
                    return
                time.sleep(1)

        try:
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                require(emulator.poll() is None)
                try:
                    if guest('shell', 'getprop', 'sys.boot_completed') == '1':
                        break
                except (subprocess.SubprocessError, ValueError):
                    pass
                time.sleep(1)
            else:
                raise ValueError()
            initialize_offline()
            guard(settling=True)
            empty_packages()
            print('offline', flush=True)
            print('install_nearby', flush=True)
            verify(nearby, NEARBY_HASH)
            require('Success' in guest('install', '--no-incremental', nearby).splitlines())
            guard()
            print('install_probe', flush=True)
            require('Success' in guest('install', '--no-incremental', '-t', work / 'app.apk').splitlines())
            guard()
            print('instrument', flush=True)
            try:
                raw = guest('shell', 'am', 'instrument', '-w', '-r', PROBE + '/.Probe')
            except subprocess.TimeoutExpired as exc:
                raw = (exc.stdout or b'').decode('ascii', 'replace') + '\ntimeout'
            line, ok = result(raw)
            guard()
            print(line, flush=True)
            return 0 if ok else 1
        finally:
            # Terminate only the process started here, never another AVD.
            if emulator.poll() is None:
                emulator.terminate()
                try:
                    emulator.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    emulator.kill()


def main(args):
    require(len(args) == 4 and args[0] in PAGE_BYTES and args[2] == 'honor-framework'
            and args[3] in ('--build-only', '--guest'))
    api, samples, _, action = args
    nearby = Path(samples).resolve() / NEARBY
    os.umask(0o077)
    SCRATCH.mkdir(exist_ok=True)
    require(not SCRATCH.is_symlink())
    # Only the parent's explicit --guest uses the normal oem.sh temporary
    # AVD area. Never put a multi-GB AVD in the bounded build-only workspace.
    base = SCRATCH if action == '--build-only' else '/private/tmp'
    with tempfile.TemporaryDirectory(prefix='androp-oem.', dir=base) as wd:
        work = Path(wd)
        (work / 'tmp').mkdir()
        os.environ.update(WORK=wd, ANDROID_HOME=str(SDK), TMPDIR=str(work / 'tmp'),
                          ANDROID_USER_HOME=str(work / 'user'), ANDROID_AVD_HOME=str(work / 'avd'),
                          ANDROID_EMULATOR_HOME=str(work / 'user'))
        print('nearby', flush=True)
        verify_apk(nearby, NEARBY_HASH)
        if os.environ.get('HONOR_PICKER_APK'):
            # Validate provenance if supplied with the baseline command. It
            # plays no role in receiving and is never loaded or installed.
            print('picker', flush=True)
            verify_apk(Path(os.environ['HONOR_PICKER_APK']), PICKER_HASH)
        print('rom', flush=True)
        try:
            stage_rom(work, ROM)
        except ValueError as exc:
            if str(exc) in {Path(member).name for member in FILES}:
                sys.exit(str(exc) + ' stopped')
            raise
        print('compile', flush=True)
        command(['bash', P2P / 'build.sh', '--honor-framework'])
        print('package', flush=True)
        check_build(work)
        print('built', api, flush=True)
        if action == '--build-only':
            return 0
        print('boot', api, flush=True)
        return trial(api, work, nearby)


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, ImportError, subprocess.SubprocessError, zipfile.BadZipFile, KeyboardInterrupt):
        sys.exit('stopped')
