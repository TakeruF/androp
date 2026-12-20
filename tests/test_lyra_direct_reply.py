# SPDX-License-Identifier: GPL-3.0-only
"""Only in-memory datagrams. No group replies unless explicitly injected."""
import asyncio
from itertools import product
import socket
import struct
import sys
import unittest
from unittest.mock import patch

if __package__:
    from . import test_lyra_final_query as fixture
    from .test_lyra_bye import goodbye, without_field, without_timestamp
else:
    import test_lyra_final_query as fixture
    from test_lyra_bye import goodbye, without_field, without_timestamp

lan = fixture.lan
V4, V6 = fixture.V4, fixture.V6
QU = fixture.question(fixture.LYRA)[:-2] + b'\x80\x01'
QM, MI = map(fixture.question, (fixture.LYRA, fixture.MI))


def reply(**kwargs):
    return fixture.publication(marker=fixture.REPLY, **kwargs)


class DirectReplay(fixture.Replay):
    def __init__(self, links=(V4,), **kwargs):
        super().__init__(links, **kwargs)
        self.reply = None  # Disable the final-query fixture’s automatic multicast answer.
        self.direct = []
        self.arrivals = []
        self.reads = []
        self.failure = None

    async def send(self, sock, wire, destination):
        await super().send(sock, wire, destination)
        if wire == QU:
            self.direct.append(sock)
            if self.failure == 'send':
                raise OSError('fixture')
            if self.failure == 'stall':
                await asyncio.sleep(10)
            if len(self.direct) == 1:
                for delay, item in self.arrivals:
                    self.at(self.now + delay, sock.inbox.put_nowait, item)
        return len(wire)

    async def receive(self, sock, size):
        if sock in self.direct:
            self.reads.append((self.now, size))
        return await super().receive(sock, size)

    def udp(self, link, *, shared):
        if self.failure == 'setup':
            raise OSError('fixture')
        return super().udp(link, shared=shared)


class DirectReplyTests(unittest.TestCase):
    def test_only_direct_reply_reaches_normal_picker(self):
        for link, scope in ((V4, 0), (V6, 12)):
            with self.subTest(link=link):
                run = DirectReplay((link,))
                src = fixture.sender(link, 5353)
                run.arrivals = [(.25, (reply(), src)), (.5, (reply(), src))]
                observed = []
                run.at(3, lambda: observed.extend(run.picker.select(r['id']) for r in run.picker.rows()))
                self.assertEqual(run.run(), [])  # Even this reply expires before the 120 s scan ends.
                row, = observed
                self.assertEqual((row.host, row.port, row.interface, row.scope),
                                 (src[0], 4660, link.interface, scope))
                self.assertEqual(run.changes, [2.25])
                self.assertEqual(len(run.direct), 6)
                self.assertTrue(all(s.bound == (link.address, 0, *src[2:]) for s in run.direct))
                self.assertEqual([wire for *_, wire in run.sent], [QM, MI, QU, MI, QM, MI, QM, MI] * 6)
                self.assertEqual(run.now, 120)

    def test_no_reuse_or_wildcard_on_direct_socket(self):
        for link in (V4, V6):
            with patch.object(socket, 'socket') as factory, patch.object(lan, 'bind_interface') as bind:
                sock = lan._udp(link, shared=False)
                dest = lan._bind_query(sock, link, 0)
                extra = (0, 12) if link == V6 else ()
                self.assertEqual(dest, (('ff02::fb' if extra else '224.0.0.251'), 5353, *extra))
                sock.bind.assert_called_once_with((link.address, 0, *extra))
                sock.setblocking.assert_called_once_with(False)
                self.assertFalse(any(c.args[0] == socket.SOL_SOCKET for c in sock.setsockopt.call_args_list))
                if extra:
                    sock.setsockopt.assert_any_call(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, 12)
                else:
                    bind.assert_called_once_with(sock, link.interface)

    def test_reject_incomplete_ambiguous_or_unrelated_replies(self):
        wire = reply()
        ptr = 12 + len(fixture.LYRA)
        srv = ptr + 10 + len(b'\x05phone\xc0\x0c')
        txt = srv + 12 + 6 + len(b'\x04host\x05local\0')
        bad = [wire[:2], wire[:-1], wire + b'x', b'\0\1' + wire[2:], fixture.publication(),
               reply(service=fixture.MI), reply(txt_only=True), reply(medium=None), reply(medium=512),
               reply(share=False), reply(device=14), reply(flags=0x8600), reply(ttl=0),
               reply(srv_port=4660), reply(extras=(fixture.REPLY,)), reply(port=None),
               reply(port=1023), reply(port=65535), reply(other_txt=fixture.record(
                   b'\x05other' + fixture.LYRA, 16, b'\x03x=1', 120)),
               wire[:txt] + b'\x05other\xc0\x0c' + wire[txt + 2:],
               wire[:ptr + 2] + b'\x80\x01' + wire[ptr + 4:],
               wire[:ptr + 4] + bytes(4) + wire[ptr + 8:],
               wire[:srv + 6] + bytes(4) + wire[srv + 10:]]
        bad.extend(without_field(packet, b'CH=6') for packet in (
            fixture.publication(), reply(txt_only=True), reply(medium=None), reply(share=False),
            reply(extras=(fixture.REPLY,)), wire.replace(b'TS=100', b'TS=abc')))
        run = DirectReplay()
        run.arrivals = [(.1, (packet, fixture.sender(V4, 5353))) for packet in bad]
        run.run()
        self.assertGreater(len(run.reads), len(bad))
        self.assertEqual(run.changes, [])
        self.assertNotIn('lan_lyra_peer', run.codes)

    def test_only_direct_replies_require_a_withdrawable_sdk_record(self):
        src = fixture.sender(V4, 5353)
        for case, wire in (
                ('missing TS', without_timestamp(reply())),
                ('invalid TS', reply().replace(b'TS=100', b'TS=abc')),
                ('duplicate TS', reply(extras=(b'TS=101',))),
                ('invalid CH', reply().replace(b'CH=6', b'CH=x')),
                ('duplicate CH', reply(extras=(b'CH=0',))),
                ('missing CH and TS', without_field(without_timestamp(reply()), b'CH=6')),
                ('duplicate TS without CH', without_field(reply(extras=(b'TS=100',)), b'CH=6')),
                ('extra field without CH', without_field(reply(extras=(b'x=1',)), b'CH=6'))):
            with self.subTest(case=case):
                run = DirectReplay()
                run.arrivals = [(.1, (wire, src))]
                run.inject(2.2, without_timestamp(goodbye()), source=src)
                run.inject(8.25, wire, source=src)  # Same TXT after the next QM.
                run.run()
                self.assertEqual(run.changes, [8.25])

    def test_one_reply_after_qu_or_qm_requires_matching_channel_for_bye(self):
        def variants(wire):
            return {None: without_field(wire, b'CH=6'), 0: wire.replace(b'CH=6', b'CH=0'), 6: wire}

        src = fixture.sender(V4, 5353)
        for (t, question), bye in product(((2, QU), (8, QM)), (goodbye(), without_timestamp(goodbye()))):
            for channel, wire in variants(reply()).items():
                with self.subTest(query='QU' if question == QU else 'QM', channel=channel,
                                  timestamp=bye.endswith(b'TS=100')):
                    run = DirectReplay()
                    if question == QU:
                        run.arrivals = [(.1, (wire, src))]
                    else:
                        run.inject(t + .1, wire, source=src)
                    byes = variants(bye)
                    matching = byes.pop(channel)
                    for other in byes.values():
                        run.inject(t + .2, other, source=src)
                    run.inject(t + .5, matching, source=src)
                    states = []

                    def sample():
                        states.append([run.picker.select(r['id']) is not None for r in run.picker.rows()])

                    for delay in (.15, .3, .51, 1.49, 1.51):
                        run.at(t + delay, sample)
                    run.run()
                    self.assertIn((t, question), [(when, q) for when, *_, q in run.sent])
                    self.assertEqual(states, [[True], [True], [False], [False], []])
                    self.assertEqual(run.changes, [t + .1, t + 1.5])

    def test_direct_retry_then_group_bye_blocks_selection_before_removal(self):
        src = fixture.sender(V4, 5353)
        for bye in (goodbye(), without_timestamp(goodbye())):
            with self.subTest(timestamp=bye.endswith(b'TS=100')):
                run = DirectReplay()
                wire = reply().replace(b'CH=6', b'CH=0')
                run.arrivals = [(.1, (wire, src)), (.2, (wire, src)),
                                (.75, (without_timestamp(wire), src))]  # Cannot undo the bye.
                run.inject(2.5, bye.replace(b'CH=6', b'CH=0'), source=src)
                states = []

                def sample():
                    states.append([run.picker.select(r['id']) is not None for r in run.picker.rows()])

                for t in (2.25, 2.51, 3.49, 3.51):
                    run.at(t, sample)
                run.run()
                self.assertEqual(states, [[True], [False], [False], []])
                self.assertEqual(run.changes, [2.1, 3.5])

    def test_source_scope_and_reader_loss(self):
        for link, sources in (
                (V4, [(V4.address, 5353), ('10.2.0.0', 5353), ('10.2.0.255', 5353),
                      ('10.3.0.8', 5353), fixture.sender(V4, 55084)]),
                (V6, [(V6.address, 5353, 0, 12), ('fe80::8', 5353, 0, 13),
                      ('fe80::8%en3', 5353, 0, 12), ('2001:db8::5', 5353, 0, 12)])):
            run = DirectReplay((link,))
            run.arrivals = [(.25, (reply(), src)) for src in sources]
            run.at(2.5, lambda: run.listeners[link].inbox.put_nowait(OSError()))
            run.arrivals.append((.75, (reply(), fixture.sender(link, 5353))))
            run.run(unavailable=True)
            self.assertEqual(run.changes, [])
        run = DirectReplay((V4, lan.LANAddress('en3', '10.2.0.3', V4.network)))
        run.arrivals = [(.1, (reply(), fixture.sender(V4, 5353)))]
        run.run()
        self.assertEqual(run.changes, [])

    def test_timeout_budget_and_packet_limit(self):
        valid = (reply(), fixture.sender(V4, 5353))
        for n, delay, accepted in ((0, 1.999, True), (0, 2, False), (0, 2.001, False),
                                   (31, .2, True), (32, .2, False)):
            with self.subTest(n=n, delay=delay):
                run = DirectReplay()
                run.arrivals = [(.1, (b'', valid[1]))] * n + [(delay, valid)]
                states = []
                for t in (3.99, 4.01):
                    run.at(t, lambda: states.append(run.direct[0].closed))
                run.run()
                self.assertEqual(states, [n >= 31, True])
                self.assertEqual(run.changes, [2 + delay] if accepted else [])
                self.assertLessEqual(sum(t < 4 for t, _ in run.reads), 32)
                self.assertTrue(all(size == 9001 for _, size in run.reads))

    def test_min_ttl_and_group_goodbye_are_shared_with_picker(self):
        for goodbye in (False, True):
            run = DirectReplay()
            src = fixture.sender(V4, 5353)
            wire = bytearray(reply(port=1024, medium=128))
            struct.pack_into('!I', wire, 12 + len(fixture.LYRA) + 4, 5)
            run.arrivals = [(.25, (bytes(wire), src))]
            if goodbye:
                run.inject(3, reply(port=1024, medium=128, ttl=0), source=src)
            counts = []
            for t in (2.75, 4.5, 7.25):
                run.at(t, lambda: counts.append(len(run.picker.rows())))
            run.run()
            self.assertEqual(counts, [1, int(not goodbye), 0])

    def test_setup_send_and_receive_errors_do_not_stop_qm(self):
        for error in ('setup', 'send', 'receive', 'stall'):
            with self.subTest(error=error):
                run = DirectReplay()
                run.failure = error
                run.arrivals = [(.1, OSError('fixture'))]
                run.inject(10, reply(port=65534), source=fixture.sender(V4, 5353))
                run.run()
                self.assertEqual(run.changes, [10])
                self.assertEqual([t for t, *_ in run.sent],
                                 [t + dt for t in range(0, 120, 20) for dt in (0, 0, 2, 2, 8, 8, 14, 14)])
                self.assertEqual([q for *_, q in run.sent[:8]],
                                 [QM, MI, QM if error == 'setup' else QU, MI, QM, MI, QM, MI])
                self.assertNotIn('fixture', str(run.codes))

    def test_original_deadline_and_group_duplicates(self):
        src = fixture.sender(V4, 5353)
        for delay in (.999, 1):
            run = DirectReplay()
            run.setup_delay = 17  # Only the last second of the first window remains at QU.
            run.arrivals = [(delay, (reply(), src))]
            run.run()
            self.assertEqual(run.changes, [19 + delay] if delay < 1 else [])
            self.assertEqual(run.now, 120)
        run = DirectReplay()
        run.arrivals = [(.25, (reply(), src))]
        run.inject(2.5, reply(), source=src)
        run.run()
        self.assertEqual(run.changes, [2.25])

    def test_diagnostics_and_passive_observers_never_request_direct_replies(self):
        original = lan.observe
        for options in ({'trace': lambda _: None}, {'on_lyra': None}, {'active_lyra': False}):
            run = DirectReplay()
            def observe(*args, **kwargs):
                return original(*args, **(kwargs | options))
            with patch.object(lan, 'observe', observe):
                run.run(direct=True)
            self.assertEqual([q for *_, q in run.sent], [QM, MI] * (4 if 'active_lyra' not in options else 0))
            self.assertFalse(run.direct)

    def test_cancel_closes_pending_socket_and_classic_keeps_qm(self):
        for flag in ('discovering', 'scan_enabled', '_observe_enabled'):
            run = DirectReplay()
            run.arrivals = [(.5, (reply(), fixture.sender(V4, 5353)))]
            run.at(2.25, setattr, run.engine, flag, False)
            run.at(2.25, run.picker.sync)
            run.run()
            self.assertEqual((run.now, run.changes, len(run.direct)), (2.25, [], 1))
        run = DirectReplay(beta=False)
        run.run()
        self.assertEqual([q for *_, q in run.sent], [QM, MI] * 12)
        self.assertTrue(all(local[1] == 5353 for _, _, local, _, _ in run.sent))


if __name__ == '__main__':
    def offline(event, args):
        if event.startswith(('socket.', 'subprocess.', 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.system')):
            raise AssertionError(event)

    sys.addaudithook(offline)
    unittest.main()
