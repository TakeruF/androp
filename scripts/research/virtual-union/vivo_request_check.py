# SPDX-License-Identifier: GPL-3.0-only
"""Pass a synthetic anDrop request into the offline X300 decoder, never the UI."""
import base64
import json
import re
import time


PACKAGE = 'local.androp.wlan'
SUITE = 'com.vivo.pcsuite.SERVICE'
PEER = '02aabbccddee'


def _controls(frame):
    # This is an ADB argument. Never pass a real user's name, account, token,
    # phone address, or other runtime data to the guest.
    if not isinstance(frame, bytes) or not 14 < len(frame) <= 2048:
        raise ValueError('Expected a bounded test frame')
    prefix = b'PAY_LOAD_1'
    if frame[:10] != prefix or int.from_bytes(frame[10:14], 'big') != len(frame) - 14:
        raise ValueError('Unexpected test frame header')

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError('Duplicate fixture fields')
        return dict(pairs)

    body = json.loads(frame[14:].decode('utf-8'), object_pairs_hook=unique)
    expected = dict(bytes=[0], deviceName='anDrop', channel=0, id=87654321, open_Id='',
                    service_id=SUITE, target_id=PEER, account='', type=1, extra_info='{}')
    if json.dumps(body, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError('Expected only the fixed manual request fixture')

    def variant(**changes):
        blob = json.dumps({**body, **changes}, separators=(',', ':')).encode('ascii')
        return prefix + len(blob).to_bytes(4, 'big') + blob

    return {
        'truncated': frame[:-1],
        'wrong service': variant(service_id='com.vivo.share.CONNECT_PC'),
        'reply instead of request': variant(bytes=[3]),
        'different sender': variant(target_id='02aabbccddef'),
    }


def _decode(guest, frame):
    if guest('shell', 'pm', 'clear', PACKAGE) != 'Success':
        raise RuntimeError('Cannot start a fresh decoder')
    guest('shell', 'am', 'start', '-W', '-n', PACKAGE + '/local.androp.codec.WlanProbe',
          '--es', 'choice', 'decode', '--es', 'fixture', base64.urlsafe_b64encode(frame).decode('ascii'))
    for _ in range(12):
        value = guest('exec-out', 'run-as', PACKAGE, 'cat', 'files/state', allow_error=True)
        if re.fullmatch(r'failed_[a-zA-Z0-9_]{1,56}', value):
            raise RuntimeError('X300 decoder: ' + value)
        if re.fullmatch('[a-zA-Z0-9_]{1,64}', value):
            return value
        time.sleep(.4)
    raise RuntimeError('No result from the X300 decoder')


def verify(guest, frame):
    """Called only after oem.py has checked the offline guest and pinned APKs."""
    controls = _controls(frame)
    if guest('shell', 'cmd', 'connectivity', 'airplane-mode') != 'enabled':
        raise RuntimeError('Require offline guest')
    if _decode(guest, frame) != 'request_decoded_no_session':
        raise RuntimeError('X300 request decoder did not match the anDrop frame')
    for case, test in controls.items():
        if _decode(guest, test) != 'request_rejected_no_session':
            raise RuntimeError('Unexpected X300 fixture result: ' + case)
    print('ConnBase 3111: anDrop PC request decoded, PC Suite service matched, '
          '4 controls distinguished; no service dispatch or session', flush=True)
