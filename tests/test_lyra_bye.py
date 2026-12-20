# SPDX-License-Identifier: GPL-3.0-only
"""Replay Xiaomi TXT envelopes in the ordinary picker, entirely in memory."""
import struct
import unittest
from unittest.mock import Mock, patch

if __package__:
    from .test_lyra_cache_updates import UNRELATED
    from .test_lyra_final_query import HELLO, REPLY, MI, publication
    from .test_lyra_withdrawal import LyraPickerFixture, OTHER, timing
else:
    from test_lyra_cache_updates import UNRELATED
    from test_lyra_final_query import HELLO, REPLY, MI, publication
    from test_lyra_withdrawal import LyraPickerFixture, OTHER, timing

BYE = HELLO.replace(b'hello', b'bye')


def goodbye(**options):
    return publication(marker=BYE, ttl=0, **options)


def without_field(wire, field):
    start = wire.index(b'AppData=') - 1
    entry = bytes([len(field)]) + field
    assert wire[start:].count(entry) == 1
    body = wire[start:].replace(entry, b'')
    return wire[:start - 2] + struct.pack('!H', len(body)) + body


def without_timestamp(wire):
    assert wire.endswith(b'\x06TS=100')
    return without_field(wire, b'TS=100')


class LyraByeTests(LyraPickerFixture):
    def handle(self):
        row, = self.picker.rows()
        return row['id']

    def test_reply_still_requires_reselection_then_bye_blocks_immediately(self):
        self.inject(publication())
        first = self.handle()
        reply = publication(marker=REPLY)
        self.inject(reply)
        second = self.handle()
        self.assertNotEqual(first, second)
        self.assertIsNone(self.picker.select(first))
        self.inject(reply)
        self.assertEqual(self.handle(), second)
        self.inject(goodbye())
        self.assertIsNone(self.picker.select(second))
        self.advance(.75)
        self.inject(goodbye())
        self.assertEqual(self.handle(), second)
        self.advance(.25)
        self.assertEqual(self.picker.rows(), [])
        self.inject(reply)
        self.assertNotIn(self.handle(), (first, second))
        self.assertIsNotNone(self.picker.select(self.handle()))

    def test_omitted_timestamp_and_exact_rescue_across_search_windows(self):
        for marker, medium in ((HELLO, 128), (REPLY, 256)):
            with self.subTest(marker=marker):
                live = publication(marker=marker, medium=medium)
                bye = without_timestamp(goodbye(medium=medium))
                self.inject(live)
                handle = self.handle()
                self.advance(19.5)
                self.inject(bye)
                self.assertIsNone(self.picker.select(handle))
                self.advance(.75)
                self.inject(live)
                self.advance(.25)
                self.assertIsNotNone(self.picker.select(handle))
                self.inject(bye)
                self.advance(1)
                self.assertFalse(self.picker.rows())

    def test_mixed_refresh_keeps_prior_bye_match_even_during_grace(self):
        for rescue, bye in ((False, goodbye()), (True, without_timestamp(goodbye()))):
            with self.subTest(rescue=rescue):
                self.inject(publication())
                handle = self.handle()
                if rescue:
                    self.inject(bye)
                    self.assertIsNone(self.picker.select(handle))
                self.advance(.25)
                self.inject(publication(other_txt=UNRELATED))
                self.assertIsNotNone(self.picker.select(handle))
                self.inject(bye)
                self.assertIsNone(self.picker.select(handle))
                self.advance(.75)
                self.assertEqual(self.handle(), handle)
                self.advance(.25)
                self.assertFalse(self.picker.rows())

    def test_bye_evidence_expires_with_its_owner_even_if_alias_survives(self):
        dual = publication(other_txt=publication(service=MI, txt_only=True)[12:])
        self.inject(publication())
        handle = self.handle()
        self.inject(dual)
        self.inject(publication(service=MI, ttl=8))
        self.inject(goodbye())
        self.assertEqual(self.picker.select(handle).expires, 108)
        self.advance(1)
        # Adding Lyra back in a mixed packet cannot recover its expired tags.
        self.inject(dual)
        self.inject(publication(service=MI, ttl=0))
        self.inject(goodbye())
        self.advance(1)
        self.assertIsNotNone(self.picker.select(handle))

    def test_changed_txt_requires_single_refresh_for_bye_without_ts(self):
        self.inject(publication())
        old = self.handle()
        bye = without_timestamp(goodbye())
        self.inject(bye)
        self.advance(.25)
        self.inject(publication(other_txt=UNRELATED).replace(b'TS=100', b'TS=101'))
        new = self.handle()
        self.assertNotEqual(new, old)
        self.assertIsNone(self.picker.select(old))
        self.inject(bye)
        self.assertIsNotNone(self.picker.select(new))
        self.inject(publication().replace(b'TS=100', b'TS=101'))
        self.inject(goodbye())  # Explicit stale TS.
        self.assertIsNotNone(self.picker.select(new))
        self.inject(bye)  # Indistinguishable from a new legitimate withdrawal.
        self.assertIsNone(self.picker.select(new))
        self.advance(1)
        self.assertFalse(self.picker.rows())

    def test_bye_requires_the_same_channel_including_absence(self):
        bye = without_timestamp(goodbye())
        zero = bye.replace(b'CH=6', b'CH=0')
        omitted = without_field(bye, b'CH=6')
        self.inject(publication().replace(b'CH=6', b'CH=0'))
        handle = self.handle()
        self.inject(omitted)
        self.inject(bye)
        self.assertIsNotNone(self.picker.select(handle))
        self.inject(zero)
        self.assertIsNone(self.picker.select(handle))
        self.inject(without_field(publication(), b'CH=6'))
        new = self.handle()
        self.assertNotEqual(new, handle)
        self.inject(zero)
        self.inject(bye)
        self.assertIsNotNone(self.picker.select(new))
        self.inject(omitted)
        self.assertIsNone(self.picker.select(new))
        self.advance(1)
        self.assertFalse(self.picker.rows())

    def test_omitted_channel_does_not_relax_other_bye_fields(self):
        self.inject(without_field(publication(marker=REPLY), b'CH=6'))
        handle = self.handle()
        for wire in (goodbye(instance_name=b'other'), goodbye(port=4661), goodbye(medium=128),
                     goodbye().replace(b'fixture', b'another'), goodbye().replace(b'TS=100', b'TS=101'),
                     goodbye().replace(b'TS=100', b'TS=abc'), goodbye(extras=(b'TS=100',)),
                     goodbye(extras=(b'x=1',)), goodbye(extras=(BYE,))):
            self.inject(without_field(wire, b'CH=6'))
            self.assertIsNotNone(self.picker.select(handle))
        self.inject(without_field(goodbye(), b'CH=6'))
        self.assertIsNone(self.picker.select(handle))

    def test_no_cross_source_or_cross_scope_and_no_ttl_extension(self):
        for peer, link in ((timing.PEER4, timing.LAN), (OTHER, timing.LAN),
                           (timing.PEER6, timing.LINK)):
            self.inject(publication(ttl=1 if peer == timing.PEER4 else 60), peer, link)
        first, second, third = self.picker.rows()
        self.advance(.75)
        self.inject(goodbye())
        self.assertIsNone(self.picker.select(first['id']))
        self.advance(.25)
        self.assertEqual(self.picker.rows(), [second, third])
        self.inject(goodbye(), timing.PEER6, timing.LINK)
        self.assertIsNone(self.picker.select(third['id']))
        self.assertEqual(self.picker.select(second['id']).expires, 160)

    def test_ambiguous_or_different_goodbyes_leave_current_handle_untouched(self):
        self.inject(publication(marker=REPLY))
        handle = self.handle()
        self.inject(goodbye(), (timing.PEER4[0], 5354))
        self.inject(goodbye(), ('192.168.2.3', 5353))
        replacement = publication(port=4661, marker=REPLY, txt_only=True)[12:]
        for wire in (goodbye(port=4661), goodbye(medium=128), goodbye(device=2),
                     goodbye(share=False), goodbye(instance_name=b'other'), goodbye(service=MI),
                     goodbye(flags=0x8000), goodbye(other_txt=replacement),
                     goodbye(flags=0x8600), goodbye(flags=0), goodbye()[:-1], goodbye() + b'!',
                     goodbye(extras=(b'TS=101',)), goodbye(extras=(BYE,)),
                     goodbye().replace(b'CH=6', b'CH=7'), goodbye().replace(b'TS=100', b'TS=101'),
                     goodbye().replace(b'fixture', b'another'), goodbye().replace(b'bye', b'byE'),
                     publication(marker=HELLO, ttl=0), publication(marker=BYE, ttl=1)):
            self.inject(wire)
            self.assertIsNotNone(self.picker.select(handle))
        self.advance(1)
        self.assertEqual(self.picker.select(handle).expires, 160)

    def test_ordinary_send_during_grace_requires_reselection_before_preparation(self):
        from engine import Engine, t

        model = self.picker.engine
        model.native_discovery = self.picker
        model.peers = {}
        model.update = Mock()
        model.start_outgoing = Mock(return_value=False)
        self.inject(publication(marker=REPLY))
        handle = self.handle()
        with patch('engine.emit'):
            self.net.run_async(Engine.send(model, handle, ['synthetic.txt']))
        model.start_outgoing.assert_called_once()
        model.start_outgoing.reset_mock()
        model.update.reset_mock()
        self.inject(without_timestamp(goodbye()))
        self.assertEqual(self.handle(), handle)
        with patch('engine.emit'), patch('lyra_transfer.LyraKCP.connect') as dial:
            self.net.run_async(Engine.send(model, handle, ['synthetic.txt']))
        model.start_outgoing.assert_not_called()
        dial.assert_not_called()
        self.assertEqual(model.update.call_args.args[1], 'failed')
        self.assertEqual(model.update.call_args.kwargs['detail'],
                         t('Choose Xiaomi Share again on this Wi-Fi.', '请在同一 Wi-Fi 下重新选择小米互传设备。'))

    def test_bye_cannot_create_a_route_or_override_a_changed_offer(self):
        self.inject(goodbye())
        self.inject(publication(marker=BYE, ttl=120))
        self.assertFalse(self.picker.rows())
        self.inject(publication())
        old = self.handle()
        self.inject(goodbye())
        self.inject(publication(port=4661, marker=REPLY))
        new = self.handle()
        self.inject(without_timestamp(goodbye()))
        self.advance(1)
        self.assertIsNone(self.picker.select(old))
        self.assertEqual(self.picker.select(new).port, 4661)


if __name__ == '__main__':
    unittest.main()
