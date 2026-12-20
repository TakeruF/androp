# SPDX-License-Identifier: GPL-3.0-only
"""Test the packaged engine from a disposable signed sandbox host, on anDropNext only.

Creates a 3-minute TLS listener like the explicit app action. Names, IPs,
pairing codes, keys and unfiltered engine data are never written to the log.
"""
import json, os, plistlib, secrets, shutil, subprocess, sys, tempfile
from pathlib import Path
from trial_smoke import adb, pair, wait, tap, NAME, PACKAGE, DIGEST, hashlib

LAUNCHER = '''
import Foundation
let engine = Process()
engine.executableURL = Bundle.main.resourceURL!.appendingPathComponent("Engine/anDropEngine")
engine.environment = ProcessInfo.processInfo.environment.merging(["ANDROP_SANDBOXED":"1"]) { _, v in v }
engine.standardInput = FileHandle.standardInput
engine.standardOutput = FileHandle.standardOutput
engine.standardError = FileHandle.nullDevice
try engine.run()
engine.waitUntilExit()
exit(engine.terminationStatus)
'''


def host(app, root):
    bundle=root/'TrialRunner.app'
    contents=bundle/'Contents'
    binary=contents/'MacOS/TrialRunner'
    binary.parent.mkdir(parents=True)
    (contents/'Info.plist').write_bytes(plistlib.dumps({
        'CFBundleIdentifier':'org.androp.tests.trialhost','CFBundleExecutable':'TrialRunner',
        'CFBundlePackageType':'APPL','LSUIElement':True,
        'NSLocalNetworkUsageDescription':'Test the anDrop fixture on the local Android emulator.'
    }))
    src=app/'Contents/Resources/Engine'
    dst=contents/'Resources/Engine'
    shutil.copytree(src,dst,symlinks=True)
    rights=plistlib.loads(subprocess.check_output(['codesign','-d','--entitlements',':-',app],stderr=subprocess.DEVNULL))
    rights.pop('com.apple.security.temporary-exception.mach-lookup.global-name',None)
    (root/'rights.plist').write_bytes(plistlib.dumps(rights))
    (root/'main.swift').write_text(LAUNCHER)
    subprocess.run(['swiftc',root/'main.swift','-o',binary],check=True)
    subprocess.run(['codesign','--sign','-','--entitlements',root/'rights.plist',bundle],check=True)
    subprocess.run(['codesign','--verify','--strict','--deep',bundle],check=True)
    assert (src/'anDropEngine').read_bytes()==(dst/'anDropEngine').read_bytes()
    return binary


def exercise(binary):
    with subprocess.Popen([binary],stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as runner:
        session=secrets.token_hex(16)
        def send(**fields):
            runner.stdin.write(json.dumps(fields)+'\n')
            runner.stdin.flush()
        try:
            send(command='configure',huawei_enabled=False)
            send(command='trial',action='pair',session=session)
            for line in runner.stdout:
                event=json.loads(line)
                if event.get('event')!='trial' or event.get('session')!=session:continue
                code=event['code']
                print(code,flush=True)
                if event.get('finished'):
                    assert code=='trial_verified'
                    wait('Round trip · SHA-256 OK')
                    assert hashlib.sha256(adb('exec-out','run-as',PACKAGE,'cat','files/'+NAME)).hexdigest()==DIGEST
                    return
                if code=='trial_listening':
                    pair(event['endpoint'],event['pin'])
                elif code=='trial_compare':
                    assert any(n.get('text')==event['check'] for n in wait('Compare on Mac'))
                    send(command='trial',action='decision',session=session,prompt=event['prompt'],accept=True)
                elif code=='trial_offer':
                    tap('Accept')
                elif code=='trial_phone_saved':
                    tap('Send back')
                elif code=='trial_return_offer':
                    send(command='trial',action='decision',session=session,prompt=event['prompt'],accept=True)
            raise RuntimeError('Engine stopped')
        finally:
            runner.stdin.close()
            runner.wait(timeout=15)


if __name__=='__main__':
    if adb('emu','avd','name').decode().splitlines()[0]!='anDropNext' or adb('shell','getprop','ro.hardware').strip() not in (b'ranchu',b'goldfish'):
        raise RuntimeError('Use the isolated anDropNext emulator only')
    with tempfile.TemporaryDirectory(prefix='anDrop-host-') as path:
        exercise(host(Path(sys.argv[1]).resolve(), Path(path)))
