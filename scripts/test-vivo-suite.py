#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Exercise the vivo pause helper from a sandboxed host, without PC Suite.

Builds a stub host around the real helper sources and points the helper at a
stand-in login job. The real vivo job is never named in this build. Pass
--identity to sign with a real certificate and also check the team requirement.
"""
import argparse
import os
from pathlib import Path
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
LABEL = 'com.takeruf.anDrop.test.vivo-stand-in'
HOST = 'com.takeruf.anDrop.helpertest'
JOB = f'gui/{os.getuid()}/{LABEL}'
# Like the app, the stub keeps one connection open until it quits or dies. The
# helper treats a host that leaves during a pause as a crash and restores the job.
STUB = '''
import Foundation
@main enum Host {
    @MainActor static func main() async {
        let mode = CommandLine.arguments[1]
        if mode == "quit-paused" || mode == "quit-stopped" {
            // Use the app's real controller and synchronous quit path with
            // only the test job. No engine is holding the port in this host.
            let suite = VivoSuite(installed: { true })
            await suite.check()
            if mode == "quit-paused" {
                precondition(suite.state == .running)
                await suite.pause()
                await suite.tick(now: .now.addingTimeInterval(86_400))
                precondition(suite.state == .paused && suite.needsRestoreAtExit)
            } else {
                precondition(suite.state == .absent && !suite.needsRestoreAtExit)
            }
            suite.restoreBeforeExit()
            precondition(!suite.needsRestoreAtExit)
            return
        }
        runCommands(serviceName: mode)
    }

    static func runCommands(serviceName: String) {
        let connection = NSXPCConnection(serviceName: serviceName)
        connection.remoteObjectInterface = NSXPCInterface(with: VivoSuiteControl.self)
        connection.resume()
        while let action = readLine() {
            let done = DispatchSemaphore(value: 0)
            let say: @Sendable (String) -> Void = { print($0); fflush(stdout); done.signal() }
            let proxy = connection.remoteObjectProxyWithErrorHandler { @Sendable _ in say("refused") } as! VivoSuiteControl
            switch action {
            case "status": proxy.status(reply: say)
            case "resume": proxy.resume(reply: say)
            default: proxy.pause(reply: say)
            }
            if done.wait(timeout: .now() + 25) == .timedOut { say("timeout") }
        }
    }
}
'''
JOB_SOURCE = '''
import signal, socket, sys, time
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(('127.0.0.1', int(sys.argv[1])))
def stop(*_):
    time.sleep(1)  # The real service is slow to leave as well.
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
while True: s.recv(100)
'''


def run(*command):
    subprocess.run([str(part) for part in command], check=True, capture_output=True)


def launchctl(*arguments):
    return subprocess.run(['launchctl', *map(str, arguments)], capture_output=True).returncode


def bundle(stage, name, identifier, identity, plist):
    app = stage / name
    service = app / 'Contents/XPCServices' / f'{HOST}.VivoPause.xpc'
    for folder in (app, service):
        (folder / 'Contents/MacOS').mkdir(parents=True)
    shutil.copy2(stage / 'Host', app / 'Contents/MacOS/Host')
    shutil.copy2(stage / 'VivoPause', service / 'Contents/MacOS/VivoPause')
    (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({
        'CFBundleIdentifier': identifier, 'CFBundleExecutable': 'Host', 'CFBundlePackageType': 'APPL', 'LSUIElement': True}))
    (service / 'Contents/Info.plist').write_bytes(plistlib.dumps({
        'CFBundleIdentifier': HOST + '.VivoPause', 'CFBundleExecutable': 'VivoPause', 'CFBundlePackageType': 'XPC!',
        'StandInPlist': str(plist), 'XPCService': {'ServiceType': 'Application'}}))
    rights = stage / 'rights.plist'
    rights.write_bytes(plistlib.dumps({'com.apple.security.app-sandbox': True}))
    run('codesign', '--force', '--options', 'runtime', '--sign', identity, service)
    run('codesign', '--force', '--options', 'runtime', '--sign', identity, '--entitlements', rights, app)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--identity', default='-')
    identity = parser.parse_args().identity
    if launchctl('print', JOB) == 0:
        raise SystemExit('A previous stand-in job is still loaded.')
    with tempfile.TemporaryDirectory(prefix='androp-vivo-suite-') as folder:
        stage = Path(folder).resolve()
        (stage / 'Host.swift').write_text(STUB)
        (stage / 'job.py').write_text(JOB_SOURCE)
        shared = ROOT / 'Sources/VivoSuiteProtocol.swift'
        builds = [subprocess.Popen(['swiftc', '-swift-version', '6', '-parse-as-library', '-module-cache-path',
                                    str(stage / name / 'cache'), *map(str, inputs), '-o', str(stage / output)])
                  for name, output, inputs in (
                      ('a', 'Host', [shared, ROOT / 'Sources/VivoSuite.swift', stage / 'Host.swift']),
                      ('b', 'VivoPause', ['-D', 'VIVO_SUITE_TEST', shared, ROOT / 'Sources/VivoSuiteService.swift']))]
        if any([build.wait() for build in builds]):
            raise SystemExit('Build failed')
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
            free.bind(('127.0.0.1', 0))
            port = free.getsockname()[1]
        plist = stage / 'job.plist'
        plist.write_bytes(plistlib.dumps({
            'Label': LABEL, 'ProgramArguments': [sys.executable, str(stage / 'job.py'), str(port)],
            'RunAtLoad': True, 'KeepAlive': {'SuccessfulExit': False}}))
        plist.chmod(0o644)

        def occupied():
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                try:
                    probe.bind(('127.0.0.1', port))
                except OSError:
                    return True
                return False

        def expect(value, *, within=6):
            deadline = time.monotonic() + within
            while occupied() != value:
                if time.monotonic() > deadline:
                    raise SystemExit('Port should be ' + ('occupied' if value else 'free'))
                time.sleep(0.1)

        def host(app):
            process = subprocess.Popen([app / 'Contents/MacOS/Host', HOST + '.VivoPause'], text=True, bufsize=1,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            hosts.append(process)
            return process

        def check(process, action, wanted):
            process.stdin.write(action + '\n')
            process.stdin.flush()
            answer = process.stdout.readline().strip()
            print(f'{action:7} {answer}')
            if answer != wanted:
                raise SystemExit(f'{action}: expected {wanted}')

        hosts = []
        app = bundle(stage, 'Host.app', HOST, identity, plist)
        other = bundle(stage, 'Other.app', HOST + '.other', identity, plist)
        try:
            def exercise_quit(mode, running):
                subprocess.run([app / 'Contents/MacOS/Host', mode], check=True, timeout=30)
                expect(running)
                print(f'{mode}: job running = {running}')

            exercise_quit('quit-stopped', False)
            live = host(app)
            check(live, 'status', 'stopped')
            check(live, 'pause', 'absent')  # Never adopt a job that was already off.
            if launchctl('bootstrap', JOB.rsplit('/', 1)[0], plist):
                raise SystemExit('Could not load the stand-in job')
            expect(True)
            exercise_quit('quit-paused', True)
            check(live, 'status', 'running')
            for _ in range(3):
                check(live, 'pause', 'stopped')
                expect(False, within=0)  # A reply means that the port is free.
                check(live, 'resume', 'running')
                expect(True)
            check(live, 'resume', 'running')
            for _ in range(3):
                check(live, 'pause', 'stopped')
                live.kill()
                expect(True)  # The helper alone restores it.
                live = host(app)
                check(live, 'status', 'running')
            check(host(other), 'pause', 'refused')
            if identity != '-':
                # Same name, but not our team.
                fake = bundle(stage, 'Fake.app', HOST, identity, plist)
                run('codesign', '--force', '--sign', '-', '--entitlements', stage / 'rights.plist', fake)
                check(host(fake), 'pause', 'refused')
            expect(True, within=0)
            plist.chmod(0o666)
            check(live, 'pause', 'failed')  # Anyone could have replaced this file.
            expect(True, within=0)
        finally:
            for process in hosts:
                process.kill()
                process.communicate()
            launchctl('bootout', JOB)
    print('Vivo pause helper verified with a stand-in job.')


if __name__ == '__main__':
    main()
