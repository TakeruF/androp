# SPDX-License-Identifier: GPL-3.0-only
"""Exercise an actual bundled controller without Bluetooth, Wi-Fi or an approvable connection."""
import base64
import json
from pathlib import Path
import select
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'Sources'))
from union_handoff import TrialGroup, _read
import hashlib


def probe(binary, profile):
    with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
        def ask(**obj):
            worker.stdin.write(json.dumps(obj).encode()+b'\n')
            worker.stdin.flush()
            if not select.select([worker.stdout], [], [], 8)[0]:
                worker.kill()
                raise RuntimeError('No worker reply')
            return json.loads(worker.stdout.readline())
        try:
            ready = ask(profile=profile)
            assert ready['code'] == 'ready'
            status = json.loads(base64.b64decode(ready['status']))
            # The prior test encoder requires this synthetic placeholder.
            status['mac'] = '02:00:00:00:00:42'
            group = TrialGroup('0123456789abcdef', '02:00:00:00:00:43', 41234, 2412,
                               'DIRECT-AB-aabbccddee', '12'*12)
            payload = group.encode(profile, json.dumps(status).encode(), hashlib.sha256(_read(status['key'])).hexdigest())
            assert ask(payload=base64.b64encode(payload).decode()) == {'code':'offered','ssid': group.ssid}
            assert ask(allow=False) == {'code':'cancelled','finished':True}
            assert worker.wait(timeout=6) == 0
        finally:
            if worker.poll() is None:
                worker.kill()


if __name__ == '__main__':
    for profile in ('vivo', 'HONOR'):
        probe(sys.argv[1], profile)
    print('Bundled controller: both encrypted offers accepted, both joins declined')
