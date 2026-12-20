# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic Xiaomi advertisements and fixed transfer packet replays."""

from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/research/xiaomi-lyra-route"))
try:
    import xiaomi_fixture as wire
    from xiaomi_transfer import (
        BLOCK_SIZE, DISCONNECT_AFTER, FilePacket, Peer, Transfer, TransferError, large_retry, replay,
    )
finally:
    sys.path.pop(0)


class AdvertisementTests(unittest.TestCase):
    def test_two_discovery_records_and_ten_control_frames_match_android_fixture(self):
        expected = "baddeed01b04e919396c62de1863c39f61ff953bdb97173721e346ea9a23597b"
        self.assertEqual(wire.fingerprint(), expected)
        self.assertEqual([len(frame) for frame in wire.FRAMES], [204, 6, 6, 6, 8, 8, 8, 44, 6, 12])
        java = ROOT / "scripts/research/virtual-union/codec/MiCandidate.java"
        self.assertIn(expected, java.read_text())

    def test_paired_advertisements_reach_the_passive_classifiers(self):
        pair = wire.advertisements()
        self.assertEqual(len(pair.scan_record), 30)
        self.assertEqual(wire.classify_lyra_mdns(pair.dns_response()), "txt")
        self.assertEqual(wire.classify_lyra_mdns(pair.dns_response(), detailed=True), "share_service")
        self.assertEqual(pair.compare().ble_candidate_medium, 0x20004)
        self.assertEqual(wire.advertisements(different_id=True).compare().ble_candidate_medium, 0x20000)

    def test_invalid_short_type_marker_padding_and_name(self):
        pair = wire.advertisements()
        for position in (4, 5, 6, 9, 10, 15, 16, 17, 29):
            raw = bytearray(pair.scan_record)
            raw[position] ^= 1
            with self.subTest(position=position):
                result = replace(pair, scan_record=bytes(raw)).compare()
                self.assertEqual(result.relation, "inconclusive")

    def test_incomplete_malformed_or_unrelated_app_data_does_not_combine(self):
        pair = wire.advertisements()
        for app in (b"", b"!", b"A" * 193, pair.app_data[:-1], pair.app_data[:-5] + b"AAAAA"):
            self.assertEqual(replace(pair, app_data=app).compare().relation, "inconclusive")
        for n in range(len(pair.scan_record)):
            self.assertIsNone(replace(pair, scan_record=pair.scan_record[:n]).compare().ble_candidate_medium)


def data(*chunks):
    return FilePacket(wire.FILE, wire.NAME, chunks or (wire.CONTENT,))


class FileReplayTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def offer(self, sender=Peer.MAC, *, accept=True):
        session = Transfer(sender, self.root)
        self.addCleanup(session.close)
        session.control(sender, wire.OFFER)
        if accept:
            session.control(session.receiver, wire.ACCEPT)
        return session

    def test_bidirectional_file_replay(self):
        for sender in Peer:
            self.assertEqual(replay(sender), "complete")

    def test_ack_only_after_verified_save(self):
        session = self.offer()
        session.receive_file(Peer.MAC, data(*(bytes([b]) for b in wire.CONTENT)))
        self.assertFalse(session.destination.exists())
        session.control(Peer.MAC, wire.COMPLETE)
        self.assertEqual(session.destination.read_bytes(), wire.CONTENT)
        self.assertEqual(session.state, "saved")
        session.control(Peer.PHONE, wire.DONE)
        self.assertEqual(session.state, "complete")
        with self.assertRaises(TransferError):
            session.control(Peer.PHONE, wire.DONE)
        self.assertEqual(session.state, "complete")

    def test_refusal_prevents_save_and_replay(self):
        session = self.offer(accept=False)
        session.control(Peer.PHONE, wire.REJECT)
        with self.assertRaises(TransferError):
            session.receive_file(Peer.MAC, data())
        self.assertEqual(session.state, "rejected")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_bad_order_wrong_request_or_wrong_party(self):
        for peer, frame in ((Peer.MAC, wire.ACCEPT), (Peer.MAC, wire.COMPLETE),
                            (Peer.PHONE, wire.DONE), (Peer.PHONE, wire.ACCEPT[:-1] + b"+"),
                            (Peer.PHONE, wire.ACCEPT[:-1])):
            session = self.offer(accept=False)
            with self.assertRaises(TransferError):
                session.control(peer, frame)
        session = self.offer(accept=False)
        with self.assertRaises(TransferError):
            session.receive_file(Peer.MAC, data())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_corrupt_truncated_oversized_unrelated_or_unexpected_file(self):
        for packet in (data(wire.CONTENT[:-1]), data(wire.CONTENT + b"x"),
                       data(b"X" + wire.CONTENT[1:]), data(b""), replace(data(), tag="other"),
                       replace(data(), filename="../other")):
            session = self.offer()
            with self.assertRaises(TransferError):
                session.receive_file(Peer.MAC, packet)
            self.assertEqual(session.state, "failed")
            self.assertEqual(list(self.root.iterdir()), [])
        session = self.offer()
        with self.assertRaises(TransferError):
            session.receive_file(Peer.PHONE, data())

    def test_cancel_from_either_side_discards_staging_and_checks_ack(self):
        for origin in Peer:
            for reason in (0, 1):
                session = self.offer()
                session.receive_file(Peer.MAC, data())
                session.control(origin, wire.CANCEL[reason])
                self.assertEqual(list(self.root.iterdir()), [])
                session.control(origin.other(), wire.CANCELLED[reason])
                self.assertEqual(session.state, "cancelled")
        session = self.offer()
        session.control(Peer.MAC, wire.CANCEL[1])
        with self.assertRaises(TransferError):
            session.control(Peer.PHONE, wire.CANCELLED[0])

    def test_wrong_job_or_interrupted_stream_never_publishes(self):
        def interrupted():
            yield wire.CONTENT[:4]
            raise OSError("closed")

        session = self.offer()
        session.receive_file(Peer.MAC, data())
        with self.assertRaises(TransferError):
            session.control(Peer.MAC, wire.COMPLETE[:-1] + b"2")
        session = self.offer()
        with self.assertRaises(TransferError):
            session.receive_file(Peer.MAC, replace(data(), chunks=interrupted()))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_storage_failure_and_existing_destination_are_preserved(self):
        session = self.offer()
        with patch("xiaomi_transfer.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(TransferError):
                session.receive_file(Peer.MAC, data())
        self.assertEqual(list(self.root.iterdir()), [])
        session = self.offer()
        session.destination.write_bytes(b"existing")
        session.receive_file(Peer.MAC, data())
        with self.assertRaises(TransferError):
            session.control(Peer.MAC, wire.COMPLETE)
        self.assertEqual(session.destination.read_bytes(), b"existing")
        self.assertEqual(list(self.root.iterdir()), [session.destination])

    def test_teardown_discards_pending_bytes(self):
        with self.offer() as session:
            session.receive_file(Peer.MAC, data())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_wifi_action_is_not_an_ordinary_file_ack(self):
        session = self.offer()
        session.receive_file(Peer.MAC, data())
        session.control(Peer.MAC, wire.COMPLETE)
        with self.assertRaises(TransferError):
            session.control(Peer.PHONE, wire.DONE_WIFI)
        self.assertEqual(session.destination.read_bytes(), wire.CONTENT)
        self.assertEqual(session.state, "failed")

    def test_completion_waits_for_storage_callback(self):
        session = self.offer()

        def arriving():
            yield wire.CONTENT[:6]
            session.control(Peer.MAC, wire.COMPLETE)
            self.assertEqual(session.state, "waiting_storage")
            self.assertFalse(session.destination.exists())
            yield wire.CONTENT[6:]

        session.receive_file(Peer.MAC, replace(data(), chunks=arriving()))
        self.assertEqual(session.state, "saved")
        self.assertEqual(session.destination.read_bytes(), wire.CONTENT)
        session.control(Peer.PHONE, wire.DONE)
        self.assertEqual(session.state, "complete")

    def test_mid_stream_cancel_suppresses_completion(self):
        session = self.offer()

        def cancelled():
            yield wire.CONTENT[:6]
            session.control(Peer.PHONE, wire.CANCEL[0])
            yield wire.CONTENT[6:]

        session.receive_file(Peer.MAC, replace(data(), chunks=cancelled()))
        session.control(Peer.MAC, wire.CANCELLED[0])
        self.assertEqual(session.state, "cancelled")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_early_completion_cannot_hide_checksum_failure(self):
        session = self.offer()

        def corrupted():
            yield wire.CONTENT[:-1]
            session.control(Peer.MAC, wire.COMPLETE)
            yield b"x"

        with self.assertRaises(TransferError):
            session.receive_file(Peer.MAC, replace(data(), chunks=corrupted()))
        self.assertEqual(session.state, "failed")
        self.assertEqual(list(self.root.iterdir()), [])


class LargeFileTests(unittest.TestCase):
    def test_100_mib_retry_in_each_direction(self):
        self.assertEqual(wire.LARGE.size, 100 * 1024 * 1024)
        self.assertEqual(BLOCK_SIZE, 64 * 1024)
        self.assertEqual(DISCONNECT_AFTER, 32 * 1024 * 1024)
        for sender in Peer:
            with self.subTest(sender=sender):
                self.assertEqual(large_retry(sender), "complete")

    def test_interrupted_session_cannot_approve_or_supply_the_new_file(self):
        first, retry = wire.LARGE, wire.RETRY
        self.assertNotEqual(first.request, retry.request)
        self.assertNotEqual(first.job, retry.job)
        self.assertNotEqual(first.file_id, retry.file_id)
        self.assertEqual(first.sha256, retry.sha256)
        self.assertEqual(first.size, retry.size)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with Transfer(Peer.PHONE, root, retry) as session:
                session.control(Peer.PHONE, retry.offer)
                with self.assertRaises(TransferError):
                    session.control(Peer.MAC, first.accept)
            with Transfer(Peer.PHONE, root, retry) as session:
                session.control(Peer.PHONE, retry.offer)
                session.control(Peer.MAC, retry.accept)
                stale = FilePacket(first.file_id, first.filename, (b"stale",))
                with self.assertRaisesRegex(TransferError, "match the offer"):
                    session.receive_file(Peer.PHONE, stale)
            self.assertEqual(list(root.iterdir()), [])

    def test_unapproved_path_never_becomes_a_receiver_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "unknown laboratory fixture"):
                Transfer(Peer.MAC, Path(folder), replace(wire.LARGE, filename="../outside"))
            self.assertEqual(list(Path(folder).iterdir()), [])
