# SPDX-License-Identifier: GPL-3.0-only
from io import BytesIO
from pathlib import Path
import sys
import tarfile
import tempfile
import threading
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'Sources'), str(ROOT/'scripts/research'), str(ROOT/'scripts/research/xiaomi-lyra-route')]
from batch_fixture import batch
from vivo_pc_upload import _snapshot
from xiaomi_fixture import FOLDER
from xiaomi_transfer import FilePacket, Peer, Transfer


class VendorBatch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def check_folder(self, content):
        with ZipFile(BytesIO(content)) as archive:
            self.assertEqual(archive.read('資料/日本語/説明.txt').decode(), '内容確認')
            self.assertEqual(archive.read('資料/中文/说明.txt').decode(), '校验文件')
            self.assertTrue(archive.getinfo('資料/空のフォルダ/').is_dir())
            self.assertEqual(archive.read('資料/空.bin'), b'')
            self.assertIsNone(archive.testzip())

    def test_vivo_tar_carries_nested_zip_unchanged(self):
        files = []
        for name, content in batch():
            path = self.root/name
            path.write_bytes(content)
            files.append(path)
        tar = self.root/'out.tar'
        offer = _snapshot(files, tar, threading.Event())
        self.assertEqual(offer['totalCount'], len(files))
        with tarfile.open(tar) as archive:
            self.assertEqual(archive.getnames(), [file.name for file in files])
            for name, content in batch():
                self.assertEqual(archive.extractfile(name).read(), content)
            self.check_folder(archive.extractfile(FOLDER.filename).read())

    def test_xiaomi_folder_zip_both_directions(self):
        content = dict(batch())[FOLDER.filename]
        for sender in Peer:
            with self.subTest(sender=sender):
                folder = self.root/sender.name
                folder.mkdir()
                with Transfer(sender, folder, FOLDER) as trial:
                    trial.control(sender, FOLDER.offer)
                    trial.control(trial.receiver, FOLDER.accept)
                    trial.receive_file(sender, FilePacket(FOLDER.file_id, FOLDER.filename,
                                                          [content[:512], content[512:]]))
                    self.assertFalse(trial.destination.exists())
                    trial.control(sender, FOLDER.complete)
                    self.check_folder(trial.destination.read_bytes())
                    trial.control(trial.receiver, FOLDER.done)
                    self.assertEqual(trial.state, 'complete')
