# SPDX-License-Identifier: GPL-3.0-only
"""Private one-shot pipe between the Mac app and the Union trial. No persistent profile."""
import asyncio
import base64
from contextlib import redirect_stdout
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import select
import stat
import sys
import time

if not getattr(sys, 'frozen', False):
    ROOT = Path(__file__).resolve().parents[3]
    sys.path[:0] = [str(ROOT/'Sources'), str(ROOT/'scripts/research/virtual-p2p/device')]
import mac_test as wifi
from native_receive import Exchange, PROFILES, check, receive

PRIVATE = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '192.168.0.0/16', '172.16.0.0/12')))


def event(code, **fields):
    print(json.dumps(dict(code=code, **fields), separators=(',', ':')), flush=True)


def command(timeout):
    check(select.select([sys.stdin], [], [], timeout)[0])
    raw = sys.stdin.buffer.readline(3072)
    check(raw.endswith(b'\n'))
    obj = json.loads(raw)
    check(type(obj) is dict)
    return obj


def endpoint(interface, before, port):
    local, router, owner = wifi.lease(interface)
    if not local or not owner or (router and router != owner) or local == before[0] or owner in before:
        return None
    if not any(ipaddress.IPv4Address(owner) in net for net in PRIVATE):
        return None
    result = wifi.route(interface, {'host': owner, 'port': port}, before[0], True)
    if result and result[2] == local and local != owner:
        return result
    return None


def trial(group, profile, approval):
    # Approval includes the existing SSID observed via CoreWLAN at the click.
    # Only ever supply that verified *saved* network to the OS restore command.
    device, original = approval['interface'], approval['original']
    check(approval.get('allow') is True and isinstance(original, str) and original.isprintable()
          and original == original.strip() and not original.startswith('-') and 0 < len(original.encode()) <= 32
          and original != group.ssid and re.fullmatch('en[0-9]+', device) and wifi.wifi() == device)
    before = wifi.lease(device)
    check(all(before) and wifi.saved(device, original) and not wifi.saved(device, group.ssid))
    result = 'join_failed'
    try:
        # Swift uses CoreWLAN for the password, never process arguments or disk.
        event('associate', ssid=group.ssid, secret=group.password)
        check(command(24).get('joined') is True)
        result = 'route_failed'
        event('route')
        for _ in range(24):
            route = endpoint(device, before, group.port)
            if route:
                break
            time.sleep(0.45)
        check(route is not None)
        result = 'transfer_failed'
        event('connecting')
        asyncio.run(receive(*route, profile, event))
        result = 'complete'
    except Exception:
        pass
    finally:
        try:
            event('restoring')
        except OSError:
            pass
        try:
            with redirect_stdout(io.StringIO()):
                wifi.restore(device, before, original, group.ssid)
        except Exception:
            result = 'restore_failed'
    return result


def main():
    # Group data is never emitted to a terminal or redirected to a file.
    if not all(stat.S_ISFIFO(os.fstat(s.fileno()).st_mode) for s in (sys.stdin, sys.stdout)):
        return 2
    code = 'failed'
    try:
        start = command(6)
        profile = start['profile']
        check(profile in PROFILES)
        session = Exchange()
        event('ready', status=base64.b64encode(session.status).decode())
        code = 'offer_failed'
        # Swift caps launch at 95 s, advertising at 75 s, then grants a
        # single 20 s write window starting with the first valid read.
        msg = command(195)
        group = session.consume(base64.b64decode(msg['payload'], validate=True))
        event('offered', ssid=group.ssid)
        code = 'expired'
        approval = command(30)
        if approval.get('allow') is True:
            code = 'return_unavailable'
            code = trial(group, profile, approval)
        else:
            code = 'cancelled'
    except Exception:
        pass
    event(code, finished=True)
    return 0 if code in ('complete', 'cancelled') else 1


if __name__ == '__main__':
    sys.exit(main())
