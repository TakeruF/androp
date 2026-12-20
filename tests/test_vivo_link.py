# SPDX-License-Identifier: GPL-3.0-only
"""Loopback tests with independent synthetic phone arithmetic outside an AVD."""
import asyncio
import base64
import hashlib
import io
import json
from pathlib import Path
import secrets
import sys
import tarfile
import unittest

from aiohttp import ClientConnectionError

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'Sources'), str(ROOT / 'scripts' / 'research')]
from test_vivo_srp import SyntheticPhone
from vivo_connbase import parse_connection_frame
from vivo_link import fixture_request, trial, GuestPhone


class TestPhone:
    def __init__(self, *, altered=False, reject=False):
        self.altered = altered
        self.reject = reject
        self.frames = []
        self.hellos = []
        self.issued = []

    async def begin(self, frame, approval, certificate):
        self.frames.append(frame)
        fields = json.loads(json.loads(frame[14:])['extra_info'])
        if (fields.get('labApprovalDigest') != hashlib.sha256(approval.encode()).hexdigest()
                or self.reject):
            raise ValueError('No synthetic approval')
        self.peer = SyntheticPhone(certificate)
        if not self.altered:
            self.peer.token = approval

    async def auth(self, hello):
        self.hellos.append(hello)
        return await asyncio.to_thread(self.peer.begin, hello)

    async def verify(self, proof):
        response = self.peer.finish(proof)
        renewed = hashlib.sha256(self.peer.issued.encode()).hexdigest()
        self.issued.append(renewed)
        return renewed, response


def archive_peer(case):
    """Exercise the private fixture channel without an Android guest."""
    expected = {'test.txt': b'anDropFixture', '日本語.txt': '日本語の試験\n'.encode(),
                '中文.txt': '你好，世界\n'.encode(), '空.txt': b'',
                'block.bin': bytes(range(256)) * 2 + b'\xff'}
    report = {}

    def guest(*args, stdin=None):
        if stdin is None:
            if args[-1] != 'files/vivo-receipt.json':
                raise AssertionError('Unexpected guest file')
            return json.dumps(report)
        if args[-1] != 'of=files/vivo-tar.json' or len(stdin) > 16384:
            raise AssertionError('Unexpected guest request')
        payload = json.loads(stdin)
        raw = base64.b64decode(payload['body'], validate=True)
        with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}
        if files != expected or len(raw) != 6144:
            raise AssertionError('Wrong fixture content')
        report['hashes'] = {name: base64.b64encode(hashlib.sha256(raw).digest()).decode()
                            for name, raw in files.items()}
        report['receipt'] = {'status': 0, 'error': 'success', 'data': payload['offer']}
        if case == 'wrong_task':
            report['receipt']['data']['id'] = 'other'
        if case == 'missing_zero':
            del report['hashes']['空.txt']
        if case == 'wrong_content':
            report['hashes']['中文.txt'] = report['hashes']['test.txt']

    def codec(name):
        if name != 'VivoTar' or 'receipt' not in report:
            raise AssertionError('Unexpected guest profile')
        return 'vivo_tar_http200_5'

    phone = TestPhone()
    phone.receive = GuestPhone(guest, codec).receive
    return phone


class VivoLink(unittest.IsolatedAsyncioTestCase):
    async def test_guest_file_hashes_and_task_receipt_both_required(self):
        events = []
        await trial(archive_peer('ok'), events, multiple=True)
        self.assertEqual(events[-4:], ['verified', 'android_saved', 'android_http200', 'receipt'])
        for case in ('wrong_task', 'missing_zero', 'wrong_content'):
            events = []
            with self.subTest(case=case), self.assertRaises(ValueError):
                await trial(archive_peer(case), events, multiple=True)
            self.assertNotIn('receipt', events)

    def test_request_only_carries_lab_digest(self):
        approval = 'androp-fixture-' + secrets.token_hex(16)
        frame = fixture_request(approval)
        self.assertNotIn(approval.encode(), frame)
        fields = json.loads(json.loads(frame[14:])['extra_info'])
        self.assertEqual(fields, {'businessName': 'pcsuiteTransfer',
                                  'labApprovalDigest': hashlib.sha256(approval.encode()).hexdigest()})
        self.assertEqual(parse_connection_frame(frame, expected_id='02aabbccddee').service, 'suite')
        with self.assertRaises(ValueError):
            fixture_request('arbitrary')

    async def test_1155_does_not_start_srp(self):
        phone, events = TestPhone(), []
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            await trial(phone, events, version=1155)
        self.assertEqual(events, ['request', '/test'])
        self.assertEqual(phone.hellos, [])

    async def test_denied_approval_does_not_start_srp(self):
        phone, events = TestPhone(reject=True), []
        with self.assertRaisesRegex(ValueError, 'approval'):
            await trial(phone, events)
        self.assertEqual(events, ['request'])
        self.assertFalse(phone.hellos)

    async def test_changed_value_is_not_authorized_for_upload(self):
        phone, events = TestPhone(altered=True), []
        with self.assertRaisesRegex(ValueError, 'refused proof'):
            await trial(phone, events)
        self.assertEqual(events, ['request', 'scan_info', '/test', '/srp/auth', '/srp/verify'])
        self.assertEqual(phone.issued, [])

    async def test_disconnect_then_delayed_retry_uses_new_handshake(self):
        phone, interrupted, retry = TestPhone(), [], []
        with self.assertRaises(ClientConnectionError):
            await trial(phone, interrupted, disconnect=True)
        self.assertEqual(interrupted[-1], 'header_only')
        self.assertNotIn('verified', interrupted)
        self.assertNotIn('receipt', interrupted)
        await trial(phone, retry, delay=0.025)
        self.assertEqual(retry, ['request', 'scan_info', '/test', '/srp/auth', '/srp/verify',
                                 '/pc_file_manager/drop_files_info', '/upload/drop_file_to_phone',
                                 'verified', 'receipt'])
        for records in (phone.frames, phone.hellos, phone.issued):
            self.assertEqual(len(set(records)), 2)
