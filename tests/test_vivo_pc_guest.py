# SPDX-License-Identifier: GPL-3.0-only
"""Offline controls for the PC guest verifier, independent of APK availability."""
import base64
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research'))
import vivo_pc_guest as guest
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
        report = dict(query='M-SEARCH * HTTP/1.1\r\nopenId:\r\ndeviceId:abc123\r\n'
                            'Service:com.vivo.share.CONNECT_PC\r\n\r\n',
                      connection=base64.b64encode(fixture()).decode('ascii'))
        for case in ('decline', 'cut', 'accept'):
            await guest.replay(self.root, self.path, self.frames, self.task, case, report=report)
