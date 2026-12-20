# SPDX-License-Identifier: GPL-3.0-only
"""Offline controls for the PC guest verifier, independent of APK availability."""
import base64
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research'))
import vivo_pc_guest as guest
from android_files import receive_vivo_pc_archive
from engine import wire
from test_vivo_pc_archive import pc_zip
from test_vivo_connbase import fixture


class SelectionTests(unittest.TestCase):
    def test_query_options_and_opening_must_agree(self):
        query = ('M-SEARCH * HTTP/1.1\r\nopenId:\r\ndeviceId:abc123\r\n'
                 'Service:com.vivo.share.CONNECT_PC\r\n\r\n')
        options = dict(service_id='com.vivo.share.CONNECT_PC', accept_timeout=10000,
                       connect_channel=1, extra_info='{"ipAddress":"192.0.2.8"}')
        connection = base64.b64encode(fixture(l=0)).decode()
        report = dict(query=query, options=options, connection=connection)
        self.assertEqual(guest.check_selection(report), len(fixture(l=0)))
        for changed in [dict(query=query.replace('abc123', 'def456')),
                        dict(options=options | {'accept_timeout': 1}),
                        dict(options=options | {'extra_info': '{"port":10191}'})]:
            with self.subTest(change=changed), self.assertRaises(ValueError):
                guest.check_selection(report | changed)
        for overrides in [dict(target_id='02aabbccddee'), dict(service_id='com.vivo.pcsuite.SERVICE'),
                          dict(bytes=[3]), dict(extra_info=options['extra_info']),
                          dict(extra_info='{"port":10191}')]:
            bad = base64.b64encode(fixture(**overrides)).decode()
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                guest.check_selection(report | dict(connection=bad))


class VivoGuestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / 'fixture.zip'
        self.size = guest.CHUNK * 3
        self.files = (('送信.bin', self.size), ('empty.txt', 0), (guest.MEDIA_NAME, len(guest.MEDIA_BODY)))
        override = patch.multiple(guest, SIZE=self.size, FILES=self.files, CUT=guest.CHUNK)
        override.start()
        self.addCleanup(override.stop)
        self.task = '93e907ef-0efc-404e-8dfd-83c6ef32b4d6'
        self.first = wire('action', 0, 'versionNegotiation', {'versions': [1]})
        self.request = dict(id=self.task, senderId='abcdef123456', senderName='Lab', fileCount=len(self.files),
                            totalSize=sum(s for _, s in self.files), file=[dict(name=n, size=s) for n, s in self.files])
        self.frames = [self.first, wire('action', 1, 'sendRequest', self.request)]
        self.entries = [('/storage/emulated/0/Android/data/local.androp.codec/files/' + name,
                         b''.join(guest.blocks(size))) for name, size in self.files[:2]]
        self.entries.append(('content://media/external_primary/downloads/123', guest.MEDIA_BODY))
        self.path.write_bytes(pc_zip(self.entries))
        self.report = dict(query='M-SEARCH * HTTP/1.1\r\nopenId:\r\ndeviceId:abc123\r\n'
                                 'Service:com.vivo.share.CONNECT_PC\r\n\r\n',
                           connection=base64.b64encode(fixture()).decode('ascii'))

    async def test_verifier(self):
        self.assertEqual(guest.validate(self.frames, self.path), self.task)
        for changed in (dict(senderId='abc'), dict(id='bad'), dict(fileCount=1)):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                guest.validate([self.first, wire('action', 1, 'sendRequest', self.request | changed)],
                               self.path)
        self.path.write_bytes(pc_zip(self.entries, late=False))
        with self.assertRaises(ValueError):
            guest.validate(self.frames, self.path)

    async def test_media_payload_requires_downloads_uri_and_exact_bytes(self):
        path = 'content://media/external/downloads/123'
        self.path.write_bytes(pc_zip(self.entries[:-1] + [(path, guest.MEDIA_BODY)]))
        self.assertEqual(guest.validate(self.frames, self.path), self.task)
        for entry in [(path, b'x' * len(guest.MEDIA_BODY)), (path + '/media.txt', guest.MEDIA_BODY),
                      ('media.txt', guest.MEDIA_BODY), (path.replace('media/', 'other/'), guest.MEDIA_BODY)]:
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                self.path.write_bytes(pc_zip(self.entries[:-1] + [entry]))
                guest.validate(self.frames, self.path)

    async def test_replay(self):
        for case in ('decline', 'cut', 'accept'):
            await guest.replay(self.root, self.path, self.frames, self.task, case)

    async def test_beta_replay(self):
        for case in ('decline', 'cut', 'accept'):
            await guest.replay(self.root, self.path, self.frames, self.task, case, report=self.report)

    async def test_beta_replay_with_existing_files(self):
        for case, code in [('decline', '3'), ('cut', '2'), ('accept', '1')]:
            with self.subTest(case=case):
                status = await guest.replay(self.root, self.path, self.frames, self.task, case,
                                            report=self.report, collisions=True)
                self.assertEqual(status['taskId'], self.task)
                self.assertEqual(status['type'], code)
                dest = self.root / ('beta-collision-' + case)
                expected = {name: b'original-' + name.encode() for name, _ in self.files}
                if case == 'accept':
                    expected.update(zip(('送信 (1).bin', 'empty (1).txt', 'media (1).txt'),
                                        (body for _, body in self.entries), strict=True))
                self.assertEqual({p.name: p.read_bytes() for p in dest.iterdir()}, expected)

    async def test_beta_collision_rejects_valid_zip_with_wrong_content(self):
        # Both the ZIP CRC and the receiver's digest describe the altered bytes.
        name, body = self.entries[0]
        self.path.write_bytes(pc_zip([(name, b'x' + body[1:]), *self.entries[1:]]))
        self.assertEqual(guest.validate(self.frames, self.path), self.task)
        with self.assertRaisesRegex(ValueError, 'stored SHA-256'):
            await guest.replay(self.root, self.path, self.frames, self.task, 'accept',
                               report=self.report, collisions=True)

    async def test_collision_readback_checks_disk_and_completion_independently(self):
        dest = self.root.resolve() / 'received'
        dest.mkdir()
        originals = guest.seed_originals(dest)
        # Force one different suffix so the verifier must follow the reported path.
        busy = dest / 'empty (1).txt'
        originals[busy] = b'busy'
        busy.write_bytes(originals[busy])

        async def chunks():
            with self.path.open('rb') as source:
                while block := source.read(guest.CHUNK):
                    yield block

        saved = []
        await receive_vivo_pc_archive(chunks(), self.root / 'spool', dest, len(self.files),
                                      self.request['totalSize'], lambda *_: None, saved,
                                      expected_files=self.files)
        self.assertEqual(Path(saved[1]['path']), dest / 'empty (2).txt')
        guest.check_destination(dest, originals, saved, accepted=True)
        for change in [dict(path=str(dest / 'empty.txt')), dict(path=saved[0]['path']),
                       dict(bytes=1), dict(sha256=saved[0]['sha256'])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                guest.check_destination(dest, originals, [saved[0], saved[1] | change, saved[2]], accepted=True)
        media = Path(saved[2]['path'])
        altered = b'x' * len(guest.MEDIA_BODY)
        media.write_bytes(altered)
        with self.assertRaises(ValueError):
            guest.check_destination(dest, originals, saved, accepted=True)
        saved[2]['sha256'] = hashlib.sha256(altered).hexdigest()
        with self.assertRaises(ValueError):
            guest.check_destination(dest, originals, saved, accepted=True)

    async def test_no_save_checks_existing_contents_and_unreported_leftovers(self):
        dest = self.root.resolve() / 'received'
        dest.mkdir()
        originals = guest.seed_originals(dest)
        guest.check_destination(dest, originals, [], accepted=False)
        with self.assertRaises(ValueError):
            guest.check_destination(dest, originals, [dict(path=str(dest / 'empty.txt'))], accepted=False)
        original = dest / 'empty.txt'
        original.write_bytes(b'x' * len(originals[original]))
        with self.assertRaises(ValueError):
            guest.check_destination(dest, originals, [], accepted=False)
        original.write_bytes(originals[original])
        (dest / '.anDrop-partial').mkdir()
        with self.assertRaises(ValueError):
            guest.check_destination(dest, originals, [], accepted=False)
