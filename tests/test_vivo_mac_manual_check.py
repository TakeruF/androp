# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in check of version-pinned UI functions with entirely synthetic state."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research'))
import vivo_mac_manual_check as manual


class ManualEntryTests(unittest.TestCase):
    def test_unexpected_archive_never_runs(self):
        with patch.object(manual, 'ARCHIVE', Path(__file__)), \
                patch.object(manual, 'PINS', {Path(__file__): '00' * 32}), \
                patch.object(manual.shutil, 'which', return_value='node'), \
                patch.object(manual.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, '7.2.1 archive'):
                manual.check()
            run.assert_not_called()

    @unittest.skipUnless(os.environ.get('VIVO_MAC_CODEC') == '1', 'Optional Mac PC Suite 7.2.1')
    def test_entry_matrix(self):
        matrix = manual.check()
        self.assertEqual(matrix['guest-online'][1:], [0, 'qrcode'])
        self.assertEqual(matrix['signed-card'][1:], [1, 'nearby-request'])
        self.assertEqual(matrix['finderGuest'], [0, 'EVOKE_LOGIN'])
        self.assertEqual(matrix['finderGone'], [0, 'qrcode'])
        self.assertEqual(matrix['finderCard'], [1, 'uploadTask'])
