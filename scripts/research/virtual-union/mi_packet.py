# SPDX-License-Identifier: GPL-3.0-only
"""Verify outbound native MiShare Packets inside the disconnected lab guest."""
import base64
import mi_exchange
from xiaomi_transfer import _large_stream, fixture

APP = 'local.androp.codec'


def verify(guest, codec):
    def check(phase, expected):
        status = codec('MiPacket', '--es', 'phase', phase)
        print('MiShare Packet', phase, status, flush=True)
        if status != expected:
            raise RuntimeError('MiPacket ' + phase + ' ' + status)

    def assert_clean():
        names = guest('exec-out', 'run-as', APP, 'ls', '-1', 'files').splitlines()
        if any(name.startswith('mi-packet-') or name == fixture.LARGE.filename for name in names):
            raise RuntimeError('unexpected MiPacket fixture file')

    assert_clean()
    check('boundary', 'mi_packet_sender_no_output_1s_discarded')
    assert_clean()
    # Deliver only the fixed first block over the private test channel.
    # Each subsequent block in the guest has a distinct byte offset.
    seed = base64.b64encode(next(_large_stream())).decode('ascii')
    guest('shell', '-T', 'run-as', APP, 'dd', 'of=files/mi-packet-seed', stdin=seed)
    path = 'files/' + fixture.LARGE.filename
    try:
        check('large', 'mi_packet_32_discard_100_retry_reread')
        size = guest('exec-out', 'run-as', APP, 'stat', '-c', '%s', path)
        digest = guest('exec-out', 'run-as', APP, 'sha256sum', path)
        if size != str(fixture.LARGE_SIZE) or digest.split() != [fixture.LARGE_HASH, path]:
            raise RuntimeError('MiPacket size or digest mismatch')
    finally:
        guest('shell', 'run-as', APP, 'rm', '-f', path, 'files/mi-packet-seed')
    assert_clean()
    mi_exchange.run_batch(guest, codec, native=True)
    print('MiShare Packet: outbound native bytes, file stream, file readback and discard verified', flush=True)
