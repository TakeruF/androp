# SPDX-License-Identifier: GPL-3.0-only
"""Local, synthetic DTCP session test. This does not provide Nearby authentication."""
from contextlib import ExitStack
import hashlib
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / 'Sources'))
from dtcp_preview import OfferedFile
from huawei_dtcp import receive_session, send_session
from received_files import quarantine_value


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    files = (OfferedFile('資料📄.pdf', 100 << 20),)
    with tempfile.TemporaryDirectory(prefix='dtcp-', dir='/tmp') as directory, ExitStack() as stack:
        root = Path(directory)
        target = root/'received'
        target.mkdir()
        source = root/'original'
        # Unique blocks catch missing, duplicated or reordered bytes.
        with source.open('xb') as f:
            for n in range(100):
                f.write(hashlib.shake_256(n.to_bytes(4, 'big')).digest(1 << 20))
        def listen(name):
            server = stack.enter_context(socket.socket(socket.AF_UNIX))
            server.settimeout(20)
            server.bind(str(root/name))
            server.listen(1)
            return server
        def accept(server):
            sock = stack.enter_context(server.accept()[0])
            sock.settimeout(10)
            return stack.enter_context(sock.makefile('rwb'))
        ctrl, incoming = listen('cmd'), listen('return')
        process = subprocess.Popen(['java', '-Dfile.encoding=UTF-8', HERE/'NearbyPeer.java'], cwd=root)
        try:
            cmd = accept(ctrl)
            def send_data(session):
                if session != b'-24':
                    raise ValueError('Missing Cmd session ID')
                sock = stack.enter_context(socket.socket(socket.AF_UNIX))
                sock.settimeout(10)
                sock.connect(str(root/'data'))
                return stack.enter_context(sock.makefile('rwb'))
            # The private test directory binds the two channels to this peer.
            # No public listener uses this assumption.
            with source.open('rb') as f:
                if not send_session(cmd, send_data, [f], files, authenticated=True,
                                    user_approved=True, local_version=400):
                    raise ValueError('Synthetic send refused')
            # Use a fresh pair for the return leg. No extra control messages.
            reply = accept(ctrl)
            def receive_data(session):
                if str(int(session)).encode() != session:
                    raise ValueError('Unexpected session ID')
                return accept(incoming)
            saved = receive_session(reply, receive_data, target, authenticated=True, local_version=400,
                                    approve=lambda p: p.files == files)
            if process.wait(timeout=5) or len(saved) != 1:
                raise ValueError('Missing transfer completion')
            final = target/files[0].name
            expected = digest(source)
            if (not quarantine_value(final) or saved[0]['sha256'] != expected
                    or digest(root/'copy.bin') != expected or digest(final) != expected):
                raise ValueError('File verification failed')
            print('DTCP 400/700 local round trip passed (stream header, reused page tail)',
                  final.stat().st_size, expected)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


if __name__ == '__main__':
    main()
