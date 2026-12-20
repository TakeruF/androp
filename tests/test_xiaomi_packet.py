# SPDX-License-Identifier: GPL-3.0-only
"""Host checks only. JNI assertions are exercised by the isolated AVD run."""
import base64
import contextlib
import hashlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
APK = ROOT / 'build/lightweight-13907/MiShare.apk'
sys.path.insert(0, str(ROOT / 'scripts/research/virtual-union'))
try:
    import mi_packet as mi
finally:
    sys.path.pop(0)


class PacketTests(unittest.TestCase):
    @unittest.skipUnless(APK.exists(), 'requires local pinned MiShare.apk')
    def test_library_identity_and_jni_entry_points(self):
        with zipfile.ZipFile(APK) as apk:
            sdk = apk.read('lib/arm64-v8a/libmicontinuity_sdk.so')
        self.assertEqual(hashlib.sha256(sdk).hexdigest(),
                         '2dc9f9d598ea947826c4d945fba7e0765200a7aed0d1f0a152d7b862d06d5df4')
        for name in ('fromBytes', 'fromInputStream', 'fromFile', 'asInputStream', 'asBytes',
                     'asFile', 'asOutput', 'discard', 'isReceived', 'isDiscarded'):
            self.assertIn(('Java_com_xiaomi_continuity_channel_NPacket_' + name).encode(), sdk)

    def setUp(self):
        self.status = {'boundary': 'mi_packet_sender_no_output_1s_discarded',
                       'large': 'mi_packet_32_discard_100_retry_reread'}
        self.path = 'files/anDropFixture.bin'
        self.size = '104857600'
        self.digest = mi.fixture.LARGE_HASH + '  ' + self.path
        self.clean = False
        self.files = ''
        self.visits = []
        runner = patch.object(mi.mi_exchange, 'run_batch')
        self.batch = runner.start()
        self.addCleanup(runner.stop)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def codec(self, profile, *args):
        self.assertEqual((profile, *args[:-1]), ('MiPacket', '--es', 'phase'))
        self.visits.append(args[-1])
        return self.status[args[-1]]

    def guest(self, *args, stdin=None):
        if args[:3] == ('exec-out', 'run-as', mi.APP):
            if args[3:] == ('ls', '-1', 'files'):
                return self.files
            if args[3:] == ('stat', '-c', '%s', self.path):
                return self.size
            if args[3:] == ('sha256sum', self.path):
                return self.digest
        if args == ('shell', '-T', 'run-as', mi.APP, 'dd', 'of=files/mi-packet-seed'):
            seed = base64.b64decode(stdin, validate=True)
            self.assertEqual(len(seed), 65536)
            self.assertEqual(hashlib.sha256(seed).hexdigest(),
                             '5a37fd418511612c6b5044c96157e50cbd7ea9bf4add2aa4aaefe984feaae8a8')
            return ''
        if args == ('shell', 'run-as', mi.APP, 'rm', '-f', self.path, 'files/mi-packet-seed'):
            self.clean = True
            return ''
        self.fail('unexpected guest request')

    def test_runs_native_batch_only_after_hash_and_cleanup(self):
        mi.verify(self.guest, self.codec)
        self.assertTrue(self.clean)
        self.assertEqual(self.visits, ['boundary', 'large'])
        self.batch.assert_called_once_with(self.guest, self.codec, native=True)

    def test_stale_input_is_not_replaced(self):
        for self.files in ('state\nmi-packet-seed', 'anDropFixture.bin', 'mi-packet-source'):
            with self.assertRaises(RuntimeError):
                mi.verify(self.guest, self.codec)
        self.assertFalse(self.clean)
        self.assertFalse(self.visits)
        self.batch.assert_not_called()

    def test_no_result_or_unexpected_packet_state_cannot_pass(self):
        for self.status['large'] in ('no_result', 'failed_AssertionError', self.status['boundary']):
            self.clean = False
            with self.assertRaises(RuntimeError):
                mi.verify(self.guest, self.codec)
            self.assertTrue(self.clean)
        self.batch.assert_not_called()

    def test_bad_size_wrong_file_and_wrong_digest_fail_after_cleanup(self):
        for self.size, self.digest in [('104857599', self.digest), ('104857600', self.digest + '.part'),
                                      ('104857600', '0' * 64 + '  ' + self.path)]:
            self.clean = False
            with self.assertRaises(RuntimeError):
                mi.verify(self.guest, self.codec)
            self.assertTrue(self.clean)
        self.batch.assert_not_called()
