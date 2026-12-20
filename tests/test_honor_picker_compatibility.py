# SPDX-License-Identifier: GPL-3.0-only
"""Normal beta picker, in-memory UDP and virtual time only."""
import unittest

if __package__:
    from . import test_honor_share_selection as selection
else:
    import test_honor_share_selection as selection


TARGET, NEIGHBOR = selection.TARGET, selection.NEIGHBOR
BROADCAST = (selection.BROADCAST, selection.PORT)
DIRECT = (TARGET, selection.PORT)


class HonorPickerCompatibility(unittest.TestCase):
    def setUp(self):
        self.phones = phones = selection.HonorShareSelection()
        self.addCleanup(lambda: self.assertTrue(phones.doCleanups()))
        phones.setUp()
        self.p = phones.p

    def nameless(self, *, wlan=0, extra=b'', primary=b'\x06PHONE1'):
        # BKQ f0 / FAP e0: tag-only 0x0f followed by 0x1e. Keep the
        # same public ID as selection.phone(TARGET) in the later reply.
        packet = selection.picker.query(reply=True, token=self.phones.token(), flags=b'\0',
                                        wlan=wlan, extra=extra, primary=primary, empty_name=True)
        self.phones.wire.inbox.put_nowait((packet, DIRECT))
        self.p.advance(.1)
        return packet

    def duplicate_after_name(self):
        token = self.phones.token()
        first = self.nameless()
        self.phones.receive(TARGET, token)
        # Replay the exact same reply before the queued check can be sent.
        self.phones.wire.inbox.put_nowait((first, DIRECT))
        self.p.advance(.1)

    def test_duplicate_after_scope_opens_keeps_only_the_next_broadcast(self):
        phones = self.phones
        phones.receive(TARGET, phones.token(), restricted=True)
        self.p.advance(10)
        self.duplicate_after_name()
        self.p.advance(1)
        self.assertEqual(phones.destinations(), [BROADCAST] * 3)
        self.assertEqual(self.p.labels, ['honor'])
        self.p.advance(15)  # No reply to the recovery broadcast.
        self.assertEqual(phones.destinations(), [BROADCAST] * 4)
        self.assertFalse(self.p.labels)

    def test_duplicate_after_sender_switch_can_use_the_last_broadcast(self):
        phones = self.phones
        phones.receive(TARGET, phones.token(), searching=True)
        self.p.advance(15)
        old = phones.token()
        self.duplicate_after_name()
        self.p.advance(5)
        self.assertEqual(phones.destinations(), [BROADCAST] * 5)
        self.assertNotEqual(phones.token(), old)
        phones.receive(TARGET, phones.token())
        self.p.advance(1)
        self.assertEqual(phones.destinations()[-1], DIRECT)
        phones.receive(NEIGHBOR, phones.token())
        self.assertEqual(self.p.labels, ['honor'])
        phones.receive(TARGET, phones.token())
        self.assertIn('honor_rechecked', self.p.labels)
        self.p.advance(4)
        self.assertFalse(self.p.labels or self.p.rows)
        self.assertEqual(phones.send.call_count, 6)

    def test_duplicate_without_a_scope_or_role_change_gets_no_extra_round(self):
        self.p.advance(10)
        self.duplicate_after_name()
        self.p.advance(16)
        self.assertEqual(self.phones.destinations(), [BROADCAST] * 3)

    def test_queued_check_at_broadcast_boundary_needs_no_extra_round(self):
        phones = self.phones
        phones.receive(TARGET, phones.token(), searching=True)
        self.p.advance(14.5)
        self.nameless()
        phones.receive(TARGET, phones.token())
        self.p.advance(.3)
        # Wake the observer between the broadcast (15.1 s) and the check (15.3 s).
        phones.receive(NEIGHBOR, b'not-ours')
        self.p.advance(1)
        self.assertEqual(phones.destinations(), [BROADCAST] * 3 + [DIRECT])

    def test_duplicate_during_direct_check_cannot_restore_an_attempt(self):
        phones = self.phones
        phones.receive(TARGET, phones.token(), searching=True)
        self.p.advance(10)
        first = self.nameless()
        phones.receive(TARGET, phones.token())
        self.p.advance(1)
        self.assertEqual(phones.destinations()[-1], DIRECT)
        phones.wire.inbox.put_nowait((first, DIRECT))
        phones.receive(TARGET, phones.token())
        self.assertEqual(self.p.labels, ['honor'])
        self.p.advance(15)
        self.assertEqual(phones.destinations(), [BROADCAST] * 3 + [DIRECT])

    def test_opening_scope_without_bt_name_needs_a_fresh_broadcast(self):
        phones = self.phones
        phones.receive(TARGET, phones.token(), restricted=True)
        self.p.advance(10)
        old = phones.token()
        self.nameless()
        self.assertEqual(self.p.labels, ['honor'])
        self.p.advance(5)
        self.assertEqual(phones.destinations(), [BROADCAST] * 4)
        fresh = phones.token()
        self.assertNotEqual(old, fresh)
        phones.receive(TARGET, old)
        self.p.advance(1)
        self.assertNotIn(DIRECT, phones.destinations())
        phones.receive(TARGET, fresh)
        self.p.advance(1)
        self.assertEqual(phones.destinations(), [BROADCAST] * 4 + [DIRECT])
        direct = phones.token()
        self.assertNotIn(direct, (old, fresh))
        phones.receive(NEIGHBOR, direct)
        phones.receive(TARGET, fresh)
        self.assertEqual(self.p.labels, ['honor'])
        phones.receive(TARGET, direct)
        self.assertIn('honor_rechecked', self.p.labels)
        self.assertFalse(self.p.rows)
        self.p.advance(10)
        self.assertFalse(self.p.labels)
        self.assertEqual(phones.send.call_count, 5)

    def test_sender_switching_late_keeps_last_round_despite_other_receiver(self):
        phones = self.phones
        phones.receive(NEIGHBOR, phones.token())
        self.p.advance(14)
        phones.receive(TARGET, phones.token(), searching=True, wlan=1)
        self.p.advance(1)
        self.assertEqual(phones.destinations().count(BROADCAST), 4)
        self.nameless(wlan=1, extra=b'\x75\x08' + bytes(8))
        self.assertEqual(self.p.labels, ['honor'])
        self.p.advance(5)
        self.assertEqual(phones.destinations().count(BROADCAST), 5)
        self.assertNotIn(DIRECT, phones.destinations())
        phones.receive(TARGET, phones.token(), wlan=1)
        self.p.advance(1)
        self.assertEqual(phones.destinations()[-1], DIRECT)
        phones.receive(TARGET, phones.token(), wlan=1)
        self.assertIn('honor_rechecked', self.p.labels)
        self.p.advance(4)
        self.assertFalse(self.p.labels or self.p.rows)
        self.assertEqual(phones.send.call_count, 7)

    def test_ordinary_nameless_reply_does_not_extend_search(self):
        self.p.advance(10)
        self.nameless()
        self.p.advance(16)
        self.assertEqual(self.phones.destinations(), [BROADCAST] * 3)

    def test_missing_id_and_hotspot_cannot_keep_a_handoff_alive(self):
        phones = self.phones
        phones.receive(TARGET, phones.token(), searching=True)
        phones.receive(NEIGHBOR, phones.token(), restricted=True)
        self.p.advance(10)
        self.nameless(primary=b'\x05SHORT')
        phones.receive(NEIGHBOR, phones.token(), named=False, wlan=2)
        self.p.advance(16)
        self.assertEqual(phones.destinations(), [BROADCAST] * 3)

    def test_no_reply_to_recovery_broadcast_does_not_buy_another_round(self):
        phones = self.phones
        phones.receive(TARGET, phones.token(), searching=True)
        self.p.advance(10)
        self.nameless()
        self.p.advance(16)
        self.assertFalse(self.p.labels)
        self.assertEqual(phones.destinations(), [BROADCAST] * 4)

    def test_changed_id_cannot_take_over_recovery_in_the_new_round(self):
        phones = self.phones
        phones.receive(TARGET, phones.token(), restricted=True)
        self.p.advance(10)
        self.nameless()
        self.p.advance(5)
        self.nameless(primary=b'\x06PHONE2')
        phones.receive(TARGET, phones.token())
        self.p.advance(10)
        self.assertEqual(phones.destinations(), [BROADCAST] * 4)
        self.assertFalse(self.p.labels)

    def test_renewed_restriction_blocks_name_recovery_in_same_round(self):
        phones = self.phones
        phones.receive(TARGET, phones.token(), restricted=True)
        self.p.advance(10)
        self.nameless()
        phones.receive(TARGET, phones.token(), restricted=True)
        phones.receive(TARGET, phones.token())
        self.p.advance(1)
        self.assertEqual(self.p.labels, ['honor_limited'])
        self.p.scan(False)
        self.p.advance(15)
        self.assertFalse(self.p.labels)
        self.assertEqual(phones.destinations(), [BROADCAST] * 3)
