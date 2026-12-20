# SPDX-License-Identifier: GPL-3.0-only
"""Replay HBN DTCP control after authentication using memory streams."""
import io
import unittest
from unittest.mock import Mock

from huawei_dtcp import DTCPError, OfferedFile, read_preview, send_901


VERSION = b'Huawei.DTCP.Version:901\n'
ABILITIES = b'checkCapability#1#2#3#4\n'
OFFER_RECEIVED = b'previewOK\n'
CONFIRM = b'confirm\n'
PORT = b'Negotiate#49179\n'
READY = b'DfileStartServerOk\n'
FILES = (OfferedFile('fixture.txt', 13),)


class Stream:
    def __init__(self, incoming):
        self.incoming = io.BytesIO(incoming)
        self.outgoing = io.BytesIO()

    def __getattr__(self, name):
        return getattr(self.incoming, name)

    def write(self, data):
        return self.outgoing.write(data)


class HbnSend(unittest.TestCase):
    def drive(self, commands, *, authenticated=True, user_approved=True, transferred=True):
        self.cmd = Stream(VERSION + b'-23\n' + commands)
        self.data = Stream(bytes(4))
        self.transfer = Mock(return_value=transferred)
        return send_901(self.cmd, self.data, FILES, authenticated=authenticated,
                        user_approved=user_approved, transfer=self.transfer, coap_dfile_tcp=True)

    def test_uses_only_the_file_port_announced_after_approval_and_confirmed_ready(self):
        self.assertTrue(self.drive(ABILITIES + OFFER_RECEIVED + CONFIRM + PORT + READY))
        (port, preview), _ = self.transfer.call_args
        self.transfer.assert_called_once()
        self.assertEqual((port, preview.files), (49179, FILES))
        self.assertEqual(self.cmd.outgoing.getvalue(), VERSION + b'checkCapability#1#3\n'
                         b'dfileCreateSocketServerPortReq\nDfileFinishOk\n')
        sent = io.BytesIO(self.data.outgoing.getvalue())
        self.assertEqual(sent.read(5), b'\x00\x03-23')
        self.assertEqual(read_preview(sent, local_version=901, peer_version=901).files, FILES)

    def test_default_sender_cannot_consume_a_negotiated_port(self):
        transfer = Mock(return_value=True)
        for port_reply in (None, PORT):
            with self.subTest(port_reply=port_reply):
                cmd = Stream(VERSION + b'-23\n' + OFFER_RECEIVED + CONFIRM + (port_reply or b'') + READY)
                data = Stream(bytes(4))
                if port_reply:
                    with self.assertRaisesRegex(DTCPError, 'Unsupported DTCP 901 command extension'):
                        send_901(cmd, data, FILES, authenticated=True, user_approved=True, transfer=transfer)
                    transfer.assert_not_called()
                else:
                    self.assertTrue(send_901(cmd, data, FILES, authenticated=True, user_approved=True, transfer=transfer))
                    self.assertEqual(transfer.call_args.args[0], 63127)
                    transfer.reset_mock()
                self.assertIn(b'dfileCreateSocketServerReq\n', cmd.outgoing.getvalue())

    def test_missing_or_unsupported_capabilities_stop_before_preview(self):
        for abilities in (b'', b'checkCapability#1#2#4\n', b'checkCapability#3\n',
                          b'checkCapability#1#3#3\n', b'checkCapability#1#3#9\n',
                          b'checkCapability#1#3'):
            with self.subTest(abilities=abilities):
                with self.assertRaises(DTCPError):
                    self.drive(abilities)
                self.assertEqual(self.data.outgoing.getvalue(), b'')
                self.transfer.assert_not_called()

    def test_declined_or_cancelled_offers_never_start_file_transfer(self):
        for command, acknowledgement in ((b'reject\n', b'rejectOK\n'),
                                         (b'notEnoughSpace\n', b'spaceOK\n'),
                                         (b'cancel\n', b'cancelOK\n')):
            with self.subTest(command=command):
                self.assertFalse(self.drive(ABILITIES + OFFER_RECEIVED + command))
                self.assertEqual(self.cmd.outgoing.getvalue(), VERSION + b'checkCapability#1#3\n' + acknowledgement)
                self.transfer.assert_not_called()

    def test_early_invalid_conflicting_and_unconfirmed_ports_never_reach_transfer(self):
        for commands in (PORT + OFFER_RECEIVED, OFFER_RECEIVED + PORT + CONFIRM + READY,
                         OFFER_RECEIVED + CONFIRM + READY, OFFER_RECEIVED + CONFIRM + PORT,
                         OFFER_RECEIVED + CONFIRM + READY + PORT,
                         OFFER_RECEIVED + CONFIRM + PORT + PORT + READY,
                         OFFER_RECEIVED + CONFIRM + PORT + b'Negotiate#49180\n' + READY,
                         *(OFFER_RECEIVED + CONFIRM + b'Negotiate#' + value + b'\n' + READY
                           for value in (b'0', b'443', b'65536', b'049179', b'+49179', b'49179#5'))):
            with self.subTest(commands=commands):
                with self.assertRaises(DTCPError):
                    self.drive(ABILITIES + commands)
                self.transfer.assert_not_called()

    def test_cancellation_after_port_confirmation_stops_before_server_ready(self):
        self.assertFalse(self.drive(ABILITIES + OFFER_RECEIVED + CONFIRM + PORT + b'cancel\n'))
        self.assertTrue(self.cmd.outgoing.getvalue().endswith(b'cancelOK\n'))
        self.transfer.assert_not_called()

    def test_dfile_failure_does_not_report_completion(self):
        with self.assertRaisesRegex(DTCPError, 'DFile send not complete'):
            self.drive(ABILITIES + OFFER_RECEIVED + CONFIRM + PORT + READY, transferred=False)
        self.transfer.assert_called_once()
        self.assertNotIn(b'DfileFinishOk\n', self.cmd.outgoing.getvalue())

    def test_unverified_or_unapproved_sender_writes_nothing(self):
        for verified, approved in ((False, True), (True, False), (1, True), (True, 1)):
            with self.subTest(verified=verified, approved=approved):
                with self.assertRaises(DTCPError):
                    self.drive(ABILITIES, authenticated=verified, user_approved=approved)
                self.assertEqual(self.cmd.outgoing.getvalue(), b'')
                self.assertEqual(self.data.outgoing.getvalue(), b'')
                self.transfer.assert_not_called()
