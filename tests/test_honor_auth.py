# SPDX-License-Identifier: GPL-3.0-only
"""JVM synthetic controls for the initiator used by the isolated HonorAuth probe."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Sources'))
from honor_route import Endpoint, Offer, select_version, version_request


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK 11 or newer required')
class HonorAuthTests(unittest.TestCase):
    def test_ccmp6_challenge_and_candidate_controls(self):
        version, reply = select_version(version_request(), reply=False)
        self.assertEqual(version, 6)
        self.assertEqual(select_version(reply, reply=True), (6, b''))
        mask = '255.255.255.0'
        fixture = Offer(Endpoint('192.0.2.10', mask, 53442), Endpoint('198.51.100.10', mask, 53442))
        with tempfile.TemporaryDirectory() as classes:
            subprocess.run([
                'javac', '--release', '11', '-d', classes,
                ROOT / 'scripts/research/virtual-union/codec/HonorChallenge.java',
                ROOT / 'tests/honor/HonorChallengeTest.java',
            ], check=True, timeout=30)
            result = subprocess.run([
                'java', '-cp', classes, 'local.androp.codec.HonorChallengeTest',
            ], input=fixture.encode(), stdout=subprocess.PIPE, check=True, timeout=60)
        self.assertEqual(result.stdout.decode('ascii').splitlines(), [
            'OK', 'WRONG_PIN', 'REFLECTION', 'WRONG_ECHO', 'SHORT_PLAIN', 'SHORT_CIPHER', 'PRIOR_REPLY',
        ])
