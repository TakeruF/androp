# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the lab DTCP pair without SDKs, an emulator or networking."""
import io
from pathlib import Path
import ssl
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[1]/'scripts/research/honor-dfile'), *sys.path]):
    from dtcp_trial import Channel, LabControl
    from guest_trial import check_aborted, check_receipt, guest_folder, NAME, SIZES
    from trial import digest, fixture
    from honor_dtcp import DTCPError, OfferedFile, Sender
    from honor_dtcp_files import receive_batch, send_batch


def offer():
    pair = LabControl()
    pair.offer(Sender([OfferedFile(NAME, 13)], authenticated=True, user_approved=True))
    return pair


@unittest.skipUnless(getattr(ssl, 'HAS_PSK', False), 'Python TLS-PSK support required')
class HonorLabSession(unittest.TestCase):
    def test_bad_keys_rejected_on_each_control_channel(self):
        for channel in (b'DTCP:Cmd', b'DTCP:Data'):
            with self.subTest(channel=channel), self.assertRaises(ssl.SSLError):
                Channel(channel, b'a' * 32, b'b' * 32)

    def test_no_transfer_before_consent_or_on_insufficient_storage(self):
        for approved, available, status in ((False, 13, 'rejected'), (True, 12, 'no_space')):
            pair = offer()
            with self.assertRaises(DTCPError):
                _ = pair.server_key
            pair.decide(user_approved=approved, available_bytes=available)
            self.assertEqual((pair.tx.state, pair.rx.state), (status, status))
            with self.assertRaises(DTCPError):
                _ = pair.server_key
            with self.assertRaises(DTCPError):
                _ = pair.tx.hmtp_port

    def test_fresh_attempts_use_independent_keys_and_negotiated_port(self):
        keys = set()
        for port in (53442, 63127, 65535):
            pair = offer()
            pair.decide(user_approved=True, available_bytes=13)
            server_key = pair.server_key
            selected, client_key = pair.client_params(pair.rx.hmtp_started(port=port))
            self.assertEqual(port, selected)
            self.assertEqual(client_key, server_key)
            self.assertEqual(len(client_key), 16)
            keys.add(client_key)
            pair.tx.hmtp_started()
            pair.deliver(pair.tx.files_sent())
            self.assertEqual(pair.rx.state, 'peer_finished')
            pair.rx.files_verified([OfferedFile(NAME, 13)])
            self.assertEqual(pair.rx.state, 'complete')
        self.assertEqual(len(keys), 3)

    def test_late_finish_after_native_receipt_cannot_publish(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            pair = offer()
            pair.decide(user_approved=True, available_bytes=13)
            with receive_batch(pair.rx, dest) as incoming:
                pair.client_params(incoming.server_started(port=53442))
                pair.tx.hmtp_started()
                (incoming.root/NAME).write_bytes(b'anDropFixture')
                incoming.server_finished(success=True)
                late = pair.tx.files_sent()
                pair.rx.abort()
                with self.assertRaises(DTCPError):
                    pair.deliver(late)
                check_aborted(pair, incoming, dest, None, None)
            self.assertEqual(list(dest.iterdir()), [])

    def test_early_receiver_notification_does_not_complete_sender(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/NAME
            source.write_bytes(b'anDropFixture')
            pair = LabControl()
            with send_batch([source], authenticated=True, user_approved=True) as outgoing:
                pair.offer(outgoing.session)
                pair.decide(user_approved=True, available_bytes=13)
                pair.client_params(pair.rx.hmtp_started(port=53442))
                paths, names = outgoing.client_started()
                self.assertEqual(names, [NAME])
                self.assertEqual(Path(paths[0]).read_bytes(), b'anDropFixture')
                pair.rx.files_verified([OfferedFile(NAME, 13)])
                self.assertEqual((pair.rx.state, pair.tx.state), ('verified', 'sending'))
                with self.assertRaises(DTCPError):
                    outgoing.client_finished(success=False)
                pair.rx.abort()
                self.assertEqual((pair.rx.state, pair.tx.state), ('failed', 'failed'))
            self.assertFalse(Path(paths[0]).exists())

    def test_android_receipt_requires_stopped_writer_and_matching_content(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/NAME
            source.write_bytes(b'anDropFixture')
            for closed in (True, False):
                pair = LabControl()
                server = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b'closed\n' if closed else b''))
                server.wait.return_value = 0
                guest = Mock(return_value='wrong-digest')
                with send_batch([source], authenticated=True, user_approved=True) as outgoing:
                    pair.offer(outgoing.session)
                    pair.decide(user_approved=True, available_bytes=13)
                    pair.client_params(pair.rx.hmtp_started(port=53442))
                    outgoing.client_started()
                    with self.assertRaisesRegex(RuntimeError, 'staged digest' if closed else 'missing DFile event'):
                        check_receipt(pair, None, outgoing, server, source, None, guest,
                                      guest_folder('receive', None), 'receive', None)
                    self.assertEqual(server.stdin.getvalue(), b'D' if closed else b'')
                    self.assertNotEqual(pair.rx.state, 'complete')


class HonorIsolatedTargets(unittest.TestCase):
    def test_size_sweep_changes_length_only_and_isolates_results(self):
        hashes = {
            8: 'f60732db77cf7c1c9860b47beacbd3ef24207d89c72ff96de522ce99a5b88369',
            16: '0c2015504768a1cad25c8b4256ff4762e35a64a6ddb2c8111aa1acfe701fbdb9',
            20: '29ba78b78365943642c331b4a5dd05e163255cdbe8c44b1e63d537f8d2072973',
            24: '3d1440224045f4da904319210762912948b510f8b93dcfcf5d78bdb89ddaa8ed',
            32: '07e0211c292b90ee93c9870391b63358090c6aafd034bbf9170b7d436ef3bfd0',
        }
        self.assertEqual(list(SIZES.values()), list(hashes))
        targets = set()
        with tempfile.TemporaryDirectory() as folder:
            for role, size in SIZES.items():
                targets.add(guest_folder(role, 'delay'))
                source = fixture(Path(folder), large=True, size_mib=size)
                self.assertEqual(source.stat().st_size, size << 20)
                self.assertEqual(digest(source), hashes[size])
                with source.open('rb') as stream:
                    for offset in (0, (8 << 20) - 256, (size << 20) - 256):
                        stream.seek(offset)
                        self.assertEqual(stream.read(256), offset.to_bytes(4, 'big') + bytes(range(4, 256)))
            self.assertEqual(len(targets), len(SIZES))
            for invalid in (0, -1, True, 9, 16.0, '8', 101):
                with self.subTest(invalid=invalid), self.assertRaises(RuntimeError):
                    fixture(Path(folder), large=True, size_mib=invalid)
            with self.assertRaises(RuntimeError):
                fixture(Path(folder), size_mib=8)

    def test_separate_private_destinations(self):
        for role in ('send', 'receive'):
            self.assertNotEqual(guest_folder(role, None), guest_folder(role, 'no_finish'))
            large = role + '-large'
            self.assertNotEqual(guest_folder(large, 'delay'), guest_folder(large, 'cut'))
        with self.assertRaises(RuntimeError):
            guest_folder('../invalid', None)
