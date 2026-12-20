# SPDX-License-Identifier: GPL-3.0-only
"""Parent-only, fresh AVD. No implicit device selection or shared ADB server."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import time

from run import ENTRY, PACKAGE, PASS, SDK, pinned, require

LAB = ENTRY.parents[1] / 'virtual-p2p/lab.sh'
LAB_PIN = 'd55614b20b06019d7b0504a9ece88ced5d3cee17cd09a713b766df482b917776'
PAGES = {'36': b'4096', '37': b'16384'}
PORT, SERVER, NETSIM = 5628, 15628, 26543
SERIAL = f'emulator-{PORT}'
ROUTES = (('-4', '192.0.2.1'), ('-6', '2001:db8::1'))
REPORT = (f'INSTRUMENTATION_RESULT: entry={PASS}\nINSTRUMENTATION_CODE: -1\n').encode()


def success(raw):
    # Only one complete am instrument -w -r result. No substring or line search.
    return raw in (REPORT, REPORT.replace(b'\n', b'\r\n'))


def unreachable(reply):
    return reply.returncode in (1, 2) and re.fullmatch(
        rb'(?:ip: )?(?:RTNETLINK answers: )?Network is unreachable(?:\r?\n)?',
        reply.stdout) is not None


def packages(raw, installed=False):
    rows = raw.splitlines()
    require(rows.count(b'package:android') == 1
            and all(re.fullmatch(rb'package:[a-zA-Z0-9_.]+', row) for row in rows)
            and rows.count(b'package:' + PACKAGE.encode()) == int(installed))


def listeners(reply, pid, ports):
    """An incomplete pair can settle during boot. A foreign owner never can."""
    if reply.returncode == 1 and reply.stdout == b'':
        return False
    require(reply.returncode == 0 and reply.stdout)
    owned = False
    seen = set()
    for row in reply.stdout.splitlines():
        if row.startswith(b'p'):
            require(row == f'p{pid}'.encode())
            owned = True
        elif row.startswith(b'n'):
            match = re.fullmatch(rb'n(?:127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})', row)
            require(owned and match and int(match[1]) in ports)
            seen.add(int(match[1]))
        else:
            require(owned and re.fullmatch(rb'f[0-9]+', row))
    return seen == ports


def sandbox(adb):
    # Limit IP egress from the very first avdmanager / emulator instruction.
    # Keep local Unix sockets available to the emulator. Even during startup
    # the private bridge cannot probe other emulator ports or open USB devices.
    allowed = (f'localhost:{PORT}', f'localhost:{PORT + 1}', f'localhost:{SERVER}') if adb else ('localhost:*',)
    profile = ['(version 1)', '(allow default)', '(deny network-outbound (remote ip "*:*"))',
               '(allow network-outbound ' + ' '.join(f'(remote ip "{p}")' for p in allowed) + ')',
               '(deny network-outbound (remote ip "localhost:5037"))',
               '(deny file-write*)', '(allow file-write* (subpath (param "WORK")) (literal "/dev/null"))',
               '(deny file-read* (subpath (param "OLD_ANDROID")))']
    if adb:
        profile.append('(deny iokit-open)')
    return '\n'.join(profile)


@contextmanager
def child(argv, work, env):
    # A new session also covers the launcher during AVD creation. Do not run
    # adb kill-server, emu kill, or signal a process discovered via lsof.
    process = subprocess.Popen(argv, cwd=work, env=env, start_new_session=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    try:
        yield process
    finally:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
            except ProcessLookupError:
                pass
        process.wait(timeout=10)


class Lab:
    def __init__(self, work, env, api, name):
        self.work, self.env, self.api, self.name = work, env, api, name
        self.home = work / 'avd'
        self.avd = self.home / (name + '.avd')
        self.adb = [*self.sandboxed(True), SDK / 'platform-tools/adb']

    def sandboxed(self, adb):
        return ['/usr/bin/sandbox-exec', '-D', 'WORK=' + str(self.work),
                '-D', 'OLD_ANDROID=' + str(Path.home() / '.android'), '-p', sandbox(adb)]

    def command(self, argv, timeout=5):
        return subprocess.run(argv, cwd=self.work, env=self.env, timeout=timeout,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def lookup(self, ports):
        return self.command(['/usr/sbin/lsof', '-nP', *(f'-iTCP:{p}' for p in ports),
                             '-sTCP:LISTEN', '-Fpn'])

    def owns(self, process, ports):
        require(process.poll() is None)
        ok = listeners(self.lookup(ports), process.pid, ports)
        require(process.poll() is None)
        return ok

    def target(self):
        require(self.owns(self.server, {SERVER}) and self.owns(self.emulator, {PORT, PORT + 1}))
        require(self.home.is_dir() and self.avd.is_dir() and self.avd.resolve() == self.avd)
        argv = [*self.adb, '-H', '127.0.0.1', '-P', str(SERVER), '-s', SERIAL]
        name = self.command([*argv, 'emu', 'avd', 'name'])
        require(name.returncode == 0 and name.stdout.splitlines()
                in ([self.name.encode()], [self.name.encode(), b'OK']))
        require(self.emulator.poll() is None and self.server.poll() is None)
        return argv

    def call(self, *args, timeout=30):
        reply = self.command([*self.target(), *args], timeout)
        require(self.emulator.poll() is None and self.server.poll() is None)
        return reply

    def checked(self, *args, timeout=30):
        reply = self.call(*args, timeout=timeout)
        require(reply.returncode == 0)
        return reply.stdout

    def shell(self, *args):
        return self.checked('shell', *args).removesuffix(b'\n').removesuffix(b'\r')

    def identity(self):
        require(self.shell('getprop', 'sys.boot_completed') == b'1'
                and self.shell('getprop', 'ro.hardware') == b'ranchu'
                and self.shell('getprop', 'ro.build.version.sdk') == self.api.encode()
                and self.shell('getconf', 'PAGE_SIZE') == PAGES[self.api])

    def fresh(self):
        self.identity()
        packages(self.shell('pm', 'list', 'packages', '-u', '--user', '0'))

    def boot(self):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            require(self.owns(self.server, {SERVER}))
            if self.owns(self.emulator, {PORT, PORT + 1}):
                boot = self.call('shell', 'getprop', 'sys.boot_completed', timeout=10)
                if boot.returncode == 0 and boot.stdout.splitlines() == [b'1']:
                    return
                require((boot.returncode == 0 and boot.stdout.strip() in (b'', b'0'))
                        or (boot.returncode > 0 and boot.stdout.strip() in
                            (b'adb: device offline', b'error: device offline',
                             f"adb: device '{SERIAL}' not found".encode(),
                             f"error: device '{SERIAL}' not found".encode())))
            time.sleep(1)
        raise TimeoutError()

    def initialize(self):
        self.fresh()
        self.shell('cmd', 'connectivity', 'airplane-mode', 'enable')
        self.fresh()
        self.shell('svc', 'wifi', 'disable')
        for attempt in range(30):
            self.fresh()
            data = self.call('shell', 'svc', 'data', 'disable', timeout=10)
            if data.returncode == 0:
                break
            require(data.returncode > 0 and attempt < 29)
            time.sleep(1)
        time.sleep(3)

    def guard(self, settling=False):
        for attempt in range(15 if settling else 1):
            self.identity()
            require(self.shell('cmd', 'connectivity', 'airplane-mode') == b'enabled')
            for family, address in ROUTES:
                route = self.call('shell', 'ip', family, 'route', 'get', address, timeout=10)
                if unreachable(route):
                    continue
                require(settling and attempt < 14 and route.returncode == 0
                        and route.stdout.startswith(address.encode() + b' '))
                time.sleep(1)
                break  # Always repeat both lookups in the same round.
            else:
                return
        raise ValueError()

    def exercise(self, package_hash):
        self.boot()
        print('initialize', flush=True)
        self.initialize()
        self.guard(settling=True)
        self.fresh()
        print('offline', flush=True)
        apk = self.work / 'test.apk'
        pinned(apk, package_hash)
        install = self.checked('install', '--no-incremental', '-t', '--user', '0', apk, timeout=60)
        require(install.splitlines() in ([b'Success'], [b'Performing Streamed Install', b'Success']))
        self.guard()
        packages(self.shell('pm', 'list', 'packages', '-u', '--user', '0'), installed=True)
        print('instrument', flush=True)
        raw = self.checked('shell', 'am', 'instrument', '--user', '0', '-w', '-r',
                           PACKAGE + '/.Probe', timeout=60)
        self.guard()
        require(success(raw))

    def start(self, package_hash):
        busy = self.lookup((PORT, PORT + 1, SERVER, NETSIM))
        require(busy.returncode == 1 and not busy.stdout)
        self.home.mkdir(mode=0o700)
        (self.work / 'lab.sh').write_bytes(pinned(LAB, LAB_PIN))
        server = [*self.adb, '-L', f'tcp:127.0.0.1:{SERVER}', '--one-device', SERIAL, 'server', 'nodaemon']
        launch = [*self.sandboxed(False), '/bin/bash', '--noprofile', '--norc', '-c',
                  'set -e; source ./lab.sh; launch_lab_avd "$1" "$2" "$3"',
                  'entry', self.name, str(PORT), self.api]
        print('private bridge', flush=True)
        with child(server, self.work, self.env) as self.server:
            for _ in range(40):
                if self.owns(self.server, {SERVER}):
                    break
                time.sleep(0.25)
            else:
                raise TimeoutError()
            print('boot ' + self.api, flush=True)
            with child(launch, self.work, self.env) as self.emulator:
                self.exercise(package_hash)


def trial(work, env, api, package_hash):
    require(sys.platform == 'darwin' and api in PAGES and work.parent == Path('/private/tmp')
            and work.resolve() == work and work.name.startswith('androp-entry.')
            and env['WORK'] == str(work) and env['HOME'] == str(work / 'home')
            and env['ANDROID_AVD_HOME'] == str(work / 'avd'))
    env = dict(env, CFFIXED_USER_HOME=env['HOME'], ANDROID_ADB_SERVER_PORT=str(SERVER),
               ADB_MDNS_AUTO_CONNECT='0', ADB_MDNS='0', ADB_LOCAL_TRANSPORT_MAX_PORT='5554',
               JAVA_TOOL_OPTIONS='-Duser.home=' + env['HOME'] + ' -XX:-UsePerfData')
    Lab(work, env, api, 'AndropEntry' + secrets.token_hex(12)).start(package_hash)
