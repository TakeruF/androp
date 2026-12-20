# SPDX-License-Identifier: GPL-3.0-only
"""HBN 4.2 receiver transcript over local, already-connected streams."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import io
import socket
import struct
import unittest
from unittest.mock import Mock

from huawei_dtcp import DTCPError, OfferedFile, read_preview, send_901


VERSION = b'Huawei.DTCP.Version:901\n'
REQUEST = b'dfileCreateSocketServerPortReq\n'
READY = b'DfileStartServerOk\n'
FINISH = b'DfileFinishOk\n'
PAYLOAD = b'HBN fixture\x00\xff'
FILES = (OfferedFile('例.txt', len(PAYLOAD)),)


def write(stream, contents):
    stream.write(contents)
    stream.flush()


def pair(stack):
    sockets = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    streams = []
    for endpoint in sockets:
        stack.enter_context(endpoint)
        endpoint.settimeout(2)
        streams.append(stack.enter_context(endpoint.makefile('rwb')))
        endpoint.close()
    return streams


class Hbn42Port(unittest.TestCase):
    @contextmanager
    def sending(self, transfer, *, capabilities=b'checkCapability#1#2#3#4\n', offer=True):
        with ThreadPoolExecutor(1) as pool, ExitStack() as stack:
            cmd, peer_cmd = pair(stack)
            data, peer_data = pair(stack)

            def run():
                with cmd, data:
                    return send_901(cmd, data, FILES, authenticated=True, user_approved=True,
                                    transfer=transfer, coap_dfile_tcp=True)

            pending = pool.submit(run)
            write(peer_cmd, VERSION)
            self.assertEqual(peer_cmd.readline(), VERSION)
            write(peer_cmd, b'-271\n')
            self.assertEqual(peer_cmd.readline(), b'checkCapability#1#3\n')
            write(peer_cmd, capabilities)
            if offer:
                self.assertEqual(peer_data.read(6), b'\x00\x04-271')
                write(peer_data, bytes(4))
                header = peer_data.read(12)
                self.assertEqual(header, struct.pack('>qi', len(PAYLOAD), 6))
                preview = read_preview(peer_data, local_version=901, peer_version=901, envelope=False)
                self.assertEqual(preview.files, FILES)
            yield peer_cmd, peer_data, pending

    def test_ready_after_dynamic_port_releases_fixture_bytes(self):
        # These values are command fixtures. The payload stream has no IP port.
        for port in (1024, 53017, 65535):
            with self.subTest(port=port), ExitStack() as stack:
                source, destination = pair(stack)
                decision = []

                def transfer(received_port, preview):
                    self.assertEqual(decision, ['confirm', 'ready'])
                    self.assertEqual((received_port, preview.files), (port, FILES))
                    write(source, PAYLOAD)
                    return True

                with self.sending(transfer) as (cmd, _, future):
                    decision.append('confirm')
                    write(cmd, b'previewOK\nconfirm\n')
                    self.assertEqual(cmd.readline(), REQUEST)
                    write(cmd, f'Negotiate#{port}\n'.encode('ascii'))
                    decision.append('ready')
                    write(cmd, READY)
                    self.assertEqual(destination.read(len(PAYLOAD)), PAYLOAD)
                    self.assertEqual(cmd.readline(), FINISH)
                    self.assertTrue(future.result(3))

    def test_refusal_full_storage_and_cancellation_do_not_move_fixture(self):
        cases = (
            (b'reject\n', b'rejectOK\n', b''),
            (b'notEnoughSpace\n', b'spaceOK\n', b''),
            (b'cancel\n', b'cancelOK\n', b''),
            (b'confirm\n', b'cancelOK\n', b'cancel\n'),
            (b'confirm\n', b'cancelOK\n', b'Negotiate#53018\ncancel\n'),
        )
        for decision, ack, after_request in cases:
            with self.subTest(decision=decision, after_request=after_request):
                transfer = Mock()
                with self.sending(transfer) as (cmd, _, future):
                    write(cmd, b'previewOK\n' + decision)
                    if after_request:
                        self.assertEqual(cmd.readline(), REQUEST)
                        write(cmd, after_request)
                    self.assertEqual(cmd.readline(), ack)
                    self.assertFalse(future.result(3))
                    self.assertEqual(cmd.readline(), b'')
                transfer.assert_not_called()

    def test_invalid_unsolicited_and_duplicate_ports_stop(self):
        cases = (
            (b'Negotiate#53019\n', False),
            (READY, True),
            (b'Negotiate#1023\n' + READY, True),
            (b'Negotiate#65536\n' + READY, True),
            (b'Negotiate#053019\n' + READY, True),
            (b'Negotiate#53019#53020\n' + READY, True),
            (b'Negotiate#53019\nNegotiate#53020\n' + READY, True),
        )
        for reply, confirmed in cases:
            with self.subTest(reply=reply):
                transfer = Mock()
                with self.sending(transfer) as (cmd, _, future):
                    write(cmd, b'previewOK\n')
                    if confirmed:
                        write(cmd, b'confirm\n')
                        self.assertEqual(cmd.readline(), REQUEST)
                    write(cmd, reply)
                    with self.assertRaises(DTCPError):
                        future.result(3)
                    self.assertEqual(cmd.readline(), b'')
                transfer.assert_not_called()

    def test_disconnect_after_port_before_ready_stops(self):
        transfer = Mock()
        with self.sending(transfer) as (cmd, _, future):
            write(cmd, b'previewOK\nconfirm\n')
            self.assertEqual(cmd.readline(), REQUEST)
            write(cmd, b'Negotiate#53019\n')
            cmd.close()
            with self.assertRaises(DTCPError):
                future.result(3)
        transfer.assert_not_called()

    def test_capability_gate_stops_before_data_binding(self):
        for capabilities in (b'checkCapability#1#2#4\n', b'checkCapability#1#3#3\n'):
            with self.subTest(capabilities=capabilities):
                transfer = Mock()
                with self.sending(transfer, capabilities=capabilities, offer=False) as (_, data, future):
                    with self.assertRaises(DTCPError):
                        future.result(3)
                    self.assertEqual(data.read(1), b'')
                transfer.assert_not_called()

    def test_requires_authentication_and_local_approval_before_output(self):
        for authenticated, approved in ((False, True), (True, False), (1, True), (True, 1)):
            with self.subTest(authenticated=authenticated, approved=approved):
                cmd, data, transfer = io.BytesIO(), io.BytesIO(), Mock()
                with self.assertRaises(DTCPError):
                    send_901(cmd, data, FILES, authenticated=authenticated, user_approved=approved,
                             transfer=transfer, coap_dfile_tcp=True)
                self.assertEqual((cmd.getvalue(), data.getvalue()), (b'', b''))
                transfer.assert_not_called()

    def test_interrupted_file_provider_does_not_report_finish(self):
        transfer = Mock(return_value=False)
        with self.sending(transfer) as (cmd, _, future):
            write(cmd, b'previewOK\nconfirm\n')
            self.assertEqual(cmd.readline(), REQUEST)
            write(cmd, b'Negotiate#53019\n' + READY)
            with self.assertRaisesRegex(DTCPError, 'DFile send not complete'):
                future.result(3)
            self.assertEqual(cmd.readline(), b'')
            transfer.assert_called_once()
