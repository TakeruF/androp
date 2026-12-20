# SPDX-License-Identifier: GPL-3.0-only
"""Two authenticated-channel *fixtures*. No authentication protocol or radio."""

from contextlib import contextmanager
import hashlib
import io
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from honor_dtcp import DTCPError, OfferedFile, Receiver, Sender, encode_preview, read_preview
from honor_dtcp_files import receive_batch, send_batch
from received_files import quarantine_value


FIXTURE = OfferedFile('anDropFixture.txt', 13)


def sender():
    return Sender((FIXTURE,), authenticated=True, user_approved=True)


def offer(tx):
    rx = Receiver(authenticated=True)
    session_id = rx.command(tx.command(rx.start()))
    if tx.command(session_id):
        raise AssertionError('Unexpected binding reply')
    profile = rx.bind_data(io.BytesIO(tx.bind_data()))
    preview = tx.send_preview(io.BytesIO(profile))
    if tx.command(rx.receive_preview(io.BytesIO(preview))):
        raise AssertionError('Unexpected preview reply')
    return rx


def approve(tx, rx):
    consent = rx.accept(user_approved=True, available_bytes=1024, hmtp_available=True)
    if rx.command(tx.command(consent)):
        raise AssertionError('Announced HMTP before successful startup')


class SenderTests(unittest.TestCase):
    def test_only_expose_bound_port_after_server_ready(self):
        for port in (49152, 53442, 63127, 65535):
            with self.subTest(port=port):
                tx = sender()
                rx = offer(tx)
                approve(tx, rx)
                commands = rx.hmtp_started(port=port)
                notice = b'' if port == 63127 else b'commonCmd#dfilePort:%d\n' % port
                self.assertEqual(commands, notice + b'DfileStartServerOk\n')
                for line in commands.splitlines(keepends=True):
                    with self.assertRaises(DTCPError):
                        _ = tx.hmtp_port
                    self.assertEqual(tx.command(line), b'')
                self.assertEqual(tx.hmtp_port, port)
                tx.hmtp_started()
                with self.assertRaises(DTCPError):
                    _ = tx.hmtp_port

    def test_invalid_or_ambiguous_port_fails_closed(self):
        for value in (b'', b'0', b'49151', b'65536', b' 53442', b'+53442', b'053442', b'53442 ',
                      b'53442#dfilePort:53443', b'53442\nDfileStartServerOk', b'53442\r',
                      b'127.0.0.1:53442', b'\xff3442', b'5_442'):
            tx = sender()
            approve(tx, offer(tx))
            with self.assertRaises(DTCPError):
                tx.command(b'commonCmd#dfilePort:' + value + b'\n')
            self.assertEqual(tx.state, 'failed')
        for invalid in (0, 49151, 65536, True, 53442.0, '53442', None):
            tx = sender()
            rx = offer(tx)
            approve(tx, rx)
            with self.assertRaises(DTCPError):
                rx.hmtp_started(port=invalid)
            self.assertEqual(rx.state, 'failed')

    def test_early_repeated_and_late_announcements_rejected(self):
        notice = b'commonCmd#dfilePort:53442\n'
        for timing in ('early', 'duplicate', 'changed', 'late', 'cancelled'):
            tx = sender()
            rx = offer(tx)
            if timing != 'early':
                approve(tx, rx)
            if timing == 'late':
                tx.command(rx.hmtp_started())
            if timing in ('duplicate', 'changed', 'cancelled'):
                tx.command(notice)
            if timing == 'cancelled':
                tx.cancel()
            with self.assertRaises(DTCPError):
                tx.command(b'commonCmd#dfilePort:53443\n' if timing == 'changed' else notice)
            with self.assertRaises(DTCPError):
                _ = tx.hmtp_port

    def test_only_approved_authenticated_sends(self):
        for auth, consent in ((False, True), (True, False), (1, 1)):
            with self.assertRaises(DTCPError):
                Sender((FIXTURE,), authenticated=auth, user_approved=consent)
            with self.assertRaises(DTCPError):
                with send_batch(['does-not-exist'], authenticated=auth, user_approved=consent):
                    self.fail('unexpected access to file')

    def test_send_fileinfo_fields_and_unicode(self):
        fields = encode_preview((FIXTURE,))
        self.assertEqual(fields[:16], struct.pack('>qii', 13, 6, 2))
        self.assertIn(b'\x00\x08FileInfo', fields)
        self.assertIn(b'\x00\x11anDropFixture.txt\x00\x00\x00\x11anDropFixture.txt', fields)
        self.assertTrue(fields.endswith(struct.pack('>qH', 13, 10) + b'text/plain'))
        for name in ('日本語.txt', '📦.zip', 'é.png'):
            files = (OfferedFile(name, 2**32 + 1),)
            self.assertEqual(read_preview(io.BytesIO(encode_preview(files))).files, files)

    def test_invalid_file_lists(self):
        for files in ((), (FIXTURE, FIXTURE), (OfferedFile('../x', 1),),
                      (OfferedFile('bad', -2),), (OfferedFile('x', 2**63),),
                      (OfferedFile('bad\ud800', 7),),
                      tuple(OfferedFile(str(i), 0) for i in range(501))):
            with self.assertRaises(DTCPError):
                encode_preview(files)

    def test_session_id_limits_and_invalid_replies(self):
        for sid in (b'2147483647', b'-2147483648', b'0'):
            tx = sender()
            tx.command(Receiver(authenticated=True).start())
            tx.command(sid + b'\n')
            self.assertEqual(tx.bind_data(), struct.pack('>H', len(sid)) + sid)
        for sid in (b' 0\n', b'1_0\n', b'1\n2\n', b'+2\n', b'00\n', b'2',
                    b'2147483648\n', b'-2147483649\n', b'\xff\n', b'\n'):
            tx = sender()
            tx.command(Receiver(authenticated=True).start())
            with self.assertRaises(DTCPError):
                tx.command(sid)
            self.assertEqual(tx.state, 'failed')

    def test_no_preview_before_receiving_profile_and_no_transfer_before_user(self):
        for image in (b'', b'\xff' * 4, struct.pack('>i', 2**31-1), b'\0\0\0\x02x'):
            tx = sender()
            tx.command(Receiver(authenticated=True).start())
            tx.command(b'1\n')
            tx.bind_data()
            with self.assertRaises(DTCPError):
                tx.send_preview(io.BytesIO(image))
            self.assertEqual(tx.state, 'failed')
        for command in (b'confirm\n', b'DfileStartServerOk\n', b'previewOK\nconfirm\n'):
            tx = sender()
            tx.command(Receiver(authenticated=True).start())
            tx.command(b'1\n')
            tx.bind_data()
            tx.send_preview(io.BytesIO(b'\0\0\0\x02xx'))
            with self.assertRaises(DTCPError):
                tx.command(command)

    def test_rejection_and_storage(self):
        for result in ('rejected', 'no_space'):
            tx = sender()
            rx = offer(tx)
            self.assertEqual(rx.preview, tx.preview)
            reply = (rx.reject() if result == 'rejected' else
                     rx.accept(user_approved=True, available_bytes=12, hmtp_available=True))
            rx.command(tx.command(reply))
            self.assertEqual((tx.state, rx.state), (result, result))
            with self.assertRaises(DTCPError):
                tx.files_sent()

    def test_cancel_in_each_direction(self):
        tx = sender()
        rx = offer(tx)
        rx.command(tx.command(rx.command(tx.cancel())))
        self.assertEqual((tx.state, rx.state), ('cancelled', 'cancelled'))
        tx = sender()
        rx = offer(tx)
        approve(tx, rx)
        rx.command(tx.command(rx.cancel()))
        self.assertEqual((tx.state, rx.state), ('cancelled', 'cancelled'))


class FileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.destination = self.root / 'out'
        self.destination.mkdir()
        self.paths = [self.root / FIXTURE.name, self.root / '転送-📦.bin']
        self.paths[0].write_bytes(b'Hello, World!')
        self.paths[1].write_bytes(bytes(range(200)))
        self.hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.paths}

    @contextmanager
    def linked(self):
        with send_batch(self.paths, authenticated=True, user_approved=True) as outgoing:
            tx = outgoing.session
            rx = offer(tx)
            self.assertEqual(rx.preview, tx.preview)
            with self.assertRaises(DTCPError):
                with receive_batch(rx, self.destination):
                    self.fail('opened files before approval')
            approve(tx, rx)
            with receive_batch(rx, self.destination) as incoming:
                self.assertEqual(tx.command(incoming.server_started()), b'')
                local, remote = outgoing.client_started()
                self.assertEqual(remote, [p.name for p in self.paths])
                # Only this loop stands in for HMTP. No real peer or native API.
                for src, name in zip(local, remote):
                    shutil.copyfile(src, incoming.root / incoming.rename_file(name))
                yield outgoing, incoming, local

    def test_end_to_end_both_completion_orders_quarantine_and_cleanup(self):
        existing = self.destination / FIXTURE.name
        existing.write_bytes(b'keep')
        for i in (1, 2):
            with self.linked() as (outgoing, incoming, local):
                if i == 1:
                    incoming.server_finished(success=True)
                msg = outgoing.client_finished(success=True)
                self.assertEqual((outgoing.session.state, msg), ('sent', b'DfileFinishOk\n'))
                if i == 2:
                    incoming.session.command(msg)
                with self.assertRaises(DTCPError):
                    incoming.publish()
                if i == 2:
                    incoming.server_finished(success=True)
                else:
                    incoming.session.command(msg)
                self.assertNotEqual(incoming.session.state, 'complete')
                saved = incoming.publish(trusted_sha256=self.hashes if i == 1 else None)
                self.assertEqual(incoming.session.state, 'complete')
                with self.assertRaises(DTCPError):
                    incoming.publish()
            self.assertFalse(incoming.root.exists())
            self.assertTrue(all(not Path(p).exists() for p in local))
            self.assertEqual(existing.read_bytes(), b'keep')
            self.assertEqual(Path(saved[0]['path']).name, f'anDropFixture ({i}).txt')
            for item, source in zip(saved, self.paths):
                path = Path(item['path'])
                self.assertEqual(item['sha256'], self.hashes[source.name])
                self.assertEqual(item['bytes'], source.stat().st_size)
                self.assertEqual(path.read_bytes(), source.read_bytes())
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertTrue(int(quarantine_value(path).split(b';')[0], 16) & 3)

    def test_no_publication_if_peer_cancelled_or_writer_failed(self):
        for reason in ('server', 'client', 'cancel', 'disconnect'):
            with self.linked() as (outgoing, incoming, _):
                if reason == 'server':
                    with self.assertRaises(DTCPError):
                        incoming.server_finished(success=False)
                if reason == 'client':
                    with self.assertRaises(DTCPError):
                        outgoing.client_finished(success=False)
                if reason == 'cancel':
                    incoming.session.command(outgoing.session.cancel())
                with self.assertRaises(DTCPError):
                    incoming.publish()
            self.assertEqual(list(self.destination.iterdir()), [])
            self.assertNotEqual(incoming.session.state, 'complete')

    def test_native_rename_callback_rejects_unknown_and_repeated_names(self):
        for name in ('../outside', '/outside', 'other.txt', FIXTURE.name):
            with self.linked() as (_, incoming, _):
                with self.assertRaises(DTCPError):
                    incoming.rename_file(name)
                self.assertEqual(incoming.session.state, 'failed')
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_modification_or_symlink_at_source(self):
        link = self.root / 'link'
        link.symlink_to(self.paths[0])
        with self.assertRaises(DTCPError):
            with send_batch([link], authenticated=True, user_approved=True):
                self.fail('followed a source symlink')
        with self.linked() as (outgoing, incoming, local):
            self.paths[0].write_bytes(b'changed')
            self.assertEqual(Path(local[0]).read_bytes(), b'Hello, World!')
            Path(local[0]).chmod(0o600)
            Path(local[0]).write_bytes(b'altered')
            with self.assertRaises(DTCPError):
                outgoing.client_finished(success=True)
            self.assertEqual(outgoing.session.state, 'failed')
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_invalid_staging_and_out_of_band_digest_mismatch(self):
        for problem in ('missing', 'too_large', 'altered', 'extra', 'link', 'hard_link', 'directory'):
            with self.subTest(problem=problem), self.linked() as (outgoing, incoming, _):
                item = incoming.root / FIXTURE.name
                item.unlink()
                if problem == 'too_large':
                    item.write_bytes(bytes(14))
                if problem == 'altered':
                    item.write_bytes(bytes(13))
                if problem == 'extra':
                    shutil.copyfile(self.paths[0], item)
                    (incoming.root / 'extra').touch()
                if problem == 'link':
                    item.symlink_to(self.paths[0])
                if problem == 'hard_link':
                    os.link(self.paths[0], item)
                if problem == 'directory':
                    item.mkdir()
                incoming.server_finished(success=True)
                incoming.session.command(outgoing.client_finished(success=True))
                with self.assertRaises(DTCPError):
                    incoming.publish(trusted_sha256=self.hashes)
                self.assertEqual(incoming.session.state, 'failed')
            self.assertEqual(list(self.destination.iterdir()), [])
            self.assertEqual(self.paths[0].read_bytes(), b'Hello, World!')

    def test_failed_mark_or_publish_rolls_back_only_our_files(self):
        existing = self.destination / FIXTURE.name
        existing.symlink_to(self.paths[0])
        link = os.link

        def fail_second(src, dst, **kwargs):
            if dst.name == self.paths[1].name:
                raise PermissionError
            return link(src, dst, **kwargs)

        for key, side_effect in (('mark_download', PermissionError), ('os.link', fail_second)):
            with self.linked() as (outgoing, incoming, _):
                incoming.server_finished(success=True)
                incoming.session.command(outgoing.client_finished(success=True))
                with patch('honor_dtcp_files.' + key, side_effect=side_effect):
                    with self.assertRaises(PermissionError):
                        incoming.publish()
                self.assertEqual(incoming.session.state, 'failed')
            self.assertEqual(list(self.destination.iterdir()), [existing])
            self.assertTrue(existing.is_symlink())


if __name__ == '__main__':
    unittest.main()
