# SPDX-License-Identifier: GPL-3.0-only
"""HONOR active search completion while the receive listener stays open."""
from collections import Counter
import unittest
from unittest.mock import patch

if __package__:
    from . import test_vendor_picker_refresh as picker
else:
    import test_vendor_picker_refresh as picker


class HonorSearchCompletion(unittest.TestCase):
    def setUp(self):
        self.p = p = picker.VendorPickerRefresh()
        self.addCleanup(lambda: self.assertTrue(p.doCleanups()))
        p.setUp()

    def check_restart(self, when):
        p = self.p
        p.scan()
        p.advance(when)
        self.assertEqual(p.sent['broadcast'], 3)
        self.assertIsNone(p.app.vivo._watcher)
        self.assertFalse(p.rows or p.labels)
        listener = p.discovery._active['honor']
        p.sent.clear()
        p.online = True
        p.scan(file_handoff=True, repeat=40)
        p.advance(2)
        self.assertEqual(p.app._picker_search(), 2)
        self.assertIs(p.discovery._active['honor'], listener)
        self.assertEqual(p.sent, Counter(query=1, probe=1, broadcast=1, recheck=1))
        self.assertEqual(len(p.rows), 1)
        self.assertIn('honor_rechecked', p.labels)
        self.assertFalse(p.status)

    def test_handoff_at_21_after_normal_search(self):
        self.check_restart(21)

    def test_handoff_at_31_after_delayed_start_at_15(self):
        self.p.link_at = 1
        self.check_restart(31)

    def test_extended_search_finishes_before_next_handoff(self):
        p = self.p
        p.online, p.scope = True, b'\x04'
        # Keep vivo at hint level. A live row would also block a restart.
        with patch.object(picker, 'SUITE', 'com.vivo.share.CONNECT_PC'):
            p.scan()
            p.advance(21)
            self.assertIn('honor_limited', p.labels)
            self.assertFalse(p.rows)
            p.scan(file_handoff=True, repeat=40)
            p.advance(5)
            self.assertEqual(p.app._picker_search(), 1)
            self.assertEqual(p.sent['broadcast'], 5)
            self.assertNotIn('honor_limited', p.labels)
            p.scan(file_handoff=True, repeat=40)
            self.assertEqual(p.app._picker_search(), 2)

    def test_old_completion_cannot_end_a_new_limited_search(self):
        p = self.p
        with patch.object(picker.honor, 'observe_honor_lan',
                          wraps=picker.honor.observe_honor_lan) as listen:
            p.scan()
            p.advance(21)
            complete = listen.call_args.kwargs['on_complete']
            p.scope, p.online = b'\x04', True
            with patch.object(picker, 'SUITE', 'com.vivo.share.CONNECT_PC'):
                p.scan(file_handoff=True)
                p.advance(21)
                complete(1)
                p.scan(file_handoff=True)
                self.assertEqual(p.app._picker_search(), 2)
                self.assertIn('honor_limited', p.labels)

    def test_no_link_does_not_signal_completion(self):
        p = self.p
        p.link_at = 60
        p.scan()
        p.advance(21)
        p.scan(file_handoff=True, repeat=40)
        self.assertEqual(p.app._picker_search(), 1)
        self.assertFalse(p.sent)
        p.advance(5)
        p.scan(file_handoff=True, repeat=40)
        self.assertEqual(p.app._picker_search(), 2)

    def test_failed_broadcasts_keep_original_backoff(self):
        p = self.p
        wire = picker.Wire(p, 'honor')
        with patch.object(picker.honor, '_listener', return_value=wire), \
                patch.object(wire, 'sendto', side_effect=PermissionError) as send:
            p.scan()
            p.advance(21)
            self.assertEqual(send.call_count, 3)
            p.scan(file_handoff=True, repeat=40)
            self.assertEqual(p.app._picker_search(), 1)
            p.advance(5)
            p.scan(file_handoff=True, repeat=40)
            self.assertEqual(p.app._picker_search(), 2)


if __name__ == '__main__':
    unittest.main()
