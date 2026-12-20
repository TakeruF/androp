# SPDX-License-Identifier: GPL-3.0-only
"""Offline lab handoff. Test-only TLS-PSK credentials, never HONOR credentials.

The two channels live entirely in memory. The DFile workers are the same
signed-library, loopback-only fixtures as honor-dfile/trial.py. Only DTCP
version 700 and the DFile API are candidates for device interoperability.
"""
from pathlib import Path
import secrets
import ssl
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent / 'honor-dfile'))
from trial import build, digest, expect, fixture, require, worker
from dtcp_trial import Channel, LabControl
from honor_dtcp import DEFAULT_HMTP_PORT
from honor_dtcp_files import receive_batch, send_batch


def exchange(root, source, destination, port):
    control = LabControl()
    with send_batch([source], authenticated=True, user_approved=True) as outgoing:
        control.offer(outgoing.session)
        control.decide(user_approved=True, available_bytes=source.stat().st_size)
        with receive_batch(control.rx, destination) as incoming:
            with worker(root, 'receive', port, control.server_key, [incoming.root]) as server:
                expect(server, b'ready')
                destination_port, client_key = control.client_params(incoming.server_started(port=port))
                require(destination_port == port, 'unexpected port selection')
                local, remote = outgoing.client_started()
                with worker(root, 'send', destination_port, client_key, [local[0], remote[0]]) as client:
                    expect(server, b'list')
                    expect(client, b'sent')
                    expect(server, b'received')
                    require(client.wait(timeout=6) == 0, 'sender shutdown')
                    server.stdin.write(b'C')
                    server.stdin.flush()
                    require(server.wait(timeout=6) == 0, 'receiver shutdown')
            incoming.server_finished(success=True)
            control.deliver(outgoing.client_finished(success=True))
            saved = incoming.publish(trusted_sha256={source.name: digest(source)})
            require(control.tx.state == 'sent' and control.rx.state == 'complete' and len(saved) == 1
                    and digest(destination/source.name) == digest(source), 'file verification')


def run(root):
    for label in (b'DTCP:Cmd', b'DTCP:Data'):
        try:
            Channel(label, secrets.token_bytes(32), secrets.token_bytes(32))
        except ssl.SSLError:
            continue
        raise RuntimeError('incorrect peer accepted')
    print('mismatched test peers rejected on both channels', flush=True)
    build(root)
    for port, large in ((DEFAULT_HMTP_PORT, False), (53442, False), (53442, True)):
        source = fixture(root, large=large)
        size = source.stat().st_size
        dest = root / f'{port}-{size}'
        dest.mkdir()
        exchange(root, source, dest, port)
        print('DTCP lab, DFile port', port, 'verified', size, 'bytes', flush=True)


if __name__ == '__main__':
    if len(sys.argv) != 1 or sys.platform != 'darwin' or not getattr(ssl, 'HAS_PSK', False):
        raise SystemExit('Requires a local Apple Silicon test Mac and TLS-PSK support. No arguments.')
    with tempfile.TemporaryDirectory(prefix='androp-dfile.', dir='/private/tmp') as folder:
        tempfile.tempdir = folder
        run(Path(folder))
