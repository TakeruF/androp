# SPDX-License-Identifier: GPL-3.0-only
"""Read-only OPPO Mac discovery checks. No raw device identifiers in reports."""
import argparse
import json
import re
import subprocess
import time
from collections import Counter
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class MacProfile:
    family: str
    local_type: int
    model_code: str
    android_type: int


def profile(model):
    # Local model mapping and expected Android enum, NOT a BLE wire layout.
    if model in ('MacBook', 'MacBook Pro', 'MacBook Air'):
        return MacProfile('MACBOOK', 3, '93CA67', 11)
    if model in ('iMac', 'iMac Pro'):
        return MacProfile('IMAC', 4, '4D6B3B', 12)
    return None


def local_profile():
    result = subprocess.run(['/usr/sbin/system_profiler', 'SPHardwareDataType', '-json'],
                            capture_output=True, check=True, timeout=15)
    hardware = json.loads(result.stdout)['SPHardwareDataType'][0]
    return profile(hardware.get('machine_name'))


def marker(line):
    # The Windows and Mac listeners share the same tag AND connected message.
    # Only the Mac listener emits "find mac device". Never retain the payload.
    if 'MacAgentManager' in line:
        if 'onSocketAvailable, agent=' in line:
            return 'mac_socket_available'
        if 'onSocketUnavailable, agent=' in line:
            return 'mac_socket_unavailable'
    if 'MacProviderAgent' in line:
        if 'onAgentAvailable, not MacProviderAgent' in line:
            return 'unexpected_provider'
        if 'onAgentAvailable, ' in line:
            return 'provider_available'
        if 'requestAgent onError' in line:
            return 'provider_error'
    if 'MacTransferManager' not in line:
        return None
    if 'IAgent Connected, deviceId=' in line:
        return 'agent_connected_unspecified'
    if 'find device by id: DisplayDevice(' in line:
        return 'lookup_by_id'
    if 'find device by state: DisplayDevice(' in line:
        return 'lookup_by_state'
    if 'find device DisplayDevice(' in line:
        return 'pc_branch'
    if 'find mac device DisplayDevice(' in line:
        display = line.split('find mac device DisplayDevice(', 1)[1]
        match = re.match(r'tempId=[^,]*, dvd=[^,]*, deviceType=(MACBOOK|IMAC), '
                         r'modelId=[^,]*, displayName=[^,]*, deviceState=CONNECTED,', display)
        return 'connected_' + match[1] if match else 'mac_branch_unconfirmed'
    if 'IAgent Disconnected' in line:
        return 'agent_disconnected'
    if 'IAgent connect failure' in line:
        return 'agent_error'
    return None


def summarize(lines, expected):
    counts = Counter()
    sequence = []
    for line in lines:
        tag = marker(line)
        if tag:
            counts[tag] += 1
            if len(sequence) < 64:
                sequence.append(tag)
    return dict(counts=dict(counts), first_events=sequence,
                observed_matching_family=bool(expected and counts['connected_' + expected.family]),
                source='oshare_process', identity='unverified', icon='unverified')


def adb(*args):
    result = subprocess.run(['adb', *args], capture_output=True, timeout=12,
                            text=True, errors='replace')
    if result.returncode:
        raise RuntimeError('adb command failed')
    return result.stdout


def observe(expected, seconds=0):
    if type(seconds) is not int or not 0 <= seconds <= 60:
        raise ValueError('Invalid observation window')
    devices = [line.split()[1] for line in adb('devices').splitlines()[1:]
               if len(line.split()) >= 2]
    if devices != ['device']:
        return {'adb': 'unauthorized' if devices == ['unauthorized'] else 'need_one_device'}
    pid = adb('shell', 'pidof', 'com.coloros.oshare').strip()
    if not re.fullmatch('[0-9]+', pid):
        return {'adb': 'oshare_not_running'}
    start = ''
    if seconds:
        stamp = adb('shell', 'date', '+%s.%3N').strip()
        if not re.fullmatch(r'[0-9]{10}[.][0-9]{3}', stamp):
            return {'adb': 'clock_unavailable'}
        start = '-T ' + stamp
        time.sleep(seconds)
    # Only fixed markers enter the report. Do not clear logcat or open the app.
    command = ("set -o pipefail; logcat -d -v tag --pid=" + pid + " " + start +
               " | sed -nE '/MacProviderAgent|MacTransferManager|MacAgentManager/p' | tail -n 500")
    try:
        lines = adb('shell', command)
    except RuntimeError:
        return {'adb': 'logcat_unavailable'}
    if adb('shell', 'pidof', 'com.coloros.oshare').strip() != pid:
        return {'adb': 'oshare_restarted'}
    return {'adb': 'ready', 'window': seconds or 'buffer', **summarize(lines.splitlines(), expected)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', action='store_true', help='summarize existing OShare log markers')
    parser.add_argument('--watch', type=int, choices=range(1, 61), metavar='SECONDS',
                        help='observe only new markers for 1–60 seconds')
    args = parser.parse_args()
    if args.watch and not args.adb:
        parser.error('--watch requires --adb')
    local = local_profile()
    report = {'expected_profile': asdict(local) if local else None}
    if args.adb:
        report['phone'] = observe(local, args.watch)
    print(json.dumps(report, indent=2))
