# SPDX-License-Identifier: GPL-3.0-only
"""Offline Xiaomi account lifecycle through XiaomiService's actual process pipes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
# A single pixel for NSImage decoding, without any real QR payload.
IMAGE = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='


def device(name, kind='xiaomi_phone', trust='authenticated', transport='wlan + ble'):
    return dict(device_id=name, device_name=name, device_type=kind, trust_state=trust,
                connection_state='connected', transport=transport)


def serve():
    fixture = Path(__file__).resolve().parent
    profile = Path(sys.argv[1]).resolve()
    if profile not in (fixture/'cancel/MiUnified', fixture/'normal/MiUnified'):
        (fixture/'unexpected-profile').touch()
        raise RuntimeError('helper invoked outside the new profile')
    root = profile.parent
    profile.mkdir(exist_ok=True)
    account = profile/'account'
    scanning = False
    devices = [device('Phone'), device('Tablet', 'xiaomi_pad'), device('Guest', trust='unknown'),
               device('Bluetooth', transport='ble')]
    for line in sys.stdin:
        request = json.loads(line)
        method = request['method']
        with (root/'requests').open('a') as log:
            print(method, file=log)
        assert request == dict(method=method, version=1, params={})
        if method == 'login':
            assert not account.exists() and not scanning
            scanning = True
            result = True
        else:
            assert method == 'service.snapshot'
            state = (root/'snapshot').read_text()
            if scanning and state == 'online':
                account.write_text('222222')
                scanning = False
            logged_in = account.exists() and state != 'broken'
            phase = 'ready' if logged_in else (state if scanning or state == 'broken' else '')
            # Return cached rows also when unavailable, as a guard against
            # treating stale discovery or a not-yet-signed-in snapshot as live.
            result = dict(phase=phase, logged_in=logged_in, service_running=logged_in and state != 'offline',
                          mode='pad' if logged_in else None, certificate_type=4 if logged_in else None,
                          has_macbook=False, qr=IMAGE if phase == 'scan' else None,
                          cross_device_flow_enabled=True, devices=devices, receiving=state == 'receiving')
        print(json.dumps(dict(ok=True, version=1, result=result)), flush=True)


def main():
    with tempfile.TemporaryDirectory(dir='/private/tmp') as tmp:
        folder = Path(tmp)
        program = folder/'UnifiedCheck'
        sources = ['Peer', 'Localization', 'XiaomiSharing', 'XiaomiAccount', 'XiaomiService', 'XiaomiUnified']
        subprocess.run(['swiftc', '-swift-version', '6', '-target', os.uname().machine + '-apple-macos14',
                        '-module-cache-path', folder/'modules', '-default-isolation', 'MainActor', '-D', 'XIAOMI_DEV',
                        *(ROOT/'Sources'/f'{name}.swift' for name in sources),
                        ROOT/'tests/xiaomi/UnifiedCheck.swift', '-o', program], check=True)
        mock = folder/'mock'
        mock.write_text(f'#!{sys.executable}\n' + Path(__file__).read_text())
        mock.chmod(0o700)
        for suite, actions in [('cancel', ['cancel', 'unlinked']), ('normal', ['login', 'restore', 'unlinked'])]:
            root = folder/suite
            legacy = root/'Mi/account'
            legacy.parent.mkdir(parents=True)
            legacy.write_text('111111')
            (root/'snapshot').write_text('scan')
            for action in actions:
                # A separate executable launch and clean defaults on every step
                # prove restoration depends on the new account on disk.
                home = root/action
                home.mkdir()
                env = dict(PATH=os.defpath, HOME=str(home), CFFIXED_USER_HOME=str(home), TMPDIR=str(home),
                           PYTHONDONTWRITEBYTECODE='1')
                subprocess.run([program, root, action], cwd=home, env=env, check=True, timeout=20)
                assert legacy.read_text() == '111111'
                assert not (folder/'unexpected-profile').exists()
                requests = (root/'requests').read_text().splitlines()
                assert requests.count('login') == 1, (suite, action, requests)
                assert set(requests) == {'login', 'service.snapshot'}
        print('Xiaomi single sign-in, restore, offline, cancel, busy and unlink checks passed')


if __name__ == '__main__':
    if Path(__file__).name == 'mock':
        serve()
    else:
        main()
