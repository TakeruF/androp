# SPDX-License-Identifier: GPL-3.0-only
"""Check the pinned MiShare receiver with private fixtures in the isolated guest."""
import base64
import json
import os
from pathlib import Path
import sys
from mi_exchange import BatchReceipt, ITEMS, Peer, batch, transaction

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'Sources'))
try:
    from trial_samples import samples
    from xiaomi_mta_formats import offer_fields
finally:
    sys.path.pop(0)

APP = 'local.androp.codec'
# Each digit presents a tagged file, s reports successful storage, e reports
# a failed write, c presents the same Complete request. Positions start at 1.
# Expected callbacks and receipts describe this exact APK, not a sender policy.
CASES = {
    '0s1s2ccsc': (['offer', 'save0', 'save1', 'save2', 'done8', 'end0'], [8]),
    '0s1s2scc': (['offer', 'save0', 'save1', 'save2', 'done7', 'end0'], [7]),
    'c0s1s2sc': (['offer', 'save0', 'save1', 'save2', 'done8', 'end0'], [8]),
    '0s0s1sc': (['offer', 'save0', 'save0', 'save1'], []),
    '0s1sc2sc': (['offer', 'save0', 'save1', 'save2', 'done7', 'end0', 'done8', 'end0'], [7, 8]),
    '2s0s1sc': (['offer', 'save2', 'save0', 'save1', 'done7', 'end0'], [7]),
    '0s0s1sc2sc': (['offer', 'save0', 'save0', 'save1', 'save2', 'done9', 'end0', 'done10', 'end0'], [9, 10]),
    '0s1s2ce': (['offer', 'save0', 'save1', 'progress2', 'end-2009'], []),
}


# Drive the upper-level OneHop manager. w = another request ID,
# r = release the held transport completion callbacks. The final list
# names *all* events after which the stock manager reported a closed state.
SESSION_CASES = {
    '0s1sc2sc': (['offer', 'save0', 'save1', 'save2', 'done7'], [7], [7, 8]),
    '0s0s1sc2sc': (['offer', 'save0', 'save0', 'save1', 'save2', 'done9'], [9], [9, 10]),
    '0s1s2scc': (['offer', 'save0', 'save1', 'save2', 'done7'], [7], [7, 8]),
    '0s1s2swc': (['offer', 'save0', 'save1', 'save2', 'done8'], [8], [8]),
    '0s1sc2scrc': (['offer', 'save0', 'save1', 'save2', 'done7', 'done8'], [7, 8], [9, 10]),
}


def check(events, result, *, managed=False):
    if managed:
        expected, positions, closed = SESSION_CASES[events]
    else:
        expected, positions = CASES[events]
    tx = transaction(45)
    frames = [[0, base64.b64encode(tx.accept).decode('ascii')]]
    frames.extend([step, base64.b64encode(tx.done).decode('ascii')] for step in positions)
    trace = {'events': events, 'callbacks': expected, 'frames': frames}
    if managed:
        trace['closed'] = closed
    if result != trace:
        raise RuntimeError('MiShare receiver callbacks or wire mismatch')
    # Validate the raw OEM trace first. Forward at most one successful
    # completion per transaction, even if the peer repeats its response.
    receipt = BatchReceipt(tx, Peer.PHONE)
    return [step for step, wire in result['frames'][1:]
            if receipt.consume(Peer.PHONE, base64.b64decode(wire, validate=True))]


FORMATS = {
    'pdf': ['application/pdf'],
    'photo': ['image/jpeg'],
    'private': ['image/jpeg'],
    'images': ['image/jpeg', 'image/png'],
    'pngfirst': ['image/png', 'image/jpeg'],
    'mixed': ['image/jpeg', 'application/pdf'],
    'reverse': ['application/pdf', 'image/jpeg'],
}


def format_samples(kind):
    """Match file order in the pinned test app. Only synthetic input is allowed."""
    files = samples({'private': 'photo', 'reverse': 'mixed', 'pngfirst': 'images'}.get(kind, kind))
    return files[::-1] if kind in ('reverse', 'pngfirst') else files


def format_fixture(kind):
    files = format_samples(kind)
    items = [(tag, name, data) for tag, (name, data) in zip(ITEMS, files)]
    tx = transaction(45)
    frame = tx.typed_offer(items, previews=kind != 'private')
    return frame, tuple(data for _, _, data in items)


def check_format(kind, result, older):
    tx = transaction(45)
    mimes = FORMATS[kind]
    # Also compare with the independent native Union offer. The Lyra
    # opt-out case has no effect on the stock sender's PNG generation.
    union = offer_fields([(name, len(data)) for name, data in format_samples(kind)])
    union['png'] = [320, 208] if all(m.startswith('image/') for m in mimes) else [0, 0]
    count = len(mimes)
    events = '0sc' if count == 1 else '0s1sc'
    expected = {
        'events': events,
        'callbacks': ['offer', *['save' + str(i) for i in range(count)], 'done' + str(len(events)), 'end0'],
        'frames': [[0, base64.b64encode(tx.accept).decode()], [len(events), base64.b64encode(tx.done).decode()]],
        'format': {'kind': kind, 'codecs': ['v2.d', 'w2.d', 'P1.d'] if older else ['P1.d'],
                   'mimes': mimes, 'union': union,
                   'images': [[i, 256, 166] for i, mime in enumerate(mimes)
                              if kind != 'private' and mime.startswith('image/')]},
    }
    if result != expected:
        raise RuntimeError('MiShare metadata, preview or receipt mismatch: ' + kind)


def verify_formats(guest, codec):
    older = os.environ.get('MI_VERSIONS') == '1'
    for kind in FORMATS:
        frame, files = format_fixture(kind)
        events = '0sc' if len(files) == 1 else '0s1sc'
        def arg(data):
            return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')
        status = codec('MiPacket', '--es', 'phase', 'receive', '--es', 'events', events,
                       '--es', 'format', kind, '--es', 'older', str(int(older)),
                       '--es', 'payload', '.'.join(map(arg, files)), '--es', 'frame', arg(frame))
        print('MiShare format', kind, len(frame), status, flush=True)
        if status != 'mi_receiver':
            raise RuntimeError('MiShare format receiver unavailable')
        result = json.loads(guest('exec-out', 'run-as', APP, 'cat', 'files/mi-receive'))
        check_format(kind, result, older)
        print('MiShare format verified', result['format'], flush=True)


def verify(guest, codec):
    if os.environ.get('MI_FORMATS') == '1':
        verify_formats(guest, codec)
    payload = '.'.join(base64.urlsafe_b64encode(data).decode('ascii').rstrip('=') for _, data in batch())
    if os.environ.get('MI_SESSION') == '1':
        for events in SESSION_CASES:
            status = codec('MiPacket', '--es', 'phase', 'receive', '--es', 'manager', 'onehop',
                           '--es', 'events', events, '--es', 'payload', payload)
            if status != 'mi_receiver':
                raise RuntimeError('MiShare session unavailable: ' + events + ' ' + status)
            result = json.loads(guest('exec-out', 'run-as', APP, 'cat', 'files/mi-receive'))
            print('MiShare OneHop', events, 'ACK positions', [f[0] for f in result['frames'][1:]],
                  'closed', result['closed'], 'callbacks', result['callbacks'], flush=True)
            if check(events, result, managed=True) != SESSION_CASES[events][1][:1]:
                raise RuntimeError('MiShare session count or timing')
    for events in CASES:
        status = codec('MiPacket', '--es', 'phase', 'receive', '--es', 'events', events, '--es', 'payload', payload)
        print('MiShare receiver', events, status, flush=True)
        if status != 'mi_receiver':
            raise RuntimeError('MiShare receiver unavailable')
        result = json.loads(guest('exec-out', 'run-as', APP, 'cat', 'files/mi-receive'))
        completed = check(events, result)
        if completed != CASES[events][1][:1]:
            raise RuntimeError('MiShare completion count or timing')
        print('MiShare receiver: ACK positions', CASES[events][1], 'completed', completed, flush=True)
    guest('shell', 'run-as', APP, 'rm', '-f', 'files/mi-receive')
    if any(name.startswith('mi-inbound-') or name == 'mi-receive'
           for name in guest('exec-out', 'run-as', APP, 'ls', '-1', 'files').splitlines()):
        raise RuntimeError('MiShare leftover result or inbound file')
