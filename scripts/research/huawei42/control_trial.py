# SPDX-License-Identifier: GPL-3.0-only
"""Test a post-authentication control exchange using mutually authenticated
local TLS as a test harness. No Huawei credentials, device, or vendor SDK.
The test TCP listener checks ordering and port selection only.
"""
import contextlib
import datetime
import errno
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import socket
import ssl
import struct
import sys
import tempfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from reference.service_msg import reference

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'Sources'))
import huawei_onehop as wire

LOCAL = '127.0.0.1'


def contexts(directory):
    """Pin two ephemeral test identities to each other for this process only."""
    contexts = [ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)]
    for i, label in enumerate(('client.test', 'server.test')):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, label)])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=1))
                .not_valid_after(now + datetime.timedelta(minutes=5))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(label)]), critical=False)
                .sign(key, hashes.SHA256()))
        pem = cert.public_bytes(serialization.Encoding.PEM)
        file = directory / label
        file.write_bytes(pem + key.private_bytes(serialization.Encoding.PEM,
                                                 serialization.PrivateFormat.PKCS8,
                                                 serialization.NoEncryption()))
        contexts[i].load_cert_chain(file)
        contexts[i].verify_mode = ssl.CERT_REQUIRED
        contexts[1-i].load_verify_locations(cadata=pem.decode())
    return contexts


def read_exact(stream, length):
    buf = bytearray()
    while len(buf) < length:
        block = stream.recv(length - len(buf))
        if not block:
            raise EOFError('incomplete local message')
        buf.extend(block)
    return bytes(buf)


class Trial:
    local = remote = LOCAL

    def __init__(self, stack, channel, codec, sender, recipient):
        self.stack, self.channel, self.codec = stack, channel, codec
        self.sender, self.recipient = sender, recipient

    @property
    def authenticated(self):
        return self.channel.context.verify_mode == ssl.CERT_REQUIRED and bool(self.channel.getpeercert())

    def send_control(self, receiver, payload):
        control = wire.Control(receiver, payload.decode())
        raw = control.post(self.sender, LOCAL, b'lab')
        fields = dict(module=wire.SHARE, deviceId=self.sender, messageHex=control.encode().hex())
        body = raw.split(b'\x8bservice_msg\xff', 1)[1]
        if self.codec.encode(fields) != body or self.codec.decode(body) != fields:
            raise ValueError('pinned C codec mismatch')
        self.channel.sendall(struct.pack('!H', len(raw)) + raw)

    def receive_control(self, receiver):
        length, = struct.unpack('!H', read_exact(self.channel, 2))
        if not 1 <= length <= wire.MAX_FRAME + 64:
            raise ValueError('unexpected trial record size')
        raw = read_exact(self.channel, length)
        prefix = b'lab\x39127.0.0.1\x8bservice_msg\xff'
        if raw[:2] != b'\x43\x02' or raw[4:4+len(prefix)] != prefix:
            raise ValueError('unexpected service header')
        frame = raw[4+len(prefix):]
        route = wire.Receiver(10)
        route.observe(LOCAL, wire.route_id(LOCAL, self.recipient), 0)
        code, ack = route.receive(LOCAL, LOCAL, raw[:7], frame, 1)
        if (code not in ('huawei_onehop_start', 'huawei_onehop_reply')
                or ack != b'\x63\x41' + raw[2:7]):
            raise ValueError('incorrect delivery result')
        module, device, message = wire.decode_frame(frame)
        control = wire.Control.decode(message)
        if (module, device, control.receiver, control.iv) != (wire.SHARE, self.recipient, receiver, None):
            raise ValueError('unexpected control')
        return control.payload.encode()

    def start_listening(self, local):
        self.listener = self.stack.enter_context(socket.socket())
        self.listener.settimeout(3)
        for port in range(63300, 63428):
            try:
                self.listener.bind((local, port))
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
            else:
                self.listener.listen(1)
                return self.listener.getsockname()[1]
        raise RuntimeError('all local test ports in use')

    def connect_dmsg(self, remote, port):
        # TCP reachability only. Actual DMsg1 runs in the separate Android guest.
        if remote != LOCAL:
            raise ValueError('non-local trial')
        return self.stack.enter_context(socket.create_connection((remote, port), timeout=3))


@contextlib.contextmanager
def peers(provider=Trial):
    with contextlib.ExitStack() as stack:
        codec = stack.enter_context(reference())
        with tempfile.TemporaryDirectory() as tmp:
            client_ctx, server_ctx = contexts(Path(tmp))
        left, right = socket.socketpair()
        for sock in left, right:
            stack.enter_context(sock)
            sock.settimeout(5)
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(server_ctx.wrap_socket, right, server_side=True)
            client = stack.enter_context(client_ctx.wrap_socket(left, server_hostname='server.test'))
            server = stack.enter_context(pending.result(timeout=6))
        yield (provider(stack, client, codec, 'client.test', 'server.test'),
               provider(stack, server, codec, 'server.test', 'client.test'))


def main():
    with peers() as (outgoing, incoming):
        tx, rx = wire.Negotiation(outgoing), wire.Negotiation(incoming)
        tx.request()
        rx.accept()
        connection = tx.connect()
        with incoming.listener.accept()[0] as received:
            if received.getpeername() != connection.getsockname():
                raise RuntimeError('different local connection')
        print('PASS two verified TLS test peers, 2 C frames, 2 receipts, listener before reply, loopback connect')


if __name__ == '__main__':
    main()
