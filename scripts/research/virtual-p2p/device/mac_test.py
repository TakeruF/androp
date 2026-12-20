# SPDX-License-Identifier: GPL-3.0-only
"""One USB-selected P2P Lab fixture. A Wi-Fi change requires --return-ssid."""
import argparse
import ipaddress
import hashlib
import inspect
import json
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT/'Sources'))
from network_routes import bind_interface, interfaces

FIXTURE = b'anDropFixture'
SETUP = '/usr/sbin/networksetup'
LAB = 'local.androp.p2plab'
DEFAULT_HELPER = ROOT/'build/handoff-13907/JoinGroup'


def capture(*args, timeout=5):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return result.stdout.strip() if result.returncode == 0 else ''


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def wifi():
    found = re.findall(r'Hardware Port: Wi-Fi\s+Device: (en\d+)', capture(SETUP, '-listallhardwareports'))
    check(len(found) == 1, 'no unique Wi-Fi interface')
    return found[0]


def saved(device, ssid):
    lines = capture(SETUP, '-listpreferredwirelessnetworks', device).splitlines()
    check(lines and lines[0].endswith(' ' + device + ':'), 'cannot verify saved Wi-Fi list')
    return ssid in [line.strip() for line in lines[1:]]


def lease(device):
    ip = capture('/usr/sbin/ipconfig','getifaddr',device)
    gw = capture('/usr/sbin/ipconfig','getoption',device,'router')
    server = capture('/usr/sbin/ipconfig','getoption',device,'server_identifier')
    return ip, gw, server


def validate(payload):
    value = json.loads(payload)
    check(type(value) is dict and set(value) == {'ssid','psk','host','port'} and
          all(isinstance(value[k],str) for k in ('ssid','psk','host')) and
          re.fullmatch(r'DIRECT-AB-[a-f0-9]{10}',value['ssid']) and
          re.fullmatch(r'[a-f0-9]{24}',value['psk']) and
          type(value['port']) is int and 1024 <= value['port'] <= 65535, 'invalid test group')
    try:
        ip = ipaddress.IPv4Address(value['host'])
    except ValueError:
        raise RuntimeError('invalid group owner') from None
    check(any(ip in ipaddress.IPv4Network(n) for n in ('192.168.0.0/16','172.16.0.0/12','10.0.0.0/8')),
          'invalid group owner')
    return value


def echo(sock):
    sock.sendall(FIXTURE)
    sock.shutdown(socket.SHUT_WR)
    reply = bytearray()
    while len(reply) <= len(FIXTURE):
        block = sock.recv(len(FIXTURE)+1-len(reply))
        if not block:
            break
        reply.extend(block)
    check(reply == FIXTURE and hashlib.sha256(reply).digest() == hashlib.sha256(FIXTURE).digest(),
          'fixture mismatch')


def transfer(host, port, local_address):
    device = wifi()
    with socket.socket() as sock:
        sock.settimeout(6)
        bind_interface(sock,device)
        sock.bind((local_address,0))
        sock.connect((host,port))
        check(sock.getsockname()[0] == local_address and sock.getpeername() == (host,port),
              'unexpected socket endpoints')
        echo(sock)
    print('Mac Wi-Fi -> Android GO -> Mac: 13 bytes, SHA-256 matched', flush=True)


def route(device, group, previous, dhcp_owner):
    if dhcp_owner:
        local, router, owner = lease(device)
        # A P2P group may omit the default route. Never try addresses on the
        # subnet to discover the owner. Require independent USB confirmation.
        if not local or owner != group['host'] or (router and router != owner):
            return None
    else:
        owner = group['host']
    host = ipaddress.IPv4Address(owner)
    routes = [row for row in interfaces() if host in row.network]
    if len(routes) != 1:
        return None
    row = routes[0]
    if (row.interface != device or row.address in (owner, previous)
            or host in (row.network.network_address, row.network.broadcast_address)
            or (dhcp_owner and row.address != local)):
        return None
    return owner, group['port'], row.address


def run_on_group(device, group, previous, dhcp_owner, operation):
    for _ in range(28):
        endpoint = route(device, group, previous, dhcp_owner)
        if endpoint is not None:
            if dhcp_owner:
                print('Wi-Fi DHCP server matched the USB-confirmed group owner', flush=True)
            return operation(*endpoint)
        time.sleep(.5)
    raise RuntimeError('no confirmed test group route on Wi-Fi')


def restore(device, previous, return_ssid, test_ssid):
    for attempt in range(32):
        if attempt in (0,12,24):
            try:
                capture(SETUP,'-setairportnetwork',device,return_ssid,timeout=12)
            except subprocess.TimeoutExpired:
                pass
        time.sleep(.8)
        try:
            current = lease(device)
        except subprocess.TimeoutExpired:
            continue
        if current[0] and current[1:] == previous[1:]:
            if saved(device,test_ssid):
                capture(SETUP,'-removepreferredwirelessnetwork',device,test_ssid)
                check(not saved(device, test_ssid), 'trial network is still listed')
            print('Mac original gateway and DHCP server restored, trial network absent from saved list', flush=True)
            return
    raise RuntimeError('could not confirm previous Wi-Fi lease')


def with_group(group, operation, *, return_ssid=None, helper=DEFAULT_HELPER, dhcp_owner=False):
    """Run a synchronous lab operation(host, port, local_address) exactly once.

    Only a supplied return SSID enables switching. The operation must finish
    its own I/O before returning. Even an exception triggers restoration.
    """
    group = validate(json.dumps(group))
    check(callable(operation) and not inspect.iscoroutinefunction(operation), 'synchronous lab operation required')
    device = wifi()
    if return_ssid is None:
        return run_on_group(device,group,None,dhcp_owner,operation)
    original = lease(device)
    check(isinstance(return_ssid, str) and return_ssid and return_ssid != group['ssid'] and
          all(original) and saved(device,return_ssid) and not saved(device,group['ssid']),
          'cannot establish original network')
    owner = ipaddress.IPv4Address(group['host'])
    check(not any(owner in r.network for r in interfaces()), 'overlapping upstream and group subnets')
    print('Test group and saved return network confirmed',flush=True)
    try:
        result = subprocess.run([helper], input=json.dumps(group), text=True, capture_output=True, timeout=20)
        if result.returncode != 0:
            check(result.returncode in (3,4), 'invalid group for CoreWLAN')
            # macOS can withhold scan names even on a directed scan. Ask the
            # system to join by the ephemeral test SSID, never log its key.
            print('Using temporary group by name', flush=True)
            try:
                capture(SETUP,'-setairportnetwork',device,group['ssid'],group['psk'],timeout=18)
            except subprocess.TimeoutExpired:
                # The exception contains command-line arguments with the test key.
                raise RuntimeError('temporary group association timed out') from None
        return run_on_group(device,group,original[0],dhcp_owner,operation)
    finally:
        restore(device,original,return_ssid,group['ssid'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--transport', type=int, required=True)
    parser.add_argument('--return-ssid')
    parser.add_argument('--helper', type=Path, default=DEFAULT_HELPER)
    parser.add_argument('--dhcp-owner', action='store_true')
    args = parser.parse_args()
    adb = ('adb','-t',str(args.transport))
    check(capture(*adb,'get-devpath').startswith('usb:'), 'physical USB device required')
    def read(name):
        return capture(*adb,'exec-out','run-as',LAB,'cat','files/'+name)
    check(read('state') == 'ready', 'phone not ready')
    group = validate(read('endpoint'))
    check(read('state') == 'ready' and group == validate(read('endpoint')), 'session changed')
    with_group(group, transfer, return_ssid=args.return_ssid, helper=args.helper, dhcp_owner=args.dhcp_owner)
    for _ in range(12):
        if read('state') == 'complete':
            print('Phone confirmed transfer and removed the test group',flush=True)
            return
        time.sleep(.5)
    raise RuntimeError('phone did not confirm cleanup')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except Exception as error:
        sys.exit('Lab stopped: '+type(error).__name__)
