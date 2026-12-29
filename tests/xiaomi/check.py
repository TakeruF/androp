# SPDX-License-Identifier: GPL-3.0-only
"""Private child-process fixture for macOS. No phone, login, LAN or external service."""
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
def phone(identifier, kind='xiaomi_phone', state='authenticated'):
    return dict(device_id=identifier, device_type=kind, device_name='Demo', trust_state=state, connection_state='connected', transport='wlan + ble')

def snapshot(**fields):
    devices = [dict(phone('F'), transport='ble'), dict(phone('G'), connection_state='not_connected'), phone('A'), phone('B', 'xiaomi_pad'), phone('C', state='unknown'),
               phone('D'), phone('d'), phone('E', 'xiaomi_pc'), phone(' ')]
    return dict(dict(devices=devices, logged_in=True, service_running=True, cross_device_flow_enabled=True), **fields)

def main():
    with tempfile.TemporaryDirectory(dir='/private/tmp') as tmp:
        folder = Path(tmp)
        program = folder / 'check'
        subprocess.run(['swiftc', '-swift-version', '6', '-target', 'arm64-apple-macos14' if os.uname().machine == 'arm64' else 'x86_64-apple-macos14',
                        '-module-cache-path', ROOT/'build/module-cache', '-default-isolation', 'MainActor', '-D', 'XIAOMI_DEV',
                        ROOT/'Sources/Peer.swift', ROOT/'Sources/Localization.swift', ROOT/'Sources/XiaomiSharing.swift',
                        ROOT/'Sources/XiaomiAccount.swift', ROOT/'Sources/XiaomiService.swift',
                        ROOT/'tests/xiaomi/Check.swift', '-o', program], check=True)
        path = folder/'sample.txt'
        path.write_text('0123456789')
        mock = folder/'mock'
        mock.write_text(f"#!{sys.executable}\n" + Path(__file__).read_text())
        mock.chmod(0o700)
        subprocess.run([program, folder], timeout=15, check=True)

def serve():
    path = Path(sys.argv[1])/'sample.txt'
    def reply(method, result, params=None, version=1, drop=False):
        req = json.loads(sys.stdin.readline())
        if method == "mishare.transfers": params = dict(ids=ids[:2])
        assert req == dict(method=method, version=1, params=params or {}), req.get('method')
        if not drop:
            print(json.dumps(dict(ok=True, version=version, result=result)), flush=True)

    def discover(**fields):
        reply('service.snapshot', snapshot(**fields))
    if path.parent.name == "test-identity":
        if path.parent.exists():
            discover(phase="ready")
            discover(phase="ready", devices=[])
            discover(phase="broken", logged_in=False, devices=[])
            discover(phase="ready", mode="pad", certificate_type=4, has_macbook=False)
            reply("identity.enroll", True)
            discover(phase="scan", mode="pad", certificate_type=4, has_macbook=False)
            discover(phase="ready", mode="macbook", certificate_type=14, has_macbook=True)
            reply("identity.select", True, dict(mode="pad"))
            discover(phase="ready", mode="pad", certificate_type=4, has_macbook=True)
            reply("identity.select", True, dict(mode="macbook"))
            discover(phase="ready", mode="macbook", certificate_type=14, has_macbook=True)
        else:
            discover(phase="", logged_in=False, devices=[])
            reply("login", True)
            discover(phase="ready", devices=[])
        return

    ids = ['00000000-0000-4000-8000-00000000000'+str(i) for i in range(3)]
    def row(i, phase='completed', **kwargs):
        return dict(dict(transfer_id=ids[i], transferred_bytes=10, total_bytes=10,
                    phase=phase, is_complete=phase=='completed', failed=phase=='failed'), **kwargs)
    reply("login", True)
    reply("decide", True, dict(id="test",accept=False))
    reply('service.snapshot', snapshot())
    reply('service.snapshot', snapshot(logged_in=False))
    reply('service.snapshot', snapshot(service_running=False))
    discover(devices=[phone('B')])
    discover()
    reply('mishare.send', dict(status='accepted', transfer_ids=ids[:2]), dict(target='B', paths=[str(path)]*2))
    reply('mishare.transfers', [row(0), row(1,'transferring',transferred_bytes=3), row(2,'failed')])
    reply('mishare.transfers', [row(0)])
    reply('mishare.transfers', [row(1), row(0)])
    reply('mishare.transfers', [row(0), row(1,'failed',rejected=True)])
    for i in ids[:2]:
        reply('mishare.cancel_transfer', dict(cancelled=True), dict(transfer_id=i))
    reply('service.snapshot', snapshot(), version=2)
    discover()
    reply('mishare.send', {}, dict(target='B', paths=[str(path)]), drop=True)

if __name__ == '__main__':
    if len(sys.argv) > 1:
        serve()
    else:
        main()
