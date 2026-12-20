# SPDX-License-Identifier: GPL-3.0-only
"""QU milestones in the ordinary picker, using only virtual time and memory UDP."""
import sys
import unittest
from unittest.mock import patch

if __package__:
    from .test_lyra_direct_reply import DirectReplay, MI, QM, QU, V4, V6, fixture, lan, reply
else:
    from test_lyra_direct_reply import DirectReplay, MI, QM, QU, V4, V6, fixture, lan, reply


SENT = 'lan_lyra_qu_sent'
REPLY = 'lan_lyra_qu_reply'
CANDIDATE = 'lan_lyra_qu_candidate'
UNAVAILABLE = 'lan_lyra_qu_unavailable'


def window(run, **options):
    """Capture add() before the engine's separate per-session de-duplication."""
    observe = lan.observe

    def capture(*args, **kwargs):
        return observe(*args, **(kwargs | {'on_result': run.codes.append} | options))

    with patch.object(lan, 'observe', capture):
        run.run(direct=True)
    return [code for code in run.codes if code.startswith('lan_lyra_qu_')]


class DirectDiagnosticsTests(unittest.TestCase):
    def test_distinct_milestones_and_no_identifiers(self):
        for link in (V4, V6):
            with self.subTest(link=link):
                run = DirectReplay((link,))
                src = fixture.sender(link, 5353)
                # A valid reply header does not establish a withdrawable candidate.
                incomplete = reply().replace(b'CH=6', b'CH=x')
                wire = reply(instance_name=b'private-example')
                run.arrivals = [(.1, (incomplete, src)), (.2, (wire, src)), (.3, (wire, src))]
                events = []
                window(run, on_result=lambda code: events.append((run.now, code)))
                self.assertEqual(events, [(0, 'lan_lyra_listening'), (0, 'lan_lyra_search'),
                                          (2, SENT), (2.1, REPLY), (2.2, CANDIDATE)])
                self.assertEqual(run.changes, [2.2])
                self.assertEqual([wire for *_, wire in run.sent], [QM, MI, QU, MI, QM, MI, QM, MI])

    def test_reply_alone_does_not_promote_a_peer(self):
        run = DirectReplay()
        run.arrivals = [(.1, (wire, fixture.sender(V4, 5353))) for wire in
                        (reply(txt_only=True), reply(share=False), reply(device=14), reply(ttl=0))]
        self.assertEqual(window(run), [SENT, REPLY])
        self.assertEqual(run.changes, [])

    def test_wrong_source_scope_or_header_is_silent(self):
        for link, rejected in (
                (V4, [(V4.address, 5353), ('10.3.0.9', 5353), ('10.2.0.255', 5353)]),
                (V6, [(V6.address, 5353, 0, 12), ('fe80::8', 5353, 0, 14)])):
            with self.subTest(link=link):
                run = DirectReplay((link,))
                wire = reply()
                run.arrivals = [(.1, (wire, src)) for src in rejected + [fixture.sender(link, 5354)]]
                bad = [b'', wire[:11], wire[:12], wire.ljust(9001, b'x'), b'\0\1' + wire[2:],
                       QU, reply(flags=0x8600), reply(flags=0x8c00), reply(flags=0x8401),
                       wire[:6] + b'\xff\xff' + wire[8:]]
                run.arrivals += [(.2, (packet, fixture.sender(link, 5353))) for packet in bad]
                self.assertEqual(window(run), [SENT])
                self.assertEqual(run.changes, [])

    def test_only_setup_or_send_failure_reports_unavailable(self):
        for failure, expected in (('setup', [UNAVAILABLE]), ('send', [UNAVAILABLE]),
                                  ('stall', []), ('receive', [SENT]), (None, [SENT])):
            with self.subTest(failure=failure):
                run = DirectReplay()
                run.failure = failure
                if failure == 'receive':
                    run.arrivals = [(.1, OSError('private-example'))]
                self.assertEqual(window(run), expected)
                self.assertEqual(run.codes, ['lan_lyra_listening', 'lan_lyra_search', *expected])
                self.assertEqual([wire for *_, wire in run.sent],
                                 [QM, MI, QM if failure == 'setup' else QU, MI, QM, MI, QM, MI])

    def test_expiry_packet_budget_and_cancellation(self):
        valid = (reply(), fixture.sender(V4, 5353))
        for delay, count, expected in ((1.999, 31, [SENT, REPLY, CANDIDATE]),
                                       (2, 0, [SENT]), (.25, 32, [SENT])):
            run = DirectReplay()
            run.arrivals = [(.1, (b'', valid[1]))] * count + [(delay, valid)]
            self.assertEqual(window(run), expected)
        for failure in ('stall', None):
            run = DirectReplay()
            run.failure = failure
            run.arrivals = [(.5, valid)]
            run.at(2.25, setattr, run.engine, 'discovering', False)
            run.at(2.25, run.picker.sync)
            run.run()
            self.assertEqual(run.codes, ['lan_lyra_listening', 'lan_lyra_search'] +
                             ([] if failure else [SENT]))
            self.assertEqual(run.changes, [])

    def test_cancel_from_reply_callback_stops_candidate(self):
        run = DirectReplay()
        run.arrivals = [(.1, (reply(), fixture.sender(V4, 5353)))]

        def record(code):
            run.codes.append(code)
            if code == REPLY:
                run.engine.discovering = False
                run.picker.sync()

        run.engine.scan_diagnostic = record
        run.run()
        self.assertEqual(run.codes, ['lan_lyra_listening', 'lan_lyra_search', SENT, REPLY])
        self.assertEqual(run.changes, [])

    def test_late_send_completion_or_error_is_silent(self):
        for error in (False, True):
            run = DirectReplay()

            async def delayed(sock, wire, destination):
                result = await run.send(sock, wire, destination)
                if wire == QU:
                    run.now += 2  # The send finishes before the timeout callback can run.
                    if error:
                        raise OSError('private-example')
                return result

            run.loop.sock_sendto = delayed
            self.assertEqual(window(run), [])
            self.assertFalse(run.reads)

    def test_multiple_links_share_the_window_budget(self):
        run = DirectReplay((V4, V6))
        self.assertEqual(window(run), [SENT])
        self.assertEqual(len(run.direct), 2)

    def test_no_qu_events_outside_ordinary_beta_picker(self):
        for options in ({'active_lyra': False}, {'trace': lambda _: None}, {'on_lyra': None}, {}):
            run = DirectReplay(beta=bool(options))
            self.assertEqual(window(run, **options), [])
            self.assertFalse(run.direct)


if __name__ == '__main__':
    def offline(event, args):
        if event.startswith(('socket.', 'subprocess.', 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.system')):
            raise AssertionError(event)

    sys.addaudithook(offline)
    unittest.main()
