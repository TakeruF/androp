# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic K90 publication, ordinary picker, virtual time and memory-only UDP."""
import asyncio
import base64
from contextlib import ExitStack
import ipaddress
from pathlib import Path
import struct
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import native_discovery as native
import vendor_lan as lan


V4 = lan.LANAddress('en2', '10.2.0.2', ipaddress.ip_network('10.2.0.0/24'))
V6 = lan.LinkLocal('en2', 'fe80::2', 12)
OTHER = lan.LANAddress('en3', '10.3.0.2', ipaddress.ip_network('10.3.0.0/24'))
LYRA = b'\x0a_lyra-mdns\x04_udp\x05local\0'
MI = b'\x0b_mi-connect\x04_udp\x05local\0'
HELLO = b'DebugInfo={msg:hello, ifname:fixture, v4:null, v6:null}'
REPLY = HELLO.replace(b'hello', b'reply')


def question(service):
    return struct.pack('!6H', 0, 0, 1, 0, 0, 0) + service + struct.pack('!HH', 12, 1)


def record(owner, kind, data, ttl):
    return owner + struct.pack('!HHIH', kind, 1 if kind == 12 else 0x8001, ttl, len(data)) + data


def publication(port=4660, *, marker=HELLO, medium=256, share=True, device=1,
                ttl=120, service=LYRA, extras=(), other_txt=b'', flags=0x8400,
                instance_name=b'phone', host_name=b'host', addresses=(), srv_port=5353, txt_only=False):
    # Independent wire writer. One PTR answer, then SRV and TXT for the same
    # compressed instance. Transfer port is in AppData only. SRV stays 5353.
    body = struct.pack('!BBBI', 0, 0, device, 0)
    if port is not None:
        body += struct.pack('!BBBH', 10, 3, 1, port)
    if share:
        body += bytes.fromhex('010180 250100 250101')
    fields = [b'AppData=' + base64.b64encode(body)]
    if medium is not None:
        fields.append(b'MediumType=%d' % medium)
    fields.extend((b'CH=6', marker, b'TS=100', *extras))
    txt = b''.join(bytes([len(item)]) + item for item in fields)
    label = bytes([len(instance_name)]) + instance_name
    if txt_only:
        return struct.pack('!6H', 0, flags, 0, 1, 0, 0) + record(label + service, 16, txt, ttl)
    target = label + b'\xc0\x0c'
    ptr = record(service, 12, target, ttl)
    instance = struct.pack('!H', 0xc000 + 12 + len(ptr) - len(target))
    host = bytes([len(host_name)]) + host_name + b'\x05local\0'
    srv = record(instance, 33, struct.pack('!HHH', 0, 0, srv_port) + host, ttl)
    extra = b''.join(record(host, 28 if ':' in ip else 1, ipaddress.ip_address(ip).packed, ttl)
                     for ip in addresses)
    header = struct.pack('!6H', 0, flags, 0, 1, 0, 2 + len(addresses) + bool(other_txt))
    return header + ptr + srv + record(instance, 16, txt, ttl) + extra + other_txt


def sender(link, port):
    if link == V6:
        return ('fe80::8', port, 0, 12)
    return ('10.3.0.8' if link == OTHER else '10.2.0.8', port)


class MemoryLoop(asyncio.SelectorEventLoop):
    # asyncio normally opens a socketpair even with a synthetic selector.
    def _make_self_pipe(self): pass
    def _close_self_pipe(self): pass


class Datagram:
    def __init__(self, link):
        self.link = link
        self.inbox = asyncio.Queue()
        self.bound = None
        self.closed = False

    def __enter__(self): return self
    def __exit__(self, *args): self.closed = True
    def setsockopt(self, *args): pass
    def bind(self, address): self.bound = address


class Replay:
    def __init__(self, links=(V4,), *, beta=True, lyra_only=True):
        self.now = 0
        self.loop = MemoryLoop(selector=self)
        self.loop.time = lambda: self.now
        self.loop.sock_recvfrom = self.receive
        self.loop.sock_sendto = self.send
        self.at = self.loop.call_at
        self.links, self.beta = links, beta
        self.sent, self.codes, self.changes, self.sockets, self.errors = [], [], [], [], []
        self.listeners = {}
        self.loop.set_exception_handler(lambda loop, context: self.errors.append(context))
        self.reply = publication(5432, marker=REPLY)
        self.reply_source = None
        self.check_delay = 0
        self.check_error = None
        self.setup_delay = 0
        self.failed_send = None
        self.engine = SimpleNamespace(
            _observe_enabled=True, scan_enabled=True, discovering=True, _observer_sleep=False,
            _observer_handoffs=0, busy=False, lan_check=None, trial=None, huawei_enabled=True,
            trusted_only=False, launch=self.loop.create_task, scan_diagnostic=self.codes.append,
            publish_peers=lambda: self.changes.append(self.now))
        self.picker = native.NativeDiscovery(self.engine, None, lyra_only=lyra_only)

    def select(self, timeout):
        if timeout is None:
            raise AssertionError('no timer scheduled')
        self.now += timeout
        return ()

    def close(self): pass

    def socket(self, link):
        sock = Datagram(link)
        self.sockets.append(sock)
        return sock

    def udp(self, link, *, shared):
        if shared:
            raise AssertionError('direct reply socket must be exclusive')
        return self.socket(link)

    def listen(self, group, port, link):
        self.listeners[link] = self.socket(link)
        return self.listeners[link]

    async def snapshot(self, fn):
        if fn is not lan.interfaces:
            raise AssertionError('unexpected worker')
        if self.now > 114:
            if self.check_delay:
                await asyncio.sleep(self.check_delay)
            if self.check_error:
                raise self.check_error
        elif self.setup_delay:
            await asyncio.sleep(self.setup_delay)
        return list(self.links)

    async def receive(self, sock, size):
        item = await sock.inbox.get()
        if isinstance(item, OSError):
            raise item
        return item

    def inject(self, when, wire, link=V4, source=None):
        def deliver():
            sock = self.listeners[link]
            if sock.closed:
                raise AssertionError('arrival outside listening window')
            sock.inbox.put_nowait((wire, source or sender(link, 55084)))
        self.at(when, deliver)

    async def send(self, sock, wire, destination):
        self.sent.append((self.now, sock.link, sock.bound, destination, wire))
        if self.now == self.failed_send:
            raise PermissionError('fixture')
        if self.now >= 114.5 and wire == question(LYRA) and self.reply is not None:
            self.inject(self.now + .05, self.reply, sock.link, self.reply_source or sender(sock.link, 5353))
        return len(wire)

    def run(self, *, direct=False, unavailable=False):
        with ExitStack() as stack:
            stack.callback(self.loop.close)
            stack.enter_context(patch.object(lan, 'sys', SimpleNamespace(_androp_xiaomi_beta=self.beta)))
            stack.enter_context(patch.object(lan, 'interfaces', side_effect=AssertionError('real interface')))
            stack.enter_context(patch.object(asyncio, 'to_thread', self.snapshot))
            stack.enter_context(patch.object(lan, 'listener', self.listen))
            stack.enter_context(patch.object(lan, '_shared_udp', self.socket))
            stack.enter_context(patch.object(lan, '_udp', self.udp))
            stack.enter_context(patch.object(native, 'time', SimpleNamespace(monotonic=self.loop.time)))
            if direct:
                task = self.loop.create_task(lan.observe(120, families=('lyra',), active_lyra=True,
                                                         on_lyra=self.picker._found))
            else:
                if not self.picker._lyra_only:
                    self.engine.huawei_enabled = False  # keep the HONOR listener off
                self.picker.sync()
                task = self.picker._active['lyra']
            try:
                self.loop.run_until_complete(task)
            except asyncio.CancelledError:
                if not task.cancelled():
                    raise
            if (self.errors or any(not s.closed for s in self.sockets) or asyncio.all_tasks(self.loop)
                    or ('lan_lyra_unavailable' in self.codes) != unavailable):
                raise AssertionError((self.errors, self.codes))
            return [self.picker.select(row['id']) for row in self.picker.rows()]


class FinalQueryTests(unittest.TestCase):
    def test_last_publication_and_fresh_reply(self):
        for link, dest, local, scope in (
                (V4, ('224.0.0.251', 5353), (V4.address, 5353), 0),
                (V6, ('ff02::fb', 5353, 0, 12), (V6.address, 5353, 0, 12), 12)):
            with self.subTest(link=link):
                run = Replay((link,))
                for t in (114.5, 115.5, 118.5):
                    run.inject(t, publication(), link)
                rows = run.run()
                ephemeral = (link.address, 0, *local[2:])
                qu = question(LYRA)[:-2] + b'\x80\x01'
                regular = [(t + dt, link, ephemeral if q == qu else local, dest, q)
                           for t in range(0, 120, 20) for dt in (0, 2, 8, 14)
                           for q in (qu if dt == 2 else question(LYRA), question(MI))]
                self.assertEqual(len(run.sent), 49)
                self.assertEqual(run.sent, regular + [(119, link, local, dest, question(LYRA))])
                self.assertEqual((run.now, run.changes), (120, [119.05]))
                self.assertEqual(run.codes.count('lan_lyra_source_port_other'), 1)
                row, = rows
                self.assertEqual((row.host, row.interface, row.port, row.scope),
                                 (sender(link, 5353)[0], link.interface, 5432, scope))

    def test_no_hint_from_unrelated_expired_or_incomplete_records(self):
        debug = record(b'\x05other' + LYRA, 16, bytes([len(HELLO)]) + HELLO, 120)
        bad = [
            publication(marker=REPLY), publication(marker=b'X=' + HELLO),
            publication(marker=b'DebugInfo={msg:hello, ifname:'),
            publication(marker=REPLY, other_txt=debug), publication(extras=(REPLY,)),
            publication(service=MI), publication(share=False), publication(device=14),
            publication(ttl=0), publication(ttl=4), publication(flags=0x8600),
            publication(flags=0), publication()[:-1], publication() + b'\0',
            publication(medium=32), publication(medium=None), publication(extras=(b'MediumType=128',)),
            publication(None), publication(0), publication(1023), publication(65535),
            publication(srv_port=4660),
        ]
        for i, wire in enumerate(bad):
            with self.subTest(case=i):
                run = Replay()
                run.inject(115, wire)
                self.assertEqual(run.run(), [])
                self.assertEqual(len(run.sent), 48)

    def test_no_completion_from_hello_or_other_peer(self):
        for wire, source in (
                (None, None), (publication(marker=REPLY), sender(V4, 50000)),
                (publication(None, marker=REPLY), None), (publication(share=False), ('10.2.0.9', 5353)),
                (publication(medium=None), None), (publication(device=13), None),
                (publication(ttl=0), None), (publication()[:-1], None),
                (publication(), ('10.2.1.8', 5353)), (publication(), ('10.2.0.255', 5353))):
            with self.subTest(source=source, size=len(wire or b'')):
                run = Replay()
                run.reply, run.reply_source = wire, source
                run.inject(115, publication(1024, medium=128))
                run.inject(119.2, publication(None, marker=REPLY), source=sender(V4, 5353))
                run.inject(119.3, publication(65534, share=False), source=('10.2.0.9', 5353))
                self.assertEqual(run.run(), [])
                self.assertEqual((len(run.sent), run.changes), (49, []))
                self.assertNotIn('lan_lyra_peer', run.codes)

    def test_one_question_total_on_original_reader_only(self):
        run = Replay((V4, OTHER, V6))
        for i in range(30):
            run.inject(114.5 + .1 * i, publication(65534), (V6, OTHER, V4)[i % 3])
        row, = run.run()
        self.assertEqual(len(run.sent), 3 * 48 + 1)
        self.assertEqual(run.sent[-1][1], V6)
        self.assertEqual((row.interface, row.scope), ('en2', 12))

    def test_failed_final_send_is_never_retried_or_redirected(self):
        run = Replay((V4, V6))
        run.failed_send = 119
        run.inject(115, publication())
        run.inject(116, publication(), V6)
        run.inject(119.1, publication(), V6)
        self.assertEqual(run.run(), [])
        self.assertEqual((len(run.sent), run.now), (97, 120))
        self.assertEqual(run.sent[-1][1:], run.sent[0][1:])
        self.assertNotIn('fixture', str(run.codes))

    def test_packet_must_arrive_after_last_successful_round_and_before_check(self):
        for t in (15, 95, 105, 113.999, 114, 119, 119.5):
            with self.subTest(t=t):
                run = Replay()
                run.inject(t, publication())
                self.assertEqual(run.run(), [])
                self.assertEqual((len(run.sent), run.now), (48, 120))
        run = Replay()
        run.inject(118.999, publication(ttl=1))
        self.assertEqual(len(run.run()), 1)
        run = Replay()
        run.failed_send = 114
        run.inject(115, publication())
        self.assertEqual(run.run(), [])
        self.assertEqual(len(run.sent), 47)

    def test_off_link_local_ambiguous_or_wrong_scope_is_silent(self):
        for links, source in (
                ((V4,), (V4.address, 55084)), ((V4,), ('10.2.0.0', 55084)),
                ((V4,), ('10.2.0.255', 55084)), ((V4,), ('10.3.0.8', 55084)),
                ((V4,), sender(V4, 0)),
                ((V4, lan.LANAddress('en3', '10.2.0.3', V4.network)), sender(V4, 55084)),
                ((V6,), ('fe80::8', 55084, 0, 13)), ((V6,), ('fe80::8%en3', 55084, 0, 12)),
                ((V6,), ('fe80::2', 55084, 0, 12))):
            with self.subTest(source=source):
                run = Replay(links)
                run.inject(115, publication(), links[0], source)
                self.assertEqual(run.run(), [])
                self.assertEqual(len(run.sent), 48 * len(links))

    def test_route_change_or_failed_revalidation_never_falls_back(self):
        for changed in ((), (OTHER,), (V4, OTHER), (lan.LANAddress('en2', '10.2.0.6', V4.network),)):
            with self.subTest(links=changed):
                run = Replay()
                run.inject(115, publication())
                run.at(118, setattr, run, 'links', changed)
                self.assertEqual(run.run(), [])
                self.assertEqual(len(run.sent), 48)
        for error in (PermissionError('fixture'), subprocess.TimeoutExpired('fixture', 3)):
            run = Replay()
            run.check_error = error
            run.inject(115, publication())
            self.assertEqual(run.run(), [])
            self.assertEqual(len(run.sent), 48)
            self.assertNotIn('fixture', str(run.codes))

    def test_privacy_session_transfer_and_close_invalidate_pending_question(self):
        for key, value in (('discovering', False), ('_observer_sleep', True), ('_observer_handoffs', 1),
                           ('busy', True), ('trusted_only', True), ('huawei_enabled', False),
                           ('_observe_enabled', False), ('scan_enabled', False),
                           ('lan_check', SimpleNamespace(done=lambda: False))):
            with self.subTest(key=key):
                run = Replay()
                run.inject(115, publication())
                run.check_delay = .25
                run.at(119.1, setattr, run.engine, key, value)
                if key in ('discovering', '_observer_sleep'):
                    run.at(119.15, run.picker.sync)
                self.assertEqual(run.run(), [])
                self.assertEqual(len(run.sent), 48)
        run = Replay()
        run.inject(115, publication())
        for t, restricted in ((116, True), (117, False)):
            run.at(t, setattr, run.engine, 'trusted_only', restricted)
            run.at(t + .1, run.picker.sync)
        self.assertEqual(run.run(), [])
        self.assertEqual(len(run.sent), 48)

    def test_no_question_if_already_found_even_after_expiry_or_on_other_reader(self):
        for t in (1, 113, 117, 119.1):
            run = Replay((V4, OTHER))
            run.check_delay = .25
            run.inject(115, publication())
            run.inject(t, publication(marker=REPLY, ttl=1), OTHER, sender(OTHER, 5353))
            run.run()
            self.assertEqual((len(run.sent), run.changes), (96, [t]))

    def test_withdrawal_reader_loss_and_timeout(self):
        for event in ('goodbye', 'flush', 'lost', 'late', 'stalled'):
            with self.subTest(event=event):
                run = Replay()
                run.inject(115, publication())
                if event in ('goodbye', 'flush'):
                    change = publication(ttl=0) if event == 'goodbye' else publication(None)
                    run.inject(118, change, source=sender(V4, 5353))
                elif event == 'lost':
                    run.at(117, lambda: run.listeners[V4].inbox.put_nowait(OSError()))
                elif event == 'late':
                    run.check_delay = 2
                else:
                    run.at(118, setattr, run, 'now', 120)
                self.assertEqual(run.run(unavailable=event == 'lost'), [])
                self.assertEqual((len(run.sent), run.now), (48, 120))

    def test_distinct_public_withdrawal_preserves_only_the_original_question(self):
        for link, other in ((V4, ('10.2.0.9', 5353)), (V6, ('fe80::9', 5353, 0, 12))):
            for port, ttl in ((4660, 0), (None, 120)):
                for when in (118.75, 119.1):
                    with self.subTest(link=link, ttl=ttl, when=when):
                        run = Replay((link,))
                        run.check_delay = .25
                        run.inject(115, publication(addresses=('10.2.0.8', 'fe80::8')), link)
                        change = publication(port, ttl=ttl, marker=REPLY, instance_name=b'sibling',
                                             host_name=b'other', addresses=('10.2.0.9', 'fe80::9'))
                        run.inject(when, change, link, other)
                        rows = run.run()
                        self.assertEqual(len(run.sent), 49)
                        self.assertEqual(run.sent[-1], (119.25, *run.sent[0][1:]))
                        self.assertEqual(run.changes, [119.3])
                        row, = rows
                        self.assertEqual((row.host, row.port), (sender(link, 5353)[0], 5432))
                        for value in ('sibling', other[0], 'fixture'):
                            self.assertNotIn(value, str(run.codes))

    def test_overlap_or_incomplete_publication_still_cancels_during_recheck(self):
        other = ('10.2.0.9', 5353)
        distinct = dict(instance_name=b'sibling', host_name=b'other', marker=REPLY)
        for port, ttl in ((4660, 0), (None, 120)):
            def change(**options):
                return publication(port, ttl=ttl, **(distinct | options))

            for case, wire, source in (
                    ('source', change(), sender(V4, 5353)),
                    ('instance', change(instance_name=b'PHONE'), other),
                    ('host', change(host_name=b'HOST'), other),
                    ('address', change(addresses=('fe80::8',)), other),
                    ('original source advertised', change(addresses=('10.2.0.8',)), other),
                    ('advertised source', change(), ('10.2.0.7', 5353)),
                    ('missing srv', change(txt_only=True), other),
                    ('unknown srv', change(srv_port=4660), other),
                    ('ambiguous marker', change(extras=(HELLO,)), other),
                    ('different service', change(service=MI), other)):
                with self.subTest(case=case, ttl=ttl):
                    self.assertIsNotNone(lan.lyra_wlan_update(wire))
                    run = Replay()
                    run.check_delay = .25
                    run.inject(115, publication(addresses=('10.2.0.7', 'fe80::8')))
                    run.inject(119.1, wire, source=source)
                    self.assertEqual(run.run(), [])
                    self.assertEqual((len(run.sent), run.changes), (48, []))

    def test_unrelated_update_cannot_replace_the_trigger_or_override_a_later_goodbye(self):
        run = Replay((V6, OTHER))
        run.inject(115, publication(), V6)
        run.inject(116, publication(None, marker=REPLY, instance_name=b'other', host_name=b'else'),
                   V6, ('fe80::9', 5353, 0, 12))
        run.inject(118, publication(), OTHER)
        run.check_delay = .25
        # Different names, same normalized IPv6 source as the original HELLO.
        run.inject(119.1, publication(ttl=0, marker=REPLY, instance_name=b'new', host_name=b'newhost'),
                   V6, ('fe80:0:0:0:0:0:0:8%en2', 5353, 0, 12))
        self.assertEqual(run.run(), [])
        self.assertEqual((len(run.sent), run.changes), (96, []))

    def test_only_ordinary_xiaomi_picker_and_original_deadline(self):
        for beta, only, direct, expected in ((False, True, False, 24), (True, True, True, 8),
                                             (False, False, False, 4)):
            run = Replay(beta=beta, lyra_only=only)
            run.inject(115 if only else 15, publication())
            self.assertEqual(run.run(direct=direct), [])
            self.assertEqual(len(run.sent), expected)
        run = Replay()
        run.setup_delay = .25
        run.inject(115, publication())
        self.assertEqual(len(run.run()), 1)
        self.assertEqual((run.sent[-1][0], run.now), (119, 120))

    def test_stalled_earlier_window_cannot_push_the_next_wait_beyond_120(self):
        run = Replay()
        run.reply = None
        run.at(79, setattr, run, 'now', 110)
        self.assertEqual(run.run(), [])
        self.assertEqual(run.now, 120)
        self.assertLess(run.sent[-1][0], 120)

    def test_response_deadline_is_exclusive_even_if_the_arrival_was_queued_first(self):
        for t in (119.999, 120):
            run = Replay()
            run.reply = None
            run.inject(115, publication())
            run.inject(t, publication(5600, marker=REPLY), source=sender(V4, 5353))
            self.assertEqual(len(run.run()), int(t < 120))
            self.assertEqual(run.now, 120)

    def test_final_window_setup_consumes_existing_budget(self):
        run = Replay()

        def record_code(code):
            run.codes.append(code)
            if code == 'lan_lyra_search_retry' and run.now == 100:
                run.now += .25

        run.engine.scan_diagnostic = record_code
        run.inject(115, publication())
        self.assertEqual(len(run.run()), 1)
        self.assertEqual((run.sent[-1][0], run.now), (119, 120))


if __name__ == '__main__':
    def offline(event, args):
        if event.startswith(('socket.', 'subprocess.', 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.system')):
            raise AssertionError(event)

    sys.addaudithook(offline)
    unittest.main()
