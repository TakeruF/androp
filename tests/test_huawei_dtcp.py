# SPDX-License-Identifier: GPL-3.0-only
"""Two local, pre-bound streams. No BLE, Nearby authentication or phone UI."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import hashlib
import io
from pathlib import Path
import socket
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import huawei_dtcp as dtcp
from dtcp_preview import DTCPError, OfferedFile, Reader, encode_utf
from honor_dtcp_files import receive_batch
from received_files import quarantine_value


FILES = (OfferedFile('資料📄.pdf', 13), OfferedFile('説明.txt', 7))
JAVA_HASH = '2febd17ae6a901d6b39ae3accca307dfa1035f0f8512d9a31a5159eef52bc5ef'
PAYLOADS = (b'anDropFixture', b'example', bytes(range(256)) * 8192, b'')
OFFER = FILES + (OfferedFile('blocks.bin', len(PAYLOADS[2])), OfferedFile('empty.txt', 0))
STREAM_HEADER = bytes.fromhex('0c0d 00000001 00000008 00000006 00000000')


@contextmanager
def paired_channels():
    with ExitStack() as stack:
        def pair():
            sockets = socket.socketpair()
            for s in sockets:
                stack.enter_context(s)
                s.settimeout(5)
            streams = tuple(stack.enter_context(s.makefile('rwb')) for s in sockets)
            for s in sockets:
                s.close()  # The makefile handles now own the connection.
            return streams
        cmd, peer_cmd = pair()
        data, peer_data = pair()
        yield cmd, data, peer_cmd, peer_data


def write(stream, value):
    stream.write(value)
    stream.flush()


class HuaweiDTCP(unittest.TestCase):
    def test_p40_file_share_info_hash_and_control_boundary(self):
        for version in (300, 500, 600, 700):
            body = dtcp.encode_preview(FILES, peer_version=version, envelope=False)
            self.assertEqual(hashlib.sha256(body).hexdigest(), JAVA_HASH)
            packet = struct.pack('>qi', 20, 6) + body
            self.assertEqual(dtcp.encode_preview(FILES, peer_version=version), packet)
            stream = io.BytesIO(packet + b'next')
            self.assertEqual(dtcp.read_preview(stream, peer_version=version).files, FILES)
            self.assertEqual(stream.read(), b'next')
            for invalid in (packet[:-1], struct.pack('>qi', 19, 6) + body,
                            struct.pack('>qi', 20, 8) + body,
                            packet.replace('説明.txt'.encode(), b'../bad.txt')):
                with self.assertRaises(DTCPError):
                    dtcp.read_preview(io.BytesIO(invalid), peer_version=version)

    def test_photo_count_threshold(self):
        files = (OfferedFile('夕日🌅.jpg', 4096), OfferedFile('動画.mp4', 12345))
        # Minimal SOF marker for the local size reader. The receiver skips it.
        thumbnail = bytes.fromhex('ffd8 ffc0 000b 08 0001 0001 01 01 11 00 ffd9')
        old = dtcp.encode_preview(files, peer_version=300, thumbnail=thumbnail)
        new = dtcp.encode_preview(files, peer_version=400, thumbnail=thumbnail)
        self.assertEqual(len(new) - len(old), 31)
        self.assertEqual(dtcp.encode_preview(files, local_version=300, peer_version=700,
                                             thumbnail=thumbnail), old)
        self.assertEqual(dtcp.read_preview(io.BytesIO(old), local_version=300, peer_version=700).files, files)
        for raw, ver, wrong in ((old, 300, 600), (new, 600, 300)):
            self.assertEqual(dtcp.read_preview(io.BytesIO(raw), peer_version=ver).files, files)
            with self.assertRaises(DTCPError):
                dtcp.read_preview(io.BytesIO(raw), peer_version=wrong)

    def test_transport_direction_and_denied_fallback(self):
        # Rows are senders. HwNearby 10 (500) and 11 (700) disagree in
        # one direction, so never assume that all mixed pairs use blocks.
        for sender, modes in (
            (300, ('dftp', 'blocks', 'blocks', 'blocks', 'blocks')),
            (400, ('blocks', 'blocks', 'blocks', 'blocks', 'blocks')),
            (500, ('blocks', 'blocks', 'dfile', 'blocks', 'blocks')),
            (600, ('blocks', 'blocks', None, 'dfile', 'dfile')),
            (700, ('blocks', 'blocks', None, 'dfile', 'dfile')),
        ):
            for receiver, expected in zip((300, 400, 500, 600, 700), modes):
                with self.subTest(sender=sender, receiver=receiver):
                    if expected is None:
                        with self.assertRaises(DTCPError):
                            dtcp.transport_for(sender, receiver)
                    else:
                        self.assertEqual(dtcp.transport_for(sender, receiver), expected)
                        self.assertEqual(dtcp.uses_dfile(sender, receiver), expected == 'dfile')
                    if expected != 'blocks':
                        data = io.BytesIO()
                        with self.assertRaises(DTCPError):
                            dtcp.send_blocks(data, [None, None], dtcp.Preview(20, FILES),
                                             local_version=sender, peer_version=receiver,
                                             authenticated=True, user_approved=True)
                        self.assertEqual(data.getvalue(), b'')
        for version in (0, 301, '300', 600.0, True, 999):
            with self.assertRaises(DTCPError):
                dtcp.uses_dfile(600, version)
        for greeting in (b'500', b'600', b'700', b'-01', b'3000', b'500\r', b''):
            cmd = io.BytesIO(b'Huawei.DTCP.Version:' + greeting + b'\n')
            data = io.BytesIO()
            with self.assertRaises(DTCPError):
                dtcp.send_session(cmd, data, [None]*2, FILES, authenticated=True, user_approved=True)
            self.assertEqual(data.getvalue(), b'')

    def test_header_written_even_for_empty_files(self):
        data = io.BytesIO()
        empty = dtcp.Preview(0, (OfferedFile('empty', 0),))
        dtcp.send_blocks(data, [io.BytesIO()], empty, local_version=500, peer_version=700,
                         authenticated=True, user_approved=True)
        self.assertEqual(data.getvalue(), STREAM_HEADER)

    def test_mixed_hwnearby_sender_and_receiver(self):
        for payloads in ((b'', b''), (b'anDropFixture', b'y' * 8187)):
            with self.subTest(empty=not payloads[0]), tempfile.TemporaryDirectory() as tmp, \
                    ThreadPoolExecutor(1) as pool, paired_channels() as (cmd, data, peer, source):
                offer = tuple(OfferedFile(f'{i}.txt', len(p)) for i, p in enumerate(payloads))
                inputs = [io.BytesIO(p) for p in payloads]
                result = pool.submit(dtcp.send_session, cmd, data, inputs, offer,
                                     authenticated=True, user_approved=True, local_version=500)
                saved = dtcp.receive_session(peer, source, tmp, authenticated=True,
                                             local_version=700, approve=lambda p: p.files == offer)
                self.assertTrue(result.result(6))
                self.assertCountEqual([Path(f['path']).read_bytes() for f in saved], payloads)

    def test_no_transport_or_implicit_approval(self):
        for authenticated, approved in ((False, True), (True, False), (True, 1), (1, True)):
            cmd = io.BytesIO()
            with self.assertRaises(DTCPError):
                dtcp.send_session(cmd, None, (), FILES, authenticated=authenticated, user_approved=approved)
            self.assertEqual(cmd.getvalue(), b'')
        with self.assertRaises(DTCPError):
            dtcp.receive_session(None, None, None, authenticated=False, approve=lambda _: True)

    def test_deferred_data_is_bound_to_command_session(self):
        with ThreadPoolExecutor(1) as pool, paired_channels() as (cmd, data, peer, source):
            inputs = tuple(io.BytesIO(raw) for raw in PAYLOADS[:2])
            seen = []
            def open_data(value):
                seen.append(value)
                return data
            result = pool.submit(dtcp.send_session, cmd, open_data, inputs, FILES,
                                 authenticated=True, user_approved=True)
            write(peer, b'Huawei.DTCP.Version:400\n')
            self.assertEqual(peer.readline(), b'Huawei.DTCP.Version:600\n')
            self.assertFalse(seen)
            write(peer, b'-23\n')
            self.assertEqual(Reader(source, 13).utf(), '-23')
            self.assertEqual(seen, [b'-23'])
            write(source, bytes(4))
            self.assertEqual(dtcp.read_preview(source, peer_version=400).files, FILES)
            write(peer, b'previewOK\nreject\n')
            self.assertFalse(result.result(5))
            self.assertFalse(any(f.tell() for f in inputs))

    def test_invalid_id_cannot_start_data_or_alias_cmd(self):
        for value in (b'01', b'bad', b'-23'):
            with ThreadPoolExecutor(1) as pool, paired_channels() as (cmd, _, peer, _):
                seen = []
                def bad_channel(session):
                    seen.append(session)
                    return cmd
                result = pool.submit(dtcp.send_session, cmd, bad_channel, (None, None), FILES,
                                     authenticated=True, user_approved=True)
                write(peer, b'Huawei.DTCP.Version:400\n' + value + b'\n')
                with self.assertRaises(DTCPError):
                    result.result(5)
                self.assertEqual(seen, [value] if value == b'-23' else [])

    def test_block_bounds(self):
        for n in (1, 13, 256, 8186):
            expected = b'\x0c\x0d' + struct.pack('>I', n) + b'x'*n + bytes(8186-n)
            self.assertEqual(dtcp.encode_block(b'x'*n), expected)
            self.assertEqual(dtcp.decode_block(expected, remaining=n), b'x'*n)
            with self.assertRaises(DTCPError):
                dtcp.decode_block(expected, remaining=n-1)
        for raw in (bytes(8192), expected[:-1], expected+b'\0', b'\x0c\x0d'+bytes(8190),
                    b'\x0c\x0d'+struct.pack('>I', 8187)+bytes(8186),
                    dtcp.encode_block(b'x')[:-1]+b'x'):
            with self.assertRaises(DTCPError):
                dtcp.decode_block(raw, remaining=9000)

    def test_legacy_reused_tail_is_bounded_and_only_matches_previous_page(self):
        previous = dtcp.encode_block(b'p' * 8186)
        short = dtcp.encode_block(b'x')[:7] + previous[7:]
        self.assertEqual(dtcp.decode_block(short, remaining=1, previous=previous), b'x')
        for changed in (None, previous[:-1], previous[:-1] + b'!', bytes(8192)):
            with self.assertRaises(DTCPError):
                dtcp.decode_block(short, remaining=1, previous=changed)
        with self.assertRaises(DTCPError):
            dtcp.decode_block(short, remaining=0, previous=previous)

    def test_mac_sends_only_after_confirm(self):
        for decision in (True, False):
            with ThreadPoolExecutor(1) as pool, paired_channels() as (cmd, data, peer, source):
                inputs = tuple(io.BytesIO(raw) for raw in PAYLOADS)
                result = pool.submit(dtcp.send_session, cmd, data, inputs, OFFER,
                                     authenticated=True, user_approved=True)
                write(peer, b'Huawei.DTCP.Version:300\n')
                self.assertEqual(peer.readline(), b'Huawei.DTCP.Version:600\n')
                write(peer, b'-23\n')
                self.assertEqual(Reader(source, 13).utf(), '-23')
                write(source, bytes(4))
                self.assertEqual(dtcp.read_preview(source, peer_version=300).files, OFFER)
                self.assertFalse(any(f.tell() for f in inputs))
                write(peer, b'previewOK\nKeepAlive\n')
                self.assertEqual(peer.readline(), b'KeepAliveACK\n')
                if decision:
                    write(peer, b'confirm\n')
                    self.assertEqual(source.read(18), STREAM_HEADER)
                    for raw in PAYLOADS:
                        for i in range(0, len(raw), 8186):
                            part = raw[i:i+8186]
                            prefix = struct.pack('>BBI', 12, 13, len(part))
                            self.assertEqual(source.read(8192), (prefix+part).ljust(8192, b'\0'))
                    write(peer, b'finish\n')
                    self.assertEqual(peer.readline(), b'finishOK\n')
                else:
                    write(peer, b'reject\n')
                    self.assertEqual(peer.readline(), b'rejectOK\n')
                    self.assertFalse(any(f.tell() for f in inputs))
                self.assertIs(result.result(6), decision)

    def test_mac_receives_or_discards_batch_transactionally(self):
        for case in ('success', 'reject', 'bad_id', 'overflow', 'disconnect', 'bad_finish',
                     'missing_header', 'bad_header', 'bad_tail', 'short_header'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp, \
                    ThreadPoolExecutor(1) as pool, paired_channels() as (cmd, data, peer, source):
                folder = Path(tmp)
                collision = folder/OFFER[0].name
                collision.write_bytes(b'original')
                reviews = []
                def approve(preview):
                    reviews.append(preview.files)
                    return case != 'reject'
                result = pool.submit(dtcp.receive_session, cmd, data, folder, authenticated=True, approve=approve)
                self.assertEqual(peer.readline(), b'Huawei.DTCP.Version:600\n')
                write(peer, b'Huawei.DTCP.Version:500\n')
                sid = peer.readline().strip().decode()
                write(source, encode_utf('bad' if case == 'bad_id' else sid))
                if case != 'bad_id':
                    self.assertEqual(source.read(4), bytes(4))
                    write(source, dtcp.encode_preview(OFFER, peer_version=500))
                    self.assertEqual(peer.readline(), b'previewOK\n')
                    if case == 'reject':
                        self.assertEqual(peer.readline(), b'reject\n')
                        write(peer, b'rejectOK\n')
                    else:
                        self.assertEqual(peer.readline(), b'confirm\n')
                        if case == 'missing_header':
                            write(source, dtcp.encode_block(PAYLOADS[0]))
                        elif case == 'bad_header':
                            write(source, STREAM_HEADER[:-1] + b'\x01')
                        elif case == 'short_header':
                            write(source, STREAM_HEADER[:-1])
                            source.close()
                        else:
                            write(source, STREAM_HEADER)
                        if case == 'overflow':
                            write(source, dtcp.encode_block(b'x'*14))
                        elif case == 'bad_tail':
                            write(source, dtcp.encode_block(PAYLOADS[0])[:-1] + b'!')
                        elif case == 'disconnect':
                            write(source, dtcp.encode_block(PAYLOADS[0])[:700])
                            source.close()
                        elif case in ('success', 'bad_finish'):
                            page = bytearray(8192)
                            for raw in PAYLOADS:
                                for i in range(0, len(raw), 8186):
                                    chunk = raw[i:i+8186]
                                    page[:6 + len(chunk)] = struct.pack('>BBI', 12, 13, len(chunk)) + chunk
                                    write(source, page)
                            self.assertEqual(peer.readline(), b'finish\n')
                            self.assertFalse((folder/OFFER[1].name).exists())
                            write(peer, b'finishOK\n' if case == 'success' else b'confirm\n')
                if case == 'success':
                    saved = result.result(6)
                    self.assertEqual(len(saved), len(OFFER))
                    self.assertCountEqual([f['sha256'] for f in saved], [hashlib.sha256(b).hexdigest() for b in PAYLOADS])
                    for record in saved:
                        target = Path(record['path'])
                        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), record['sha256'])
                        self.assertTrue(quarantine_value(target))
                else:
                    if case == 'reject':
                        self.assertEqual(result.result(6), [])
                    else:
                        with self.assertRaises(DTCPError):
                            result.result(6)
                    self.assertEqual(list(folder.iterdir()), [collision])
                self.assertEqual(collision.read_bytes(), b'original')
                self.assertEqual(reviews, [] if case == 'bad_id' else [OFFER])


class HuaweiHMTP(unittest.TestCase):
    """Drive the authenticated command state machines without a native socket."""

    def offered(self, sending=700, receiving=700):
        sender = dtcp.Sender(FILES, authenticated=True, user_approved=True, local_version=sending)
        receiver = dtcp.Receiver(authenticated=True, local_version=receiving)
        hello = receiver.start()
        self.assertEqual(hello, f'Huawei.DTCP.Version:{receiving}\n'.encode())
        reply = sender.command(hello)
        self.assertEqual(reply, f'Huawei.DTCP.Version:{sending}\n'.encode())
        sid = receiver.command(reply)
        self.assertEqual(sender.command(sid), b'')
        self.assertEqual(receiver.bind_data(io.BytesIO(sender.bind_data())), bytes(4))
        raw = sender.send_preview(io.BytesIO(struct.pack('>i', 3) + b'pic'))
        self.assertEqual(raw, dtcp.encode_preview(FILES, local_version=sending, peer_version=receiving))
        ack = receiver.receive_preview(io.BytesIO(raw))
        self.assertEqual(ack, b'previewOK\n')
        self.assertEqual(sender.command(ack), b'')
        self.assertEqual(receiver.preview.files, FILES)
        return sender, receiver

    def confirmed(self, sending=700, receiving=700):
        sender, receiver = self.offered(sending, receiving)
        confirm = receiver.accept(user_approved=True, available_bytes=20, hmtp_available=True)
        self.assertEqual(confirm, b'confirm\n')
        request = sender.command(confirm)
        self.assertEqual(request, b'dfileCreateSocketServerReq\n')
        self.assertEqual(receiver.command(request), b'')
        return sender, receiver

    def active(self, sending=700, receiving=700):
        sender, receiver = self.confirmed(sending, receiving)
        with self.assertRaises(DTCPError):
            _ = sender.hmtp_port
        ack = receiver.hmtp_started()
        self.assertEqual(ack, b'DfileStartServerOk\n')
        self.assertEqual(sender.command(ack), b'')
        self.assertEqual(sender.hmtp_port, 63127)
        sender.hmtp_started()
        return sender, receiver

    def test_dfile_version_pairs_and_both_completion_orders(self):
        for left, right in ((500, 500), (600, 600), (600, 700), (700, 600), (700, 700), (901, 901)):
            for first in ('peer', 'local'):
                with self.subTest(sender=left, receiver=right, first=first):
                    sender, receiver = self.active(left, right)
                    if left == 500:
                        self.assertEqual(receiver.progress(50), b'')
                    else:
                        for percent in (1, 45, 99):
                            notification = receiver.progress(percent)
                            self.assertEqual(notification, f'DfilePercent#{percent}\n'.encode())
                            self.assertEqual(sender.command(notification), b'')
                            self.assertEqual(sender.progress, percent)
                            self.assertEqual(receiver.progress(percent), b'')
                        self.assertEqual(receiver.progress(100), b'')
                    self.assertEqual((sender.state, receiver.state), ('sending', 'receiving'))
                    done = sender.files_sent()
                    self.assertEqual(done, b'DfileFinishOk\n')
                    if first == 'peer':
                        receiver.command(done)
                        self.assertEqual(receiver.state, 'peer_finished')
                        receiver.files_verified(FILES)
                    else:
                        receiver.files_verified(FILES)
                        self.assertEqual(receiver.state, 'verified')
                        receiver.command(done)
                    self.assertEqual((sender.state, receiver.state), ('sent', 'complete'))

    def test_901_plain_pc_preview_and_rejection(self):
        # Independently serialized by a JDK 17 DataOutputStream, including
        # the 12-byte envelope and the supplementary character in FILES.
        offer = dtcp.encode_preview(FILES, local_version=901, peer_version=901)
        self.assertEqual(hashlib.sha256(offer).hexdigest(),
                         '82449c2e2ba0a40cc46cf031ad2a927f3ed1ce490484e873fcdda0f0b09e0b0f')
        # A synthetic DataOutputStream layout. 4.2 uses the same modified
        # UTF fields, total, type 6, file preview kind 2 and two counts.
        raw = (struct.pack('>qii', 13, 6, 2)
               + b'\x00\x06anDrop\x00\x08FileInfo\x00\x11{content:content}'
               + b'\x00\x06source\x00\x05x.pdf' + struct.pack('>qii', 13, 1, 1)
               + b'\x00\x05x.pdf\x00\x00\x00\x05x.pdf' + struct.pack('>q', 13)
               + b'\x00\x0fapplication/pdf')
        files = (OfferedFile('x.pdf', 13),)
        self.assertEqual(dtcp.encode_preview(files, local_version=901, peer_version=901), raw)
        self.assertEqual(dtcp.read_preview(io.BytesIO(raw), local_version=901, peer_version=901).files,
                         files)
        for bad in (raw[:-1], struct.pack('>q', 12) + raw[8:], raw.replace(b'x.pdf', b'../xx')):
            with self.assertRaises(DTCPError):
                dtcp.read_preview(io.BytesIO(bad), local_version=901, peer_version=901)
        sender, receiver = self.offered(901, 901)
        with self.assertRaises(DTCPError):
            receiver.accept(user_approved=False, available_bytes=20, hmtp_available=True)
        with self.assertRaises(DTCPError):
            receiver.accept(user_approved=True, available_bytes=20, hmtp_available=False)
        self.assertEqual(sender.command(receiver.reject()), b'rejectOK\n')
        receiver.command(b'rejectOK\n')
        self.assertEqual((sender.state, receiver.state), ('rejected', 'rejected'))

    def test_901_media_counts_and_session_binding(self):
        files = (OfferedFile('写真📷.jpg', 42), OfferedFile('動画.mp4', 300))
        thumb = bytes.fromhex('ffd8 ffc0 000b 08 0001 0001 01 01 11 00 ffd9')
        sender = dtcp.Sender(files, authenticated=True, user_approved=True, thumbnail=thumb,
                             local_version=901)
        self.assertEqual(sender.command(b'Huawei.DTCP.Version:901\n'), b'Huawei.DTCP.Version:901\n')
        sender.command(b'-23\n')
        self.assertEqual(sender.bind_data(), b'\x00\x03-23')
        raw = sender.send_preview(io.BytesIO(bytes(4)))
        counts = struct.pack('>iBiiBiiBii', 27, 1, 4, 1, 2, 4, 1, 3, 4, 0)
        self.assertIn(thumb + counts, raw)
        self.assertEqual(dtcp.read_preview(io.BytesIO(raw), local_version=901, peer_version=901).files,
                         files)
        with self.assertRaises(DTCPError):
            dtcp.read_preview(io.BytesIO(raw.replace(counts, counts[:-1] + b'\x01')),
                              local_version=901, peer_version=901)
        receiver = dtcp.Receiver(authenticated=True, local_version=901)
        receiver.command(receiver.start())
        with self.assertRaises(DTCPError):
            receiver.bind_data(io.BytesIO(encode_utf('wrong')))
        self.assertEqual(receiver.state, 'failed')

    def test_901_is_opt_in_and_never_opens_a_block_stream(self):
        self.assertEqual(dtcp.LOCAL_VERSION, 600)
        self.assertEqual(dtcp.Receiver(authenticated=True).start(), b'Huawei.DTCP.Version:700\n')
        self.assertEqual(dtcp.transport_for(901, 901), 'dfile')
        for version in (300, 400, 401, 500, 600, 700, 900, 902):
            for left, right in ((version, 901), (901, version)):
                with self.subTest(sender=left, receiver=right), self.assertRaises(DTCPError):
                    dtcp.transport_for(left, right)
                with self.assertRaises(DTCPError):
                    dtcp.encode_preview(FILES, local_version=left, peer_version=right)
        with self.assertRaises(DTCPError):
            dtcp.Receiver(authenticated=False, local_version=901)
        with self.assertRaises(DTCPError):
            dtcp.Sender(FILES, authenticated=True, user_approved=False, local_version=901)
        cmd = io.BytesIO()
        with self.assertRaises(DTCPError):
            dtcp.receive_session(cmd, None, None, authenticated=True, approve=lambda _: True,
                                 local_version=901)
        self.assertEqual(cmd.getvalue(), b'')

    def test_901_rejects_unmodeled_negotiation_and_closes(self):
        for suffix in (b'700', b'401', b'901:sendBytesData', b'901:sendBytesData:spNotSpportFa',
                       b'901:other', b'901\nconfirm', b'0901'):
            sender = dtcp.Sender(FILES, authenticated=True, user_approved=True, local_version=901)
            receiver = dtcp.Receiver(authenticated=True, local_version=901)
            receiver.start()
            for session in (sender, receiver):
                with self.subTest(version=suffix), self.assertRaises(DTCPError):
                    session.command(b'Huawei.DTCP.Version:' + suffix + b'\n')
                self.assertEqual(session.state, 'failed')
        for line in (b'checkCapability#1#2#3#4\n', b'KeepConnect\n', b'SendPreviewRest\n',
                     b'dfileCreateSocketServerPortReq\n', b'DfileBatchFinishOk\n'):
            _, receiver = self.offered(901, 901)
            receiver.accept(user_approved=True, available_bytes=20, hmtp_available=True)
            with self.subTest(line=line), self.assertRaises(DTCPError):
                receiver.command(line)
            self.assertEqual(receiver.state, 'failed')
        for line in (b'Negotiate#63128\n', b'commonCmd#dfilePort:63128\n'):
            sender, receiver = self.confirmed(901, 901)
            with self.assertRaises(DTCPError):
                sender.command(line)
            with self.assertRaises(DTCPError):
                receiver.hmtp_started(port=63128)
            self.assertEqual((sender.state, receiver.state), ('failed', 'failed'))
        sender, receiver = self.active(901, 901)
        self.assertEqual(sender.command(receiver.progress(99)), b'')
        with self.assertRaises(DTCPError):
            sender.command(b'DfilePercent#100\n')
        with self.assertRaises(DTCPError):
            receiver.files_verified(FILES[:-1])
        self.assertEqual((sender.state, receiver.state), ('failed', 'failed'))

    def test_verified_hmtp_batch_stays_private_until_peer_finish(self):
        sender, receiver = self.confirmed()
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory)
            with receive_batch(receiver, dest) as batch:
                sender.command(batch.server_started())
                sender.hmtp_started()
                hashes = {}
                for item, payload in zip(FILES, PAYLOADS):
                    name = batch.rename_file(item.name)
                    (batch.root / name).write_bytes(payload)
                    hashes[name] = hashlib.sha256(payload).hexdigest()
                batch.server_finished(success=True)
                with self.assertRaises(DTCPError):
                    batch.publish(trusted_sha256=hashes)
                self.assertFalse(any((dest / item.name).exists() for item in FILES))
                receiver.command(sender.files_sent())
                saved = batch.publish(trusted_sha256=hashes)
            self.assertEqual(receiver.state, 'complete')
            self.assertEqual(len(saved), len(FILES))
            for item, payload in zip(FILES, PAYLOADS):
                self.assertEqual((dest / item.name).read_bytes(), payload)
                self.assertTrue(quarantine_value(dest / item.name))

    def test_no_dfile_for_mixed_500_or_unsupported_version(self):
        for left, right in ((500, 700), (700, 500), (500, 600), (600, 500)):
            sender = dtcp.Sender(FILES, authenticated=True, user_approved=True, local_version=left)
            receiver = dtcp.Receiver(authenticated=True, local_version=right)
            with self.assertRaises(DTCPError):
                sender.command(receiver.start())
            with self.assertRaises(DTCPError):
                receiver.command(f'Huawei.DTCP.Version:{left}\n'.encode())
            self.assertEqual((sender.state, receiver.state), ('failed', 'failed'))
        for local in (300, 400, 700.0, '700', 800):
            with self.assertRaises(DTCPError):
                dtcp.Receiver(authenticated=True, local_version=local)
        for invalid in (b'400\n', b'0700\n', b'700', b'700\r\n', b'700:usbAbilityName:x\n',
                        b'700\nconfirm\n', b'900\n'):
            sender = dtcp.Sender(FILES, authenticated=True, user_approved=True)
            with self.assertRaises(DTCPError):
                sender.command(b'Huawei.DTCP.Version:' + invalid)
            self.assertEqual(sender.state, 'failed')

    def test_500_never_requests_dfile_for_an_empty_batch(self):
        empty = (OfferedFile('empty', 0),)
        with self.assertRaises(DTCPError):
            dtcp.Sender(empty, local_version=500, authenticated=True, user_approved=True)
        receiver = dtcp.Receiver(authenticated=True, local_version=500)
        session = receiver.command(receiver.start())
        receiver.bind_data(io.BytesIO(encode_utf(session[:-1].decode())))
        with self.assertRaises(DTCPError):
            receiver.receive_preview(io.BytesIO(dtcp.encode_preview(empty, peer_version=500)))
        self.assertEqual(receiver.state, 'failed')

    def test_only_explicit_approval_and_a_working_native_service(self):
        with self.assertRaises(DTCPError):
            dtcp.Receiver(authenticated=1)
        with self.assertRaises(DTCPError):
            dtcp.Sender(FILES, authenticated=True, user_approved=1)
        sender, receiver = self.offered()
        for approved, ready in ((False, True), (True, False)):
            with self.assertRaises(DTCPError):
                receiver.accept(user_approved=approved, available_bytes=20, hmtp_available=ready)
        receiver.command(sender.command(receiver.reject()))
        self.assertEqual((sender.state, receiver.state), ('rejected', 'rejected'))
        sender, receiver = self.offered()
        denied = receiver.accept(user_approved=True, available_bytes=19, hmtp_available=True)
        self.assertEqual(denied, b'notEnoughSpace\n')
        receiver.command(sender.command(denied))
        self.assertEqual((sender.state, receiver.state), ('no_space', 'no_space'))
        sender, receiver = self.active()
        receiver.command(sender.command(receiver.cancel()))
        self.assertEqual((sender.state, receiver.state), ('cancelled', 'cancelled'))
        with self.assertRaises(DTCPError):
            sender.files_sent()

    def test_no_dynamic_port_or_unverified_completion(self):
        sender, receiver = self.confirmed()
        with self.assertRaises(DTCPError):
            sender.command(b'commonCmd#dfilePort:63128\n')
        with self.assertRaises(DTCPError):
            receiver.hmtp_started(port=63128)
        self.assertEqual((sender.state, receiver.state), ('failed', 'failed'))
        sender, receiver = self.active()
        receiver.command(sender.files_sent())
        with self.assertRaises(DTCPError):
            receiver.files_verified(FILES[:-1])
        self.assertEqual(receiver.state, 'failed')
        for invalid in (b'DfileBatchFinishOk\n', b'finish\n', b'SendPreviewRest\n'):
            _, receiver = self.active()
            with self.assertRaises(DTCPError):
                receiver.command(invalid)
            self.assertEqual(receiver.state, 'failed')

    def test_progress_is_not_an_ack(self):
        for value in (b'0\n', b'01\n', b'-1\n', b'100\n', b'50', b'50\nconfirm\n', b'32\n'):
            sender, receiver = self.active()
            sender.command(receiver.progress(40))
            with self.assertRaises(DTCPError):
                sender.command(b'DfilePercent#' + value)
            self.assertEqual(sender.state, 'failed')
        sender, _ = self.confirmed()
        with self.assertRaises(DTCPError):
            sender.command(b'DfilePercent#99\n')
        sender, _ = self.active(500, 500)
        with self.assertRaises(DTCPError):
            sender.command(b'DfilePercent#50\n')


class HMTPStreams(unittest.TestCase):
    def test_901_bound_channels_only_start_after_approval_and_report_local_failure(self):
        from types import SimpleNamespace
        for mode in ('ok', 'refused', 'space', 'wrong_files', 'failed'):
            with self.subTest(mode=mode), ThreadPoolExecutor(1) as pool, paired_channels() as channels:
                cmd, data, peer, source = channels
                events = []

                def approve(preview):
                    self.assertEqual(preview.files, FILES)
                    events.append('approve')
                    return mode != 'refused'

                @contextmanager
                def listen(port, preview):
                    self.assertEqual((port, preview.files), (63127, FILES))
                    events.append('listen')
                    yield SimpleNamespace(port=port, verified_files=lambda: () if mode == 'wrong_files' else FILES)
                    events.append('closed')

                def transfer(port, preview):
                    self.assertEqual((port, preview.files), (63127, FILES))
                    events.append('transfer')
                    return mode != 'failed'

                def send():
                    with cmd:
                        return dtcp.send_901(cmd, data, FILES, authenticated=True,
                                             user_approved=True, transfer=transfer)

                pending = pool.submit(send)

                def receive():
                    return dtcp.receive_901(peer, source, authenticated=True, approve=approve,
                                            available_bytes=19 if mode == 'space' else 20, listen=listen)
                if mode in ('wrong_files', 'failed'):
                    with self.assertRaises(DTCPError):
                        receive()
                    if mode == 'failed':
                        with self.assertRaises(DTCPError):
                            pending.result(6)
                    else:
                        self.assertTrue(pending.result(6))
                    self.assertNotIn('closed', events)
                elif mode == 'ok':
                    self.assertEqual(receive().files, FILES)
                    self.assertTrue(pending.result(6))
                    self.assertEqual(events, ['approve', 'listen', 'transfer', 'closed'])
                else:
                    self.assertIsNone(receive())
                    self.assertFalse(pending.result(6))
                    self.assertEqual(events, ['approve'])

    def test_901_does_not_start_without_bound_channels_and_consent(self):
        for verified, consent, same in ((True, True, True), (False, True, False), (True, 1, False)):
            cmd = io.BytesIO()
            data = cmd if same else io.BytesIO()
            with self.assertRaises(DTCPError):
                dtcp.send_901(cmd, data, FILES, authenticated=verified, user_approved=consent,
                              transfer=lambda *_: self.fail('unexpected transfer'))
            self.assertEqual(cmd.getvalue(), b'')
            if verified is False or same:
                with self.assertRaises(DTCPError):
                    dtcp.receive_901(cmd, data, authenticated=verified, approve=lambda _: True,
                                     available_bytes=100, listen=lambda *_: self.fail('unexpected listener'))
                self.assertEqual(cmd.getvalue(), b'')
