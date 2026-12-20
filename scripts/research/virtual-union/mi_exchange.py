# SPDX-License-Identifier: GPL-3.0-only
"""13-byte and three-file transfers in both directions via the private guest test channel, not NetBus."""
import base64
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time

RESEARCH = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RESEARCH), str(RESEARCH / 'xiaomi-lyra-route')]
try:
    from xiaomi_transfer import Transfer, FilePacket, Peer
    import xiaomi_fixture as f
    from batch_fixture import batch
finally:
    del sys.path[:2]


def _driver(guest, codec, profile):
    def visit(phase, frame=None, payload=None, *, expected=None, request=None):
        args = ['--es', 'phase', phase]
        if request is not None:
            args.extend(['--es', 'request', str(request)])
        for key, data in (('frame', frame), ('payload', payload)):
            if data is not None:
                args.extend(['--es', key, base64.urlsafe_b64encode(data).decode().rstrip('=')])
        status = codec(profile, *args)
        if status != (expected or 'mi_' + phase):
            raise RuntimeError(profile + ' ' + phase + ' ' + status)

    def read(name):
        encoded = guest('exec-out', 'run-as', 'local.androp.codec', 'base64', 'files/mi-' + name)
        return base64.b64decode(''.join(encoded.split()), validate=True)

    return visit, read


def exchange(guest, codec):
    visit, read = _driver(guest, codec, 'MiExchange')
    # Only the isolated test driver grants consent for this fixed fixture.
    visit('offer', f.OFFER)
    visit('store', f.COMPLETE, f.CONTENT[:-1], expected='mi_bad_content')
    visit('store', f.COMPLETE, f.CONTENT, expected='mi_out_of_order')
    visit('offer', f.OFFER)
    if read('reply') != f.ACCEPT:
        raise RuntimeError('missing MiShare approval')
    time.sleep(.35)
    visit('store', f.COMPLETE, f.CONTENT)
    if read('saved') != f.CONTENT or read('reply') != f.DONE:
        raise RuntimeError('MiShare guest save failed')

    with tempfile.TemporaryDirectory(prefix='androp-mi-') as folder:
        with Transfer(Peer.PHONE, Path(folder)) as host:
            visit('send')
            host.control(Peer.PHONE, read('reply'))
            host.control(Peer.MAC, f.ACCEPT)
            visit('approved', f.ACCEPT)
            host.receive_file(Peer.PHONE, FilePacket(f.FILE, f.NAME, [read('body')]))
            time.sleep(.35)
            host.control(Peer.PHONE, read('reply'))
            if host.destination.read_bytes() != f.CONTENT:
                raise RuntimeError('MiShare host save failed')
            host.control(Peer.MAC, f.DONE)
            visit('receipt', f.DONE)
    print('MiShare P1.d: truncated and late attempts refused, 13 bytes saved both ways', flush=True)
    run_batch(guest, codec)


def run_batch(guest, codec, *, native=False):
    visit, read = _driver(guest, codec, 'MiPacket' if native else 'MiExchange')

    def assert_clean():
        listing = guest('exec-out', 'run-as', 'local.androp.codec', 'ls', '-1', 'files')
        if set(listing.splitlines()).intersection({'mi-reply', 'mi-batch-next', *(name for name, _ in batch())}):
            raise RuntimeError('MiExchange stale or partial batch reply')

    batch_exchange(visit, read, assert_clean)


# Only the pinned fixture names are used as paths. The JSON array passed over
# ADB is test transport. Only the FileSend control frames use the OEM codec.
ITEMS = {f'00000000-0000-4000-8000-{index:012d}': pair
         for index, pair in zip((9, 10, 8), batch(), strict=True)}


def transaction(number):
    if not 45 <= number <= 55:
        raise ValueError('out of fixture range')
    return replace(f.FOLDER, request=number,
                   job=f.FOLDER.job if number == 45 else f'00000000-0000-4000-8000-{number:012d}')


class BatchReceipt:
    """Consume completion once on one lab channel after sending Complete.

    A normal reply carries a request ID, no job ID. Never share this state
    across channels, retries or offers. Keep the raw traces for diagnostics.
    """
    def __init__(self, tx, receiver):
        self._expected = tx.done
        self._receiver = receiver
        self._finished = False

    def consume(self, origin, frame):
        if origin is not self._receiver or frame != self._expected:
            raise ValueError('wrong MiShare completion or peer')
        if self._finished:
            return False
        self._finished = True
        return True


def offer(tx):
    info = [(5, f._fields((1, name), (2, len(data)), (3, tag),
                         (4, hashlib.sha256(data).hexdigest()),
                         (5, 'application/octet-stream' if name.endswith('.zip') else 'text/plain')))
            for tag, (name, data) in ITEMS.items()]
    return tx.message(1, (2, 'Lab'), (3, tx.job), *info)


def store_files(folder, payload, frame, tx):
    if len(payload) > 2048 or frame != tx.complete:
        raise ValueError('invalid completion or payload')
    entries = json.loads(payload)
    if not isinstance(entries, list) or len(entries) != len(ITEMS):
        raise ValueError('wrong number of files')
    contents = {}
    for entry in entries:
        if not isinstance(entry, list) or len(entry) != 2 or not all(isinstance(x, str) for x in entry):
            raise ValueError('invalid file tag')
        tag, data = entry
        if tag not in ITEMS or tag in contents:
            raise ValueError('bad or repeated file id')
        contents[tag] = base64.b64decode(data, validate=True)
        if contents[tag] != ITEMS[tag][1]:
            raise ValueError('file mismatch')
    # The destination is a fresh temporary directory owned by this test.
    for tag, data in contents.items():
        destination = folder / ITEMS[tag][0]
        with destination.open('xb') as output:
            output.write(data)
        if destination.read_bytes() != data:
            raise RuntimeError('MiExchange file readback')
    return tx.done


def batch_exchange(visit, read, assert_clean):
    pairs = [(tag, base64.b64encode(data).decode()) for tag, (_, data) in ITEMS.items()]
    def start(tx):
        visit('batch_offer', offer(tx), request=tx.request)
        if read('reply') != tx.accept:
            raise RuntimeError('MiExchange batch approval')

    def send(tx, files, *, previous=None, expected=None):
        visit('batch_store', (previous or tx).complete, json.dumps(files).encode(),
              request=tx.request, expected=expected)

    # Invalidate the transaction on each rejected input. A late retry must
    # obtain a new approval. No receipt or partial file may survive.
    cases = [
        (pairs[:-1], None, 'mi_batch_count'),
        ([pairs[0], pairs[1], pairs[0]], None, 'mi_batch_duplicate'),
        ([('unknown', pairs[0][1]), *pairs[1:]], None, 'mi_batch_tag'),
        ([(pairs[0][0], pairs[1][1]), *pairs[1:]], None, 'mi_batch_content'),
        (pairs, transaction(48), 'mi_batch_frame'),
    ]
    for n, (entries, previous, status) in enumerate(cases, 45):
        tx = transaction(n)
        start(tx)
        send(tx, entries, previous=previous, expected=status)
        assert_clean()
    send(tx, pairs, expected='mi_batch_order')
    assert_clean()
    tx = transaction(50)
    start(tx)
    send(tx, pairs[1:] + pairs[:1])
    if read('reply') != tx.done:
        raise RuntimeError('MiExchange unconfirmed guest batch')

    # The AVD reopens its saved files for a distinct transaction. A stale
    # receipt must not be accepted as the reply for this new transfer.
    with tempfile.TemporaryDirectory(prefix='androp-mi-batch-') as folder:
        for n in (51, 52):
            back = transaction(n)
            visit('batch_send', request=n)
            if read('reply') != offer(back):
                raise RuntimeError('MiExchange batch offer mismatch')
            visit('batch_approved', back.accept, request=n)
            target = Path(folder) / str(n)
            target.mkdir()
            done = store_files(target, read('body'), read('reply'), back)
            if n == 51:
                visit('batch_receipt', tx.done, request=n, expected='mi_batch_frame')
                visit('batch_receipt', done, request=n, expected='mi_batch_order')
            else:
                visit('batch_receipt', done, request=n)
                visit('batch_receipt', done, request=n, expected='mi_batch_order')
    print('MiShare P1.d: 3 files / 559 B saved and reread both ways, reordered tags, '
          'missing/duplicate/unknown/corrupt/stale/late cases verified', flush=True)
