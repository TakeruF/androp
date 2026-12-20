# SPDX-License-Identifier: GPL-3.0-only
"""Ordinary HONOR picker with two phones, synthetic UDP and a virtual clock."""
import unittest
from unittest.mock import patch

if __package__:
    from . import test_vendor_picker_refresh as picker
else:
    import test_vendor_picker_refresh as picker


TARGET = '192.168.88.8'
NEIGHBOR = '192.168.88.9'
BROADCAST = str(picker.LINK.network.broadcast_address)
PORT = picker.honor.HONOR_DISCOVERY_PORT


def phone(address, token, *, searching=False, wlan=0, restricted=False, named=True):
    # BKQ aj / FAP wo use the same DiscoverAdvertiser records in GET and
    # 2.05. Only the latter can answer the Mac's current search.
    device = b'PHONE1' if address == TARGET else b'PHONE2'
    packet = picker.query(reply=True, token=token, flags=bytes([4 if restricted else 0]),
                          primary=b'\x06' + device, wlan=wlan, names=b'\x63Lab' if named else None)
    if searching:
        packet = b'\x58\x01\x00\x02' + token + b'\xbd\x01share_discover' + packet[12:]
    return packet, (address, 49152 if searching else PORT)


class HonorShareSelection(unittest.TestCase):
    def setUp(self):
        self.p = p = picker.VendorPickerRefresh()
        self.addCleanup(lambda: self.assertTrue(p.doCleanups()))
        p.setUp()
        self.wire = picker.Wire(p, 'honor')
        self.enterContext(patch.object(picker.honor, '_listener', return_value=self.wire))
        self.send = self.enterContext(patch.object(self.wire, 'sendto', wraps=self.wire.sendto))
        p.scan()
        p.advance(0.1)

    def destinations(self):
        return [call.args[1] for call in self.send.call_args_list]

    def token(self):
        return self.send.call_args.args[0][4:12]

    def receive(self, *args, **kwargs):
        self.wire.inbox.put_nowait(phone(*args, **kwargs))
        self.p.advance(0.1)

    def test_late_get_after_nameless_reply_keeps_the_next_broadcast(self):
        self.receive(TARGET, self.token(), named=False)
        self.p.advance(13.9)  # No reply to broadcasts two and three.
        previous = self.token()
        self.receive(TARGET, previous, searching=True)
        self.assertEqual(set(self.p.labels), {'honor', 'honor_searching'})
        self.p.advance(1.1)
        self.assertEqual(self.destinations(), [(BROADCAST, PORT)] * 4)
        self.receive(TARGET, previous)
        self.assertIn('honor_searching', self.p.labels)
        self.receive(TARGET, self.token())
        self.assertEqual(self.p.labels, ['honor'])
        self.p.advance(1)
        self.assertEqual(self.destinations()[4:], [(TARGET, PORT)])
        self.receive(TARGET, self.token())
        self.assertIn('honor_rechecked', self.p.labels)
        self.p.advance(10)
        self.assertEqual(self.send.call_count, 5)
        self.assertFalse(self.p.labels)

    def test_current_nameless_reply_and_restriction_take_priority_over_gets(self):
        self.receive(TARGET, self.token(), named=False)
        self.p.advance(5)
        self.receive(TARGET, self.token(), searching=True)
        self.assertIn('honor_searching', self.p.labels)
        self.receive(TARGET, self.token(), named=False)
        self.assertEqual(self.p.labels, ['honor'])
        self.receive(TARGET, self.token(), searching=True)
        self.assertEqual(self.p.labels, ['honor'])
        self.p.advance(5)
        self.receive(TARGET, self.token(), searching=True)
        self.assertIn('honor_searching', self.p.labels)
        self.receive(TARGET, self.token(), searching=True, restricted=True)
        self.receive(TARGET, self.token())
        self.p.advance(5)
        self.receive(TARGET, self.token(), searching=True)
        self.assertEqual(self.p.labels, ['honor_limited'])
        self.p.advance(10)
        self.assertEqual(self.destinations(), [(BROADCAST, PORT)] * 5)
        self.assertFalse(self.p.labels)

    def test_another_phones_reply_cannot_end_the_search_for_the_sender(self):
        # The nearby receiver responds from the start. The intended phone
        # is still sending GETs at the last ordinary broadcast.
        self.receive(NEIGHBOR, self.token(), wlan=1)
        self.p.advance(14)
        old = self.token()
        self.receive(TARGET, old, searching=True)
        self.receive(TARGET, b'not-ours')
        self.assertEqual(set(self.p.labels), {'honor', 'honor_searching'})
        self.assertEqual(self.destinations(), [(BROADCAST, PORT), (NEIGHBOR, PORT)]
                         + [(BROADCAST, PORT)] * 2)
        self.p.advance(1)
        self.assertEqual(self.destinations()[4:], [(BROADCAST, PORT)])
        current = self.token()
        self.assertNotEqual(current, old)
        self.receive(TARGET, old)
        self.assertIn('honor_searching', self.p.labels)
        self.receive(TARGET, current)
        self.assertNotIn('honor_searching', self.p.labels)
        self.p.advance(1)
        self.assertEqual(self.destinations()[5:], [(TARGET, PORT)])
        direct = self.token()
        self.receive(NEIGHBOR, direct)
        self.assertNotIn('honor_rechecked', self.p.labels)
        self.receive(TARGET, direct)
        self.assertIn('honor_rechecked', self.p.labels)
        self.p.advance(9)
        self.assertEqual(self.send.call_count, 6)
        self.assertFalse(self.p.labels)

    def test_only_the_last_unanswered_sender_needs_the_fifth_round(self):
        token = self.token()
        self.receive(TARGET, token, searching=True, wlan=1)
        self.receive(NEIGHBOR, token, searching=True)
        self.receive(NEIGHBOR, token)
        self.p.advance(20)
        self.assertEqual(self.destinations().count((BROADCAST, PORT)), 5)
        self.assertNotIn((TARGET, PORT), self.destinations())
        self.receive(TARGET, self.token(), wlan=1)
        self.p.advance(1)
        self.assertEqual(self.destinations()[-1], (TARGET, PORT))
        self.receive(TARGET, self.token(), wlan=1)
        self.assertIn('honor_rechecked', self.p.labels)
        self.p.advance(4)
        self.assertFalse(self.p.labels)
        self.assertEqual(self.send.call_count, 7)

    def test_same_phone_already_responding_needs_no_extra_rounds(self):
        token = self.token()
        self.receive(TARGET, token, searching=True)
        self.receive(TARGET, token)
        self.p.advance(1)
        self.receive(TARGET, self.token())
        self.assertIn('honor_rechecked', self.p.labels)
        self.p.advance(25)
        self.assertEqual(self.destinations(), [(BROADCAST, PORT), (TARGET, PORT)]
                         + [(BROADCAST, PORT)] * 2)
        self.assertFalse(self.p.labels)

    def test_restriction_replaces_only_its_own_hint_until_a_new_round(self):
        token = self.token()
        self.receive(TARGET, token, searching=True)
        self.receive(NEIGHBOR, token, searching=True)
        self.receive(TARGET, token, searching=True, restricted=True)
        self.receive(TARGET, token)
        self.p.advance(1)
        self.assertEqual(set(self.p.labels), {'honor_searching', 'honor_limited'})
        self.assertEqual(self.destinations(), [(BROADCAST, PORT)])
        self.p.scan(False)
        self.p.advance(25)
        self.assertFalse(self.p.labels)
        self.assertEqual(self.send.call_count, 1)

    def test_later_get_reuses_the_nameless_slot_even_at_capacity(self):
        search = picker.honor._Search(lambda: 1)
        search.sync(picker.LINK, 0)
        search.send(self.wire, 0, self.fail_if_unexpected, [picker.LINK])
        for address in [TARGET, NEIGHBOR] + [f'192.168.88.{i}' for i in range(20, 34)]:
            packet, _ = phone(address, search.token, named=False)
            search.receive(packet, address, 0.1, self.fail_if_unexpected)
        self.assertTrue(search.sync(picker.LINK, 5))
        search.send(self.wire, 5, self.fail_if_unexpected, [picker.LINK])
        for address in (TARGET, NEIGHBOR):
            packet, _ = phone(address, search.token, searching=True)
            search.receive(packet, address, 5.1, self.fail_if_unexpected)
        packet, _ = phone(NEIGHBOR, search.token, named=False)
        search.receive(packet, NEIGHBOR, 5.2, self.fail_if_unexpected)
        self.assertIn('honor_searching', search.visible)  # TARGET is still searching.
        self.assertEqual(len(search.sources), 16)
        self.assertFalse(search.phone_search)
        self.assertIsNone(search._next_recheck())
        self.assertFalse(search.sync(None, 6))
        self.assertFalse(search.visible)

    def test_get_only_sources_share_the_limit_and_yield_to_real_replies(self):
        search = picker.honor._Search(lambda: 1)
        search.sync(picker.LINK, 0)
        search.send(self.wire, 0, self.fail_if_unexpected, [picker.LINK])

        def observe(address, **options):
            packet, _ = phone(address, search.token, **options)
            search.receive(packet, address, 0.1, self.fail_if_unexpected)
            self.assertLessEqual(len(search.sources) + len(search.phone_search), 16)

        for i in range(20, 90):
            observe(f'192.168.88.{i}', searching=True)
        self.assertEqual(len(search.phone_search), 16)
        self.assertIsNone(search._next_recheck())
        observe(NEIGHBOR, restricted=True)
        observe(TARGET)
        self.assertEqual(len(search.phone_search), 14)
        self.assertEqual(search.sources[NEIGHBOR].scope, 'limited')
        self.assertEqual(search._next_recheck()[1], TARGET)
        self.assertFalse(search.sync(None, 1))
        self.assertFalse(search.phone_search or search.sources or search.visible)

    def fail_if_unexpected(self, code):
        self.assertIn(code, {'lan_honor_search', 'lan_honor_query', 'lan_honor_phone_search',
                             'lan_honor_response', 'lan_honor_limited', 'lan_honor_peer'})
