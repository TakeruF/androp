# SPDX-License-Identifier: GPL-3.0-only
"""Check the two HONOR reply hints without launching the Mac UI."""
from pathlib import Path
import re
import unittest


SOURCES = Path(__file__).resolve().parents[1] / 'Sources'


class HonorDiscoveryGuidance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        main = (SOURCES / 'main.swift').read_text(encoding='utf-8')
        update = main.split('func updateHonorStatus(', 1)[1]
        sent = update.split('case "sent":', 1)[1].split('case ', 1)[0]
        cls.en, cls.zh = re.findall(r'"([^"]*)"', sent)

    def test_phone_action_and_duplicate_warning_come_first(self):
        # The menu uses the same hint as the wrapping label, but in one line.
        self.assertRegex(self.en.partition('Mac')[0],
                         r'One “anDrop” on your phone.*Tap it now.*More than one.*Don’t tap any')
        self.assertRegex(self.zh.partition('Mac')[0],
                         r'手机.*一个「anDrop」.*立即点选.*多个同名.*请勿选择')

    def test_only_the_mac_wait_has_a_time_limit(self):
        contact = (SOURCES / 'honor_contact.py').read_text(encoding='utf-8')
        wait = re.search(r'^_WAIT = (\d+)$', contact, re.MULTILINE)[1]
        for message, limit, disclaimer in (
            (self.en, f'Mac waits up to {wait}s', 'No file transfer'),
            (self.zh, f'Mac 最多等待连接 {wait} 秒', '不传输文件'),
        ):
            with self.subTest(message=message):
                self.assertEqual(re.findall(r'\d+', message), [wait])
                self.assertIn(limit, message)
                self.assertIn(disclaimer, message)


if __name__ == '__main__':
    unittest.main()
