# SPDX-License-Identifier: GPL-3.0-only
"""Offline 901 single-video preview, assembled independently from the model."""
import io
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import huawei_dtcp as dtcp

VIDEO = (dtcp.OfferedFile('clip.mp4', 12),)
THUMB = bytes.fromhex('ffd8 ffc0 000b 08 0001 0001 01 01 11 00 ffd9')


def utf(value):
    raw = value.encode('ascii')
    return struct.pack('>H', len(raw)) + raw


def native_video_fixture():
    # DataOutputStream fields from MediaPreviewInfo and FileShareInfoItem.
    fields = ('anDrop', 'ImageInfo', '{content:content}', 'source', 'clip.mp4')
    counts = b''.join(struct.pack('>Bii', tag, 4, n) for tag, n in ((1, 0), (2, 1), (3, 0)))
    item = utf('clip.mp4') + utf('') + utf('clip.mp4') + struct.pack('>q', 12) + utf('video/mp4')
    return (struct.pack('>qii', 12, 6, 1) + b''.join(map(utf, fields))
            + struct.pack('>qii', 12, 1, len(THUMB)) + THUMB
            + struct.pack('>i', 27) + counts + struct.pack('>i', 1) + item)


class HuaweiVideoPreview(unittest.TestCase):
    def test_native_video_preview_in_both_directions(self):
        packet = native_video_fixture()
        self.assertEqual(dtcp.encode_preview(VIDEO, local_version=901, peer_version=901,
                                             thumbnail=THUMB), packet)
        stream = io.BytesIO(packet + b'next')
        self.assertEqual(dtcp.read_preview(stream, local_version=901, peer_version=901).files, VIDEO)
        self.assertEqual(stream.read(), b'next')

        sender = dtcp.Sender(VIDEO, authenticated=True, user_approved=True,
                             local_version=901, thumbnail=THUMB)
        receiver = dtcp.Receiver(authenticated=True, local_version=901)
        sid = receiver.command(sender.command(receiver.start()))
        sender.command(sid)
        profile = receiver.bind_data(io.BytesIO(sender.bind_data()))
        self.assertEqual(sender.send_preview(io.BytesIO(profile)), packet)
        self.assertEqual(receiver.receive_preview(io.BytesIO(packet)), b'previewOK\n')
        sender.command(b'previewOK\n')
        self.assertEqual(receiver.preview.files, VIDEO)
        with self.assertRaises(dtcp.DTCPError):
            receiver.accept(user_approved=False, available_bytes=12, hmtp_available=True)
        request = sender.command(receiver.accept(user_approved=True, available_bytes=12, hmtp_available=True))
        self.assertEqual(request, b'dfileCreateSocketServerReq\n')
        receiver.command(request)
        sender.command(receiver.hmtp_started())
        sender.hmtp_started()
        receiver.files_verified(VIDEO)
        receiver.command(sender.files_sent())
        self.assertEqual(receiver.state, 'complete')

    def test_send_901_passes_video_thumbnail_to_offer(self):
        class Stream:
            def __init__(self, incoming):
                self.incoming = io.BytesIO(incoming)
                self.writes = []
            def read(self, count):
                return self.incoming.read(count)
            def readline(self, count):
                return self.incoming.readline(count)
            def write(self, value):
                self.writes.append(value)
                return len(value)
            def flush(self):
                pass

        cmd = Stream(b'Huawei.DTCP.Version:901\n123\npreviewOK\nconfirm\nDfileStartServerOk\n')
        data = Stream(bytes(4))
        calls = []
        def transfer(port, preview):
            calls.append((port, preview.files))
            return True
        self.assertTrue(dtcp.send_901(cmd, data, VIDEO, authenticated=True, user_approved=True,
                                      thumbnail=THUMB, transfer=transfer))
        self.assertEqual(data.writes[-1], native_video_fixture())
        self.assertEqual(calls, [(dtcp.DEFAULT_HMTP_PORT, VIDEO)])
        self.assertEqual(cmd.writes[-1], b'DfileFinishOk\n')

    def test_sender_encodes_once_and_preserves_existing_offers(self):
        with patch.object(dtcp, 'encode_file_share', wraps=dtcp.encode_file_share) as encode:
            with patch.object(dtcp.honor_dtcp, 'encode_file_share', wraps=dtcp.encode_file_share) as honor:
                sender = dtcp.Sender(VIDEO, authenticated=True, user_approved=True,
                                     local_version=901, thumbnail=THUMB)
        self.assertEqual(sender._offer, native_video_fixture())
        encode.assert_called_once()
        honor.assert_not_called()

        for files, thumbnail in ((VIDEO, None), (VIDEO, THUMB),
                                 ((dtcp.OfferedFile('photo.jpg', 12),), THUMB),
                                 (VIDEO + (dtcp.OfferedFile('other.mp4', 2),), THUMB)):
            expected = dtcp.honor_dtcp.encode_preview(files, thumbnail=thumbnail)
            for version in (500, 600, 700, 901):
                if version == 901 and files == VIDEO and thumbnail is not None:
                    continue
                with self.subTest(version=version, files=len(files), thumbnail=thumbnail is not None):
                    self.assertEqual(dtcp.encode_preview(files, local_version=version, peer_version=version,
                                                         thumbnail=thumbnail), expected)
                    sender = dtcp.Sender(files, authenticated=True, user_approved=True,
                                         local_version=version, thumbnail=thumbnail)
                    self.assertEqual(sender._offer, expected)
        self.assertEqual(dtcp.honor_dtcp.Sender(VIDEO, authenticated=True, user_approved=True,
                                                thumbnail=THUMB)._offer, dtcp.honor_dtcp.encode_preview(VIDEO))

    def test_fallback_limits_and_legacy(self):
        for version in (700, 901):
            raw = dtcp.encode_preview(VIDEO, local_version=version, peer_version=version)
            self.assertEqual(struct.unpack_from('>i', raw, 12)[0], 2)
        raw = dtcp.encode_preview(VIDEO, local_version=700, peer_version=700, thumbnail=THUMB)
        self.assertEqual(struct.unpack_from('>i', raw, 12)[0], 2)
        for thumbnail in (b'bad', THUMB + bytes(32768)):
            with self.assertRaises(dtcp.DTCPError):
                dtcp.Sender(VIDEO, authenticated=True, user_approved=True,
                            local_version=901, thumbnail=thumbnail)
        with self.assertRaises(dtcp.DTCPError):
            dtcp.Sender(VIDEO, authenticated=True, user_approved=False,
                        local_version=901, thumbnail=THUMB)
        with self.assertRaises(dtcp.DTCPError):
            dtcp.read_preview(io.BytesIO(native_video_fixture()[:-1]), local_version=901, peer_version=901)


if __name__ == '__main__':
    unittest.main()
