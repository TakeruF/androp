# SPDX-License-Identifier: GPL-3.0-only
"""Two authenticated in-memory DTCP endpoints for synthetic lab transfers only."""
import hashlib
import io
import secrets
import ssl

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from trial import require
from honor_dtcp import DTCPError, Receiver


def fixture_key(seed, purpose, size):
    # Independent keys for three parts of this lab run. No bytes or algorithm
    # here are claimed to model device provisioning or a proprietary key API.
    return HKDF(hashes.SHA256(), size, salt=None, info=b'anDrop lab only/' + purpose).derive(seed)


class Channel:
    """One mutually authenticated, in-memory TLS 1.3 stream, tiny records only."""

    def __init__(self, label, client_seed, server_seed):
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        client.minimum_version = server.minimum_version = ssl.TLSVersion.TLSv1_3
        client_key = fixture_key(client_seed, label, 32)
        server_key = fixture_key(server_seed, label, 32)
        client.set_psk_client_callback(lambda hint: ('fixture', client_key))
        server.set_psk_server_callback(lambda peer: server_key if peer == 'fixture' else b'')
        incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.client = client.wrap_bio(incoming, outgoing, server_hostname='fixture.invalid')
        self.server = server.wrap_bio(outgoing, incoming, server_side=True)
        pending = [self.client, self.server]
        for _ in range(8):
            for endpoint in pending.copy():
                try:
                    endpoint.do_handshake()
                except ssl.SSLWantReadError:
                    continue
                pending.remove(endpoint)
            if not pending:
                return
        raise RuntimeError('incomplete TLS fixture handshake')

    @staticmethod
    def _deliver(writer, reader, data):
        require(0 < len(data) < 16384 and writer.write(data) == len(data), 'TLS fixture write')
        result = reader.read(len(data))
        require(len(result) == len(data), 'TLS fixture read')
        return result

    def to_sender(self, data):
        return self._deliver(self.server, self.client, data)

    def to_receiver(self, data):
        return self._deliver(self.client, self.server, data)


class LabControl:
    """One DTCP exchange. Both control endpoints run in the Mac test harness."""

    def __init__(self):
        self.seed = secrets.token_bytes(32)
        self.cmd = Channel(b'DTCP:Cmd', self.seed, self.seed)
        self.data = Channel(b'DTCP:Data', self.seed, self.seed)
        self.rx = Receiver(authenticated=True)

    def offer(self, sender):
        self.tx = sender
        rx, cmd, data = self.rx, self.cmd, self.data
        version = sender.command(cmd.to_sender(rx.start()))
        receive_id = rx.command(cmd.to_receiver(version))
        send_id = cmd.to_sender(receive_id)
        sender.command(send_id)
        profile = rx.bind_data(io.BytesIO(data.to_receiver(sender.bind_data())))
        offer = sender.send_preview(io.BytesIO(data.to_sender(profile)))
        received = data.to_receiver(offer)
        sender.command(cmd.to_sender(rx.receive_preview(io.BytesIO(received))))
        require(rx.preview == sender.preview, 'incorrect preview')
        self.server_info = b'DFile/' + receive_id + hashlib.sha256(received).digest()
        self.client_info = b'DFile/' + send_id + hashlib.sha256(offer).digest()

    def decide(self, *, user_approved, available_bytes):
        if user_approved is False:
            consent = self.rx.reject()
        else:
            consent = self.rx.accept(user_approved=user_approved, available_bytes=available_bytes,
                                     hmtp_available=True)
        request = self.tx.command(self.cmd.to_sender(consent))
        self.rx.command(self.cmd.to_receiver(request))

    @property
    def server_key(self):
        if self.rx.state != 'starting_hmtp':
            raise DTCPError('No approved server request')
        return fixture_key(self.seed, self.server_info, 16)

    def client_params(self, confirmation):
        # The sender only learns its loopback destination from the authenticated
        # control stream. No test key is carried by a DTCP command.
        for line in self.cmd.to_sender(confirmation).splitlines(keepends=True):
            self.tx.command(line)
        return self.tx.hmtp_port, fixture_key(self.seed, self.client_info, 16)

    def deliver(self, finish):
        self.rx.command(self.cmd.to_receiver(finish))
