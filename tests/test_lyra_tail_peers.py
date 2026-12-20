# SPDX-License-Identifier: GPL-3.0-only
"""Independent K90 publications after the last regular round of the ordinary picker."""
import asyncio
from itertools import permutations
from pathlib import Path
import struct
import sys
import unittest

if __package__:
    from .test_lyra_final_query import LYRA, OTHER, REPLY, V4, V6, Replay, publication, question
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_lyra_final_query import LYRA, OTHER, REPLY, V4, V6, Replay, publication, question


def source(n, link, port):
    if link == V6:
        return (f'fe80::{n:x}', port, 0, link.index)
    return (str(link.network[n]), port)


def phone(n, **fields):
    defaults = dict(instance_name=b'phone%d' % n, host_name=b'host%d' % n,
                    addresses=(source(n, V4, 0)[0], source(n, V6, 0)[0]))
    return publication(**(defaults | fields))


def desktop(n, **fields):
    # Use the fixture's marker slot for MediumType. anDrop Mac has no DebugInfo.
    defaults = dict(device=14, medium=None, marker=b'MediumType=128',
                    instance_name=b'abcdf123', host_name=b'androp-abcdf123',
                    addresses=(source(n, V4, 0)[0],))
    return publication(**(defaults | fields))


def split_records(wire, answers):
    # Change only the section boundary, preserving all owners and RDATA.
    total = sum(struct.unpack_from('!3H', wire, 6))
    return wire[:6] + struct.pack('!3H', answers, 0, total - answers) + wire[12:]


def hello(run, when, n, link=V4, *, udp=55084, **fields):
    run.inject(when, phone(n, **fields), link, source(n, link, udp))


def retire(run, when, n, link=V4, *, flush=False, **fields):
    change = dict(port=None) if flush else dict(ttl=0)
    run.inject(when, phone(n, marker=REPLY, **change, **fields), link, source(n, link, 5353))


class TailPeerTests(unittest.TestCase):
    def check_tail(self, run, *expected):
        self.assertEqual(len(run.sent), 48 * len(run.links) + len(expected))
        self.assertCountEqual([(t, link, wire) for t, link, _, _, wire in run.sent if t > 114],
                              [(119 + run.check_delay, link, question(LYRA)) for link in expected])
        self.assertEqual(run.now, 120)

    def test_three_phones_in_every_order_only_last_survivor_answers(self):
        for link in (V4, V6):
            for order in permutations((8, 9, 10)):
                with self.subTest(link=link, order=order):
                    run = Replay((link,))
                    for i, n in enumerate(order):
                        for t in (114.5, 115.5, 118.5):
                            hello(run, t + .1 * i, n, link)
                    retire(run, 118.8, 8, link)
                    retire(run, 118.9, 9, link, flush=True)
                    run.reply = phone(10, port=5432, marker=REPLY)
                    run.reply_source = source(10, link, 5353)
                    rows = run.run()
                    self.check_tail(run, link)
                    self.assertEqual(run.changes, [119.05])
                    self.assertEqual(len(rows), 1)
                    row, = rows
                    self.assertEqual((row.host, row.port), (run.reply_source[0], 5432))

    def test_ownership_and_expiry_are_rechecked_after_snapshot_wait(self):
        for ttl, withdraw, expected in ((1, False, ()), (2, False, (V4,)), (2, True, ())):
            with self.subTest(ttl=ttl, withdraw=withdraw):
                run = Replay()
                run.reply = None
                run.check_delay = .25
                hello(run, 115, 8)
                hello(run, 118.25, 9, ttl=ttl)
                retire(run, 119.1, 8, flush=True)
                if withdraw:
                    retire(run, 119.2, 9)
                self.assertEqual(run.run(), [])
                self.check_tail(run, *expected)

    def test_update_replaces_lifetime_without_creating_a_second_phone(self):
        for first, second, expected in ((120, 2, ()), (5, 120, (V4,)), (120, 3, (V4,))):
            with self.subTest(first=first, second=second):
                run = Replay()
                run.reply = None
                hello(run, 114.25, 8, ttl=first)
                hello(run, 117, 8, ttl=second, udp=55085, port=5432)
                run.check_delay = .25
                self.assertEqual(run.run(), [])
                self.check_tail(run, *expected)

    def test_overlapping_names_or_addresses_do_not_leave_a_spare_trigger(self):
        for overlap in (dict(host_name=b'HOST8'), dict(instance_name=b'PHONE8'),
                        dict(addresses=('fe80::8',)), dict(addresses=('10.2.0.8',))):
            for gone in (8, 9):
                with self.subTest(overlap=overlap, gone=gone):
                    run = Replay()
                    hello(run, 115, 8)
                    hello(run, 116, 9, **overlap)
                    retire(run, 118, gone)
                    self.assertEqual(run.run(), [])
                    self.check_tail(run)

    def test_unscoped_withdrawal_cancels_only_its_reader(self):
        run = Replay((V4, V6))
        run.reply = None
        hello(run, 115, 8)
        hello(run, 116, 9)
        hello(run, 117, 10, V6)
        retire(run, 118, 8, txt_only=True)
        self.assertEqual(run.run(), [])
        self.check_tail(run, V6)

    def test_desktop_replacement_only_retires_a_hello_with_cache_flush(self):
        for flush, expected in ((True, ()), (False, (V4,))):
            run = Replay()
            run.reply = None
            hello(run, 115, 8)
            hello(run, 116, 9)
            retire(run, 117, 8)
            wire = phone(9, device=14, marker=REPLY)
            if not flush:
                wire = wire.replace(b'\x00\x10\x80\x01', b'\x00\x10\x00\x01', 1)
            run.inject(118, wire, V4, source(9, V4, 5353))
            self.assertEqual(run.run(), [])
            self.assertIn('lan_lyra_type_excluded', run.codes)
            self.check_tail(run, *expected)

    def test_distinct_desktop_flush_without_debug_info_preserves_phone(self):
        for link, when, delay in ((V4, 118.9, 0), (V4, 119.1, .25), (V6, 119.1, .25)):
            with self.subTest(link=link, when=when):
                run = Replay((V4, V6))
                run.check_delay = delay
                hello(run, 115, 8, link)
                hello(run, 116, 9, link)
                retire(run, 118, 8, link, flush=True)
                sender = source(55, link, 5353)
                run.inject(when, desktop(55, addresses=(sender[0],)), link, sender)
                run.reply = phone(9, marker=REPLY, port=4910)
                run.reply_source = source(9, link, 5353)
                rows = run.run()
                self.check_tail(run, link)
                self.assertIn('lan_lyra_type_excluded', run.codes)
                self.assertEqual(run.changes, [119 + delay + .05])
                self.assertEqual(len(rows), 1)
                row, = rows
                self.assertEqual((row.host, row.port), (run.reply_source[0], 4910))

    def test_desktop_flush_without_debug_info_retires_only_overlapping_hellos(self):
        for n, fields in ((8, {}), (55, dict(host_name=b'HOST8')), (55, dict(instance_name=b'PHONE8')),
                          (55, dict(addresses=('10.2.0.55', 'fe80::8')))):
            for expected in ((), (V4,)):
                with self.subTest(sender=n, fields=fields, expected=expected):
                    run = Replay()
                    run.reply = None
                    hello(run, 115, 8)
                    if expected:
                        hello(run, 116, 9)
                    run.inject(118, desktop(n, **fields), V4, source(n, V4, 5353))
                    self.assertEqual(run.run(), [])
                    self.check_tail(run, *expected)

    def test_only_source_matched_desktop_flush_may_vary_answer_count(self):
        for answers in (0, 2, 3, 4):
            for n in (55, 56):
                with self.subTest(answers=answers, advertised=n):
                    run = Replay()
                    run.reply = None
                    hello(run, 115, 8)
                    run.inject(118, split_records(desktop(n), answers), V4, source(55, V4, 5353))
                    self.assertEqual(run.run(), [])
                    expected = (V4,) if answers and n == 55 else ()
                    self.check_tail(run, *expected)
        for n, port, wire in ((8, 55084, phone(8)), (55, 5353, phone(55, ttl=0, marker=REPLY)),
                              (55, 5353, phone(55, port=None, marker=REPLY))):
            with self.subTest(port=port, size=len(wire)):
                run = Replay()
                if port == 5353:
                    hello(run, 115, 8)
                run.inject(118, split_records(wire, 3), V4, source(n, V4, port))
                self.assertEqual(run.run(), [])
                self.check_tail(run)

    def test_inconclusive_desktop_update_still_cancels_its_reader(self):
        for fields in (dict(txt_only=True), dict(addresses=()), dict(addresses=('10.2.0.56',)),
                       dict(srv_port=4910), dict(extras=(b'DebugInfo=invalid',)),
                       dict(ttl=0), dict(port=None)):
            with self.subTest(fields=fields):
                run = Replay((V4, V6))
                run.reply = None
                hello(run, 115, 8)
                hello(run, 116, 9, V6)
                run.inject(118, desktop(55, **fields), V4, source(55, V4, 5353))
                self.assertEqual(run.run(), [])
                self.check_tail(run, V6)

    def test_desktop_flush_cannot_start_or_restore_a_question(self):
        for prior in ('none', 'withdrawn', 'missing marker'):
            with self.subTest(prior=prior):
                run = Replay()
                if prior == 'withdrawn':
                    hello(run, 115, 8)
                    retire(run, 117, 8)
                elif prior == 'missing marker':
                    hello(run, 115, 8, medium=None, marker=b'MediumType=128')
                run.inject(118, desktop(55), V4, source(55, V4, 5353))
                self.assertEqual(run.run(), [])
                self.assertFalse(run.changes)
                self.check_tail(run)

    def test_distinct_readers_and_repetitions_share_one_check(self):
        run = Replay((V4, OTHER, V6))
        run.reply = None
        run.check_delay = .125
        for i, link in enumerate(run.links):
            for t in (115, 118):
                hello(run, t + .1 * i, 8 + i, link)
                hello(run, t + .1 * i + .01, 11 + i, link)
        retire(run, 118.5, 8)
        retire(run, 118.6, 9, OTHER, flush=True)
        retire(run, 118.7, 12, OTHER)
        self.assertEqual(run.run(), [])
        self.check_tail(run, V4, V6)
        self.assertFalse(run.changes)

    def test_failure_on_one_reader_never_redirects_or_retries_another(self):
        for lost, expected in ((True, (V6,)), (False, (V4, V6))):
            run = Replay((V4, V6, OTHER))
            run.reply = None
            hello(run, 115, 8)
            hello(run, 116, 9, V6)
            if lost:
                run.at(118, lambda: run.listeners[V4].inbox.put_nowait(OSError()))
            else:
                run.failed_send = 119  # Count attempts, including the failed send.
            self.assertEqual(run.run(), [])
            self.check_tail(run, *expected)

    def test_withdrawal_during_another_readers_send_is_final(self):
        run = Replay((V4, V6))
        run.reply = None
        hello(run, 115, 8)
        hello(run, 116, 9, V6)
        retire(run, 119.1, 9, V6)

        async def delayed(sock, wire, dest):
            size = await run.send(sock, wire, dest)
            if run.now == 119:
                await asyncio.sleep(.25)
            return size

        run.loop.sock_sendto = delayed
        self.assertEqual(run.run(), [])
        self.check_tail(run, V4)

    def test_missing_or_split_5353_reply_cannot_borrow_from_hellos(self):
        for link in (V4, V6):
            run = Replay((link,))
            run.reply = None
            hello(run, 115, 8, link)
            hello(run, 116, 9, link)
            retire(run, 118, 8, link)
            run.inject(119.1, phone(9, port=None, marker=REPLY), link, source(9, link, 5353))
            run.inject(119.2, phone(8, share=False, marker=REPLY), link, source(8, link, 5353))
            run.inject(119.3, phone(9, marker=REPLY), link, source(9, link, 55084))
            self.assertEqual(run.run(), [])
            self.check_tail(run, link)
            self.assertFalse(run.changes)

    def test_bounded_admission_reuses_vacancies_and_never_evicts_the_first(self):
        for survivor, expected in ((8, (V4,)), (23, (V4,)), (24, ()), (25, (V4,))):
            with self.subTest(survivor=survivor):
                run = Replay()
                run.reply = None
                for i in range(32):
                    hello(run, 114.1 + i * .01, 8, port=4660 + i)
                for n in range(9, 25):  # 16 slots including phone 8, no space for 24.
                    hello(run, 115 + n * .01, n)
                for n in range(8, 24):
                    if n != survivor:
                        retire(run, 116 + n * .01, n)
                if survivor == 25:
                    hello(run, 118, 25)
                self.assertEqual(run.run(), [])
                self.check_tail(run, *expected)

    def test_changing_aliases_cannot_grow_one_publication_without_limit(self):
        for names, expected in ((3, (V4,)), (4, ())):
            run = Replay()
            run.reply = None
            # One constant sender, four new tags per publication. The fourth
            # would exceed the 15-tag limit and cannot justify a question.
            for i in range(names):
                run.inject(115 + i, phone(30 + i), V4, source(8, V4, 55084))
            self.assertEqual(run.run(), [])
            self.check_tail(run, *expected)

    def test_stopping_with_several_triggers_during_recheck_sends_nothing(self):
        run = Replay((V4, V6))
        run.check_delay = .25
        hello(run, 115, 8)
        hello(run, 116, 9)
        hello(run, 117, 10, V6)
        run.at(119.1, setattr, run.engine, 'discovering', False)
        run.at(119.15, run.picker.sync)
        self.assertEqual(run.run(), [])
        self.assertEqual((len(run.sent), run.now), (96, 119.15))


if __name__ == '__main__':
    def offline(event, args):
        if event.startswith(('socket.', 'subprocess.', 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.system')):
            raise AssertionError(event)

    sys.addaudithook(offline)
    unittest.main()
