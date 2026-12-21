# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the real approval and receive paths on an isolated in-memory link."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import ipaddress
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

if __package__:
    from . import test_lyra_night_order as fixture
else:
    import test_lyra_night_order as fixture

engine, rx, tx = fixture.engine, fixture.rx, fixture.tx
proto, offer, packet, stream = fixture.proto, fixture.offer, fixture.packet, fixture.stream
JOB, TAG = fixture.JOB, fixture.TAG
from network_routes import LANAddress
from received_files import quarantine_value


def item(name=b"doc.pdf", size=13, tag=TAG, mime=b"application/pdf", extra=b""):
    return proto((1, name), (2, size), (3, tag), (5, mime), (6, 123), (7, 456)) + extra


def manifest(*items):
    body = proto((1, 1), (2, b"Fixture"), (3, JOB), *((5, raw) for raw in items))
    return proto((1, 1), (2, body))


def start(tag=TAG, name=b"doc.pdf", size=13, sid=19):
    return tx.frame(3, tx.integer(0, 3), tx.integer(1, sid), tx.length(2, size),
                    tx.node(5, 3, b""), tx.node(5, 4, name), tx.node(5, 5, tag))


def finish(job=JOB, request=1):
    return packet(4, proto((1, 7), (2, proto((1, request), (2, job)))))


class Receive(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def share(self, envelope, *, serial=1, timeout=4, service=fixture.APPLE):
        # Supply synthetic links and decision commands. Let the receiver
        # check the route, visibility, consent, content and publication.
        link = LANAddress("en7", "192.168.42.1", ipaddress.ip_network("192.168.42.0/24"))
        self.links = [link]
        left, right = fixture.pair()
        self.receiver = right
        right.close, right.drain = Mock(), AsyncMock()
        self.reader = asyncio.StreamReader()
        self.cipher = AESGCM(AESGCM.generate_key(128))
        self.events, self.states = [], []
        self.session = dict(id="fixture", direction="receive", protocol="lyra", central="")
        self.model = engine.Engine()
        self.model.session = self.session

        class Client(fixture.PhoneSender):
            destination = service

        @asynccontextmanager
        async def memory_lane(*args):
            yield self.reader, self.cipher

        def record(event, **data):
            if event == "transfer":
                self.states.append(data["state"])
            if event in ("transfer", "diagnostic"):
                self.events.append(data)

        with (tempfile.TemporaryDirectory() as directory,
              patch.object(rx, "interfaces", return_value=self.links),
              patch.object(rx, "tcp_lane", memory_lane),
              patch.object(engine, "emit", record)):
            self.dest = Path(directory)
            self.model.destination = directory
            async with asyncio.timeout(timeout):
                self.task = asyncio.create_task(rx.receive(
                    self.model, record, link, "192.168.42.2", "01020304", right, self.session))
                try:
                    phone = await Client.open(left)
                    # PR #4 omits the destination echo. The encrypted request
                    # still has to match the exact destination selected above.
                    self.assertEqual(phone.negotiated, {1: 10000, 2: 48, 5: b""})
                    async with tx.control(phone) as self.peer:
                        await self.peer.send(packet(serial, envelope))
                        self.inbox = left.inbox
                        yield
                        await self.task
                        self.assertTrue(self.inbox.empty(), "unexpected extra reply")
                        self.assertFalse(self.model.decisions)
                        self.assertIsNone(self.model.session)
                        right.close.assert_called_once()
                        self.assertLessEqual(self.states.count("request"), 1)
                        if "complete" not in self.states:
                            self.assertEqual(list(self.dest.iterdir()), [])
                        else:
                            right.drain.assert_awaited_once()
                finally:
                    self.task.cancel()
                    await asyncio.gather(self.task, return_exceptions=True)

    async def wait_request(self):
        while not self.model.decisions and not self.task.done():
            await asyncio.sleep(0)
        self.assertEqual(self.states, ["verifying", "request"])
        self.assertTrue(self.inbox.empty())
        self.assertFalse(list(self.dest.iterdir()))
        self.assertEqual(list(self.model.decisions), ["fixture"])

    async def decide(self, accepted):
        await self.wait_request()
        await self.model.command(dict(command="decision", id="fixture", accept=accepted))
        self.assertEqual(await self.peer.message(2), {1: 1, 3: int(not accepted)})

    async def response(self, branch):
        while self.inbox.empty() and not self.task.done():
            await asyncio.sleep(0)
        self.assertFalse(self.inbox.empty(), (self.states, self.events[-3:]))
        return await self.peer.receive(branch)

    async def transfer(self, content, *, header=None, sid=19, serial=2):
        await self.peer.send(stream() if header is None else header)
        for branch, status in ((4, 2), (5, 1)):
            data = await self.response(branch)
            self.assertEqual(tuple(tx.number(data, n) for n in range(3)), (serial, sid, status))
            if branch == 4:
                for offset in range(0, len(content), tx.CHUNK):
                    chunk = content[offset:offset + tx.CHUNK]
                    self.reader.feed_data(tx.encode_chunk(self.cipher, sid, offset, chunk))
                self.reader.feed_data(tx.encode_chunk(self.cipher, sid, len(content), b""))
                serial += 1

    async def complete(self, expected):
        self.assertEqual([p for p in self.dest.iterdir() if p.is_file()], [])
        await self.peer.send(finish())
        await self.task
        self.assertEqual(self.states[-1], "complete", self.events[-3:])
        self.assertEqual(await self.peer.message(8), {1: 1})
        self.assertEqual(self.states.count("complete"), 1)
        self.assertEqual({p.name for p in self.dest.iterdir()}, set(expected))
        record = next(e for e in self.events if e.get("state") == "complete")
        self.assertEqual(record["count"], len(expected))
        self.assertEqual(record["completed"], sum(map(len, expected.values())))
        self.assertEqual(len(record["files"]), len(expected))
        for entry in record["files"]:
            path = Path(entry["path"])
            self.assertEqual(path.parent, self.dest.resolve())
            data = expected[path.name]
            self.assertEqual(path.read_bytes(), data)
            self.assertEqual(entry["bytes"], len(data))
            self.assertEqual(entry["sha256"], hashlib.sha256(data).hexdigest())
            self.assertTrue(int(quarantine_value(path).split(b";")[0], 16) & 3)

    async def test_direct(self):
        async with self.share(offer()):
            await self.decide(True)
            await self.transfer(b"anDropFixture")
            await self.complete({"doc.pdf": b"anDropFixture"})

    async def test_repeat(self):
        for n in (13, 0, tx.CHUNK, tx.CHUNK + 1):
            with self.subTest(size=n):
                data = (bytes(range(256)) * (n // 256 + 1))[:n]
                initial = offer(size=n)
                async with self.share(initial):
                    await self.decide(True)
                    await self.peer.send(packet(2, initial))
                    await self.transfer(data)
                    await self.complete({"doc.pdf": data})

    async def test_repeat_is_scoped_to_apple_document_path(self):
        body = fixture.fields(offer())[2]
        for initial, destination in (
                (offer(), fixture.ANDROID),
                (offer() + proto((3, 1)), fixture.APPLE),
                (offer() + tx.pb((3, 0)), fixture.APPLE),
                (proto((1, 1), (2, body + proto((4, b"preview")))), fixture.APPLE),
                (proto((1, 1), (2, body + proto((6, b"wifi")))), fixture.APPLE),
                (proto((1, 1), (2, body + proto((7, b"other")))), fixture.APPLE),
                (manifest(item(extra=proto((8, b"preview")))), fixture.APPLE),
                (manifest(item(extra=proto((10, proto((1, b"preview")))))), fixture.APPLE),
                (manifest(item(), item(b"two.jpg", tag=b"2", mime=b"IMAGE/JPEG")), fixture.APPLE),
                (offer(mime=b""), fixture.APPLE), (offer(mime=b"*/*"), fixture.APPLE),
                (offer(mime=b"audio/mp4"), fixture.APPLE)):
            with self.subTest(destination=destination, initial=initial[-24:]):
                async with self.share(initial, service=destination):
                    await self.decide(True)
                    await self.peer.send(packet(2, initial))
                    await self.peer.send(stream())
                    self.reader.feed_eof()
                    await self.task
                    self.assertEqual(self.states[-1], "failed")
        # The other destination still works with the normal direct start.
        async with self.share(offer(), service=fixture.ANDROID):
            await self.decide(True)
            await self.transfer(b"anDropFixture")
            await self.complete({"doc.pdf": b"anDropFixture"})

    async def test_last_serial_pair_does_not_wrap(self):
        body = fixture.fields(offer(name=b"note.txt", mime=b"text/plain"))[2]
        initial = proto((1, 1), (2, body + proto((7, b"android.intent.action.SEND"))))
        for serial in (0xfffffffe, 0xffffffff):
            with self.subTest(serial=serial):
                async with self.share(initial, serial=serial):
                    await self.decide(True)
                    await self.peer.send(packet((serial + 1) & 0xffffffff, initial))
                    if serial == 0xffffffff:
                        await self.task
                        self.assertEqual(self.states[-1], "failed")
                    else:
                        await self.transfer(b"anDropFixture", header=start(name=b"note.txt"))
                        await self.complete({"note.txt": b"anDropFixture"})

    async def test_changed_offer(self):
        for update in (dict(name=b"other.pdf"), dict(size=14), dict(job=b"other"),
                       dict(request=2), dict(mime=b"text/plain")):
            with self.subTest(update=update):
                async with self.share(offer()):
                    await self.decide(True)
                    await self.peer.send(packet(2, offer(**update)))
                    await self.peer.send(stream())
                    await self.task
                    self.assertEqual(self.states[-1], "failed")

    async def test_envelope_and_manifest_bytes_must_match(self):
        # Equal decoded fields with different order must also fail.
        body = fixture.fields(offer())[2]
        variants = [proto((2, body), (1, 1)), offer() + proto((3, 1)),
                    offer() + proto((1, 1)), offer()[:-1],
                    manifest(item(tag=b"other")), manifest(item(extra=proto((8, b"x")))),
                    manifest(item(extra=proto((4, b"0" * 64)))),
                    manifest(item(), item(b"two.pdf", tag=b"2"))]
        for i, second in enumerate(variants):
            with self.subTest(case=i):
                async with self.share(offer()):
                    await self.decide(True)
                    await self.peer.send(packet(2, second))
                    await self.peer.send(stream())
                    await self.task
                    self.assertEqual(self.states[-1], "failed")

    async def test_only_one_repeat_then_valid_stream(self):
        envelope = offer()
        repeated = packet(2, envelope)
        payload, flag = tx.node(5, 1, envelope), tx.node(1, 2, b"\0")
        for trace in ((repeated, packet(3, envelope)), (repeated, repeated),
                      (finish(),), (repeated, finish()), (repeated, tx.frame(4)),
                      (packet(1, envelope),), (packet(3, envelope),),
                      (tx.frame(2, payload, flag),),
                      (tx.frame(2, payload, tx.integer(0, 2), flag),),
                      (tx.frame(2, tx.integer(0, 2), payload, flag, tx.integer(3, 0)),),
                      (tx.frame(2, tx.integer(0, 2), payload, payload, flag),),
                      (tx.frame(2, tx.length(0, 2), payload, flag),),
                      (tx.frame(2, tx.integer(0, 2), payload, tx.node(1, 2, b"\1")),),
                      (repeated, start(tag=b"other")), (repeated, start(name=b"other.pdf")),
                      (repeated, start(size=14)), (repeated, stream()[:-1])):
            with self.subTest(case=trace[-1][:32]):
                async with self.share(envelope):
                    await self.decide(True)
                    for raw in trace:
                        await self.peer.send(raw)
                    await self.peer.send(stream())
                    await self.task
                    self.assertEqual(self.states[-1], "failed")

    async def test_reject_ambiguous_initial_offer_before_prompt(self):
        for initial in (offer() + proto((1, 1)), manifest(item(extra=proto((3, b"x")))),
                        manifest(item(extra=proto((2, 13)))), manifest(item(), item()),
                        offer(name=b"../bad"), manifest(item(size=0, extra=tx.pb((2, rx.MAX_BYTES + 1)))),
                        proto((1, 1), (2, fixture.fields(offer())[2] + proto((3, JOB))))):
            with self.subTest(initial=initial[:20]):
                async with self.share(initial):
                    await self.task
                    self.assertEqual(self.states, ["verifying", "failed"])

    async def test_preapproval_frame_cannot_become_repeat(self):
        async with self.share(offer()):
            await self.wait_request()
            await self.peer.send(packet(2, offer()))
            await asyncio.sleep(0)
            await self.decide(True)
            await self.peer.send(stream())
            await self.task
            self.assertEqual(self.states[-1], "failed")

    async def test_repeat_after_peer_reads_approval_during_write(self):
        # Keep the approval write on the stack until the peer has read it
        # and the original reader has actually returned the second offer.
        pair = fixture.pair
        read_repeat, resume = asyncio.Event(), asyncio.Event()
        order = []

        def link():
            phone, mac = pair()
            send, receive = mac.send, mac.receive

            async def write(raw):
                await send(raw)
                if order == ["decision"]:
                    order.append("written")
                    await resume.wait()
                    order.append("returned")

            async def read():
                raw = await receive()
                if order and order[-1] == "peer accepted":
                    order.append("read repeat")
                    read_repeat.set()
                return raw

            mac.send, mac.receive = write, read
            return phone, mac

        with patch.object(fixture, "pair", link):
            async with self.share(offer()):
                await self.wait_request()
                order.append("decision")
                await self.decide(True)
                order.append("peer accepted")
                await self.peer.send(packet(2, offer()))
                await read_repeat.wait()
                self.assertTrue(self.inbox.empty())
                self.assertFalse(list(self.dest.glob("doc.pdf")))
                resume.set()
                await self.transfer(b"anDropFixture")
                await self.complete({"doc.pdf": b"anDropFixture"})
                self.assertEqual(order, ["decision", "written", "peer accepted",
                                         "read repeat", "returned"])

    async def test_repeat_after_decision_but_before_approval_write(self):
        # Force the decision and verification to finish, then queue the
        # repeat immediately before the approval reaches the transport.
        async with self.share(offer()):
            await self.wait_request()
            write = tx.LyraChannel.send
            injected = False

            async def before_write(channel, raw):
                nonlocal injected
                if tx.parse_frame(raw)[0] == 2 and channel is not self.peer.channel:
                    self.assertFalse(injected)
                    self.assertTrue(self.inbox.empty())
                    self.assertFalse(self.model.decisions)
                    injected = True
                    await self.peer.send(packet(2, offer()))
                await write(channel, raw)

            with patch.object(tx.LyraChannel, "send", before_write):
                await self.decide(True)
                self.assertTrue(injected)
                await self.peer.send(stream())
                self.reader.feed_eof()
                await self.task
                self.assertEqual(self.states[-1], "failed")
                self.assertTrue(self.inbox.empty())

    async def test_reoffer_cannot_continue_after_consent_or_route_changes(self):
        for revoke in ("cancel", "session", "visibility", "route"):
            with self.subTest(change=revoke):
                async with self.share(offer()):
                    await self.decide(True)
                    if revoke == "cancel":
                        self.session["cancel_requested"] = True
                    elif revoke == "session":
                        self.model.session = None
                    elif revoke == "visibility":
                        self.model.trusted_only = True
                    else:
                        self.links.clear()
                    await self.peer.send(packet(2, offer()))
                    await self.peer.send(stream())
                    self.reader.feed_eof()
                    await self.task
                    self.assertTrue(self.inbox.empty(), "unexpected stream acknowledgement")
                    self.assertEqual(self.states[-1], "failed" if revoke == "route" else "cancelled")

    async def test_cancel_between_repeat_and_first_header(self):
        async with self.share(offer()):
            await self.decide(True)
            # The pending reader is already waiting for the re-offer. Observe
            # the next read so cancellation happens while waiting for branch 3.
            waiting = asyncio.Event()
            receive = self.receiver.receive

            async def next_read():
                waiting.set()
                return await receive()

            with patch.object(self.receiver, "receive", next_read):
                await self.peer.send(packet(2, offer()))
                await waiting.wait()
                self.session["cancel_requested"] = True
                await self.peer.send(stream())
                self.reader.feed_eof()
                await self.task
            self.assertTrue(self.inbox.empty())
            self.assertEqual(self.states[-1], "cancelled")

    async def test_decline_wrong_decision_and_expired_prompt(self):
        async with self.share(offer()):
            await self.wait_request()
            await self.model.command(dict(command="decision", id="another", accept=True))
            self.assertFalse(self.model.decisions["fixture"].done())
            await self.peer.send(packet(2, offer()))
            await self.decide(False)
            await self.task
            self.assertEqual(self.states[-1], "declined")
        async with self.share(offer(), timeout=40):
            await self.wait_request()
            await self.jump(29)
            await self.task
            self.assertEqual(self.states[-1], "declined")
            self.assertEqual(await self.peer.message(2), {1: 1, 3: 1})
            self.assertTrue(self.timed_out("approval"))

    def timed_out(self, step):
        return any(e.get("lan_step") == step and e.get("lan_outcome") == "timeout"
                   for e in self.events)

    async def jump(self, seconds):
        # Advance only this test's event loop, preserving the real timeout callbacks.
        loop = asyncio.get_running_loop()
        now = loop.time
        self.enterContext(patch.object(loop, "slow_callback_duration", 100))
        self.enterContext(patch.object(loop, "time", lambda: now() + seconds))
        for _ in range(8):
            await asyncio.sleep(0)

    async def test_repeat_does_not_restart_deadline(self):
        async with self.share(offer(), serial=7, timeout=60):
            await self.decide(True)
            await self.jump(20)
            await self.peer.send(packet(8, offer()))
            for _ in range(5):
                await asyncio.sleep(0)
            self.assertFalse(self.task.done())
            self.assertTrue(self.inbox.empty())
            await self.jump(11)
            self.assertTrue(self.task.done())
            self.assertEqual(self.states[-1], "failed")
            self.assertTrue(self.timed_out("lyra_stream"))

    async def test_peer_declines_on_either_read(self):
        for tag in (3, 4, 5):
            for repeat in (False, True):
                with self.subTest(tag=tag, repeat=repeat):
                    async with self.share(offer()):
                        await self.decide(True)
                        if repeat:
                            await self.peer.send(packet(2, offer()))
                        await self.peer.send(packet(3, proto((1, tag))))
                        await self.task
                        self.assertEqual(self.states[-1], "declined")

    async def test_visibility_and_route_rechecked_before_publish(self):
        for revoke in ("trusted_only", "scan_enabled", "_observer_sleep", "cancel", "route", "destination"):
            with self.subTest(change=revoke):
                async with self.share(offer()):
                    await self.decide(True)
                    await self.peer.send(packet(2, offer()))
                    await self.transfer(b"anDropFixture")
                    if revoke == "route":
                        self.links.clear()
                    elif revoke == "cancel":
                        self.session["cancel_requested"] = True
                    elif revoke == "destination":
                        self.model.destination = str(self.dest / "changed")
                    else:
                        setattr(self.model, revoke, revoke != "scan_enabled")
                    await self.peer.send(finish())
                    await self.task
                    self.assertEqual(self.states[-1], "failed" if revoke == "route" else "cancelled")

    async def test_wrong_completion_job_or_late_offer_discards_stage(self):
        for last in (finish(b"other"), packet(3, offer())):
            async with self.share(offer()):
                await self.decide(True)
                await self.peer.send(packet(2, offer()))
                await self.transfer(b"anDropFixture")
                await self.peer.send(last)
                await self.task
                self.assertEqual(self.states[-1], "failed")

    async def test_stale_completion_cannot_take_over_after_repeat(self):
        async with self.share(offer()):
            await self.decide(True)
            await self.peer.send(packet(2, offer()))
            await self.transfer(b"anDropFixture")
            await self.peer.send(finish(request=99))
            await self.complete({"doc.pdf": b"anDropFixture"})

    async def test_stale_completion_does_not_extend_receipt_deadline(self):
        async with self.share(offer(), timeout=90):
            await self.decide(True)
            await self.peer.send(packet(2, offer()))
            await self.transfer(b"anDropFixture")
            await self.jump(40)
            await self.peer.send(finish(request=99))
            await self.jump(1)
            self.assertFalse(self.task.done())
            self.assertTrue(self.inbox.empty())
            self.assertFalse((self.dest / "doc.pdf").exists())
            await self.jump(20)
            self.assertTrue(self.task.done())
            self.assertTrue(self.timed_out("receipt"))
            self.assertEqual(self.states[-1], "failed")

    async def test_repeat_does_not_change_final_id_or_mask_cancellation(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                async with self.share(offer()):
                    await self.decide(True)
                    await self.peer.send(packet(2, offer()))
                    await self.transfer(b"anDropFixture")
                    await self.peer.send(finish(request=2))
                    if cancel:
                        await self.peer.send(packet(5, proto((1, 3))))
                    await self.task
                    if cancel:
                        self.assertEqual(self.states[-1], "declined")
                    else:
                        self.assertEqual(self.states[-1], "complete")
                        self.assertEqual(await self.peer.message(8), {1: 2})
                        self.assertEqual((self.dest / "doc.pdf").read_bytes(), b"anDropFixture")

    async def test_repeat_then_completion_between_files_waits_for_both(self):
        batch = manifest(item(), item(b"two.pdf", size=2, tag=b"2"))
        async with self.share(batch):
            await self.decide(True)
            await self.peer.send(packet(2, batch))
            await self.transfer(b"anDropFixture")
            await self.peer.send(finish())
            self.assertFalse((self.dest / "doc.pdf").exists())
            await self.transfer(b"ok", header=start(b"2", b"two.pdf", 2, 20), sid=20, serial=4)
            await self.task
            self.assertEqual(self.states[-1], "complete")
            self.assertEqual(await self.peer.message(8), {1: 1})
            self.assertEqual({p.name: p.read_bytes() for p in self.dest.iterdir()},
                             {"doc.pdf": b"anDropFixture", "two.pdf": b"ok"})

    async def test_two_documents_one_repeat_for_entire_batch(self):
        name = "資料.docx".encode()
        mime = b"application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        body = fixture.fields(manifest(item(), item(name, size=2, tag=b"2", mime=mime)))[2]
        batch = proto((1, 1), (2, body + proto((7, b"android.intent.action.SEND_MULTIPLE"))))
        for late in (False, True):
            with self.subTest(late=late):
                async with self.share(batch):
                    await self.decide(True)
                    await self.peer.send(packet(2, batch))
                    await self.transfer(b"anDropFixture")
                    if late:
                        await self.peer.send(packet(3, batch))
                        await self.task
                        self.assertEqual(self.states[-1], "failed")
                    else:
                        await self.transfer(b"ok", header=start(b"2", name, 2, 20), sid=20, serial=4)
                        await self.complete({"doc.pdf": b"anDropFixture", name.decode(): b"ok"})

    async def test_media_stays_on_direct_path(self):
        for mime in (b"image/jpeg", b"video/mp4"):
            initial = offer(mime=mime)
            async with self.share(initial):
                await self.decide(True)
                await self.peer.send(packet(2, initial))
                await self.task
                self.assertEqual(self.states[-1], "failed")
            async with self.share(initial):
                await self.decide(True)
                await self.transfer(b"anDropFixture", header=start())
                await self.complete({"doc.pdf": b"anDropFixture"})

    async def test_same_length_wrong_bytes_and_missing_eof_never_publish(self):
        digest = hashlib.sha256(b"anDropFixture").hexdigest().encode()
        initial = manifest(item(extra=proto((4, digest))))
        for wrong, eof in ((b"XnDropFixture", True), (b"anDropFixture", False)):
            async with self.share(initial):
                await self.decide(True)
                await self.peer.send(packet(2, initial))
                await self.peer.send(stream())
                await self.response(4)
                self.reader.feed_data(tx.encode_chunk(self.cipher, 19, 0, wrong))
                if eof:
                    self.reader.feed_data(tx.encode_chunk(self.cipher, 19, len(wrong), b""))
                self.reader.feed_eof()
                await self.task
                self.assertEqual(self.states[-1], "failed")

    async def test_existing_name_is_not_overwritten(self):
        data = b"anDropFixture"
        digest = hashlib.sha256(data).hexdigest().encode()
        initial = manifest(item(extra=proto((4, digest))))
        async with self.share(initial):
            await self.decide(True)
            old = self.dest / "doc.pdf"
            old.write_bytes(b"keep")
            await self.peer.send(packet(2, initial))
            await self.transfer(data, header=start())
            self.assertEqual(old.read_bytes(), b"keep")
            await self.peer.send(finish())
            await self.task
            self.assertEqual(self.states[-1], "complete")
            self.assertEqual(await self.peer.message(8), {1: 1})
            self.assertEqual({p.name: p.read_bytes() for p in self.dest.iterdir()},
                             {"doc.pdf": b"keep", "doc (1).pdf": data})

    async def test_consent_invalidated_before_reply(self):
        async with self.share(offer()):
            await self.wait_request()
            self.model.trusted_only = True
            await self.model.command(dict(command="decision", id="fixture", accept=True))
            await self.task
            self.assertEqual(self.states[-1], "declined")
            self.assertEqual(await self.peer.message(2), {1: 1, 3: 1})

    def test_file_and_byte_limits(self):
        items = [item(f"{i}.pdf".encode(), 0, str(i).encode()) for i in range(rx.MAX_FILES + 1)]
        self.assertEqual(len(rx.manifest({1: 1, 3: JOB, 5: items[:-1]})[2]), rx.MAX_FILES)
        biggest = item(size=0, extra=tx.pb((2, rx.MAX_BYTES)))
        self.assertEqual(rx.manifest({1: 1, 3: JOB, 5: [biggest]})[3], rx.MAX_BYTES)
        for batch in (items, [biggest, item(b"another.pdf", 1, b"2")]):
            with self.assertRaises(ValueError):
                rx.manifest({1: 1, 3: JOB, 5: batch})

    async def test_repeated_thumb_info_is_metadata_only(self):
        # K90 T1.l.q mirrors the first preview in fields 8/9 for older readers.
        legacy = proto((8, b"preview"), (9, 1))
        thumb = proto((10, proto((1, b"preview"), (2, 1))))
        other = proto((10, proto((1, b"other"))))
        for count in range(4):
            with self.subTest(count=count):
                extras = (legacy + thumb + other * (count - 1)) if count else b""
                async with self.share(manifest(item(extra=extras))):
                    await self.decide(True)
                    await self.transfer(b"anDropFixture")
                    await self.complete({"doc.pdf": b"anDropFixture"})

    async def test_four_files_with_one_thumbnail_each_on_direct_path(self):
        thumb = proto((10, proto((1, b"preview"))))
        files = [(f"{i}.pdf".encode(), str(i).encode()) for i in range(4)]
        batch = manifest(*(item(name, 1, tag, extra=thumb) for name, tag in files))
        async with self.share(batch):
            await self.decide(True)
            for i, (name, tag) in enumerate(files):
                await self.transfer(tag, header=start(tag, name, 1, 19 + i),
                                    sid=19 + i, serial=2 + 2 * i)
            await self.complete({name.decode(): tag for name, tag in files})

    def test_invalid_or_excess_thumbnails(self):
        first = proto((10, proto((1, b"preview"), (2, 1))))
        for malformed in (tx.pb((10, 1)), tx.pb((10, b"")), tx.pb((10, b"\x0a\x02x")),
                          proto((10, proto((1, 1)))), proto((10, proto((1, b"x"), (2, 2)))),
                          proto((10, proto((1, b"x"), (1, b"y")))),
                          proto((10, proto((1, b"x"), (2, 1), (2, 1)))),
                          proto((10, proto((1, b"x"), (3, 1)))),
                          first * 3, first + proto((8, b"different")),
                          first + proto((3, b"other")), first + proto((2, 13))):
            with self.subTest(malformed=malformed):
                with self.assertRaises(ValueError):
                    rx.manifest({1: 1, 3: JOB, 5: [item(extra=first + malformed)]})
        with self.assertRaises(ValueError):
            rx.manifest({1: 1, 3: JOB, 5: [item(extra=first * 2), item(b"two.pdf", tag=b"2")]})

    def test_thumbnail_budget_and_legacy_mirror(self):
        thumb = proto((10, proto((1, b"x"))))
        files = [item(f"{n}.pdf".encode(), tag=str(n).encode(), extra=thumb)
                 for n in range(rx.MAX_FILES + 1)]
        # A singular field 10 per FileInfo was already legal before adding
        # repeated fields for a single file. Keep checking every file.
        for count in (3, 4, rx.MAX_FILES):
            _, _, batch, size = rx.manifest({1: 1, 3: JOB, 5: files[:count]})
            self.assertEqual((len(batch), size), (count, 13 * count))
            self.assertTrue(all(f.has_preview for f in batch.values()))
        for batch in (files, files[:3] + [files[3] + thumb],
                      files[:3] + [files[3] + proto((8, b"mismatch"))],
                      files[:3] + [item(b"4.pdf", tag=b"4", extra=tx.pb((10, b"")))]):
            with self.assertRaises(ValueError):
                rx.manifest({1: 1, 3: JOB, 5: batch})
        for extra in (tx.pb((10, b"")), tx.pb((10, tx.pb((1, b"")))),
                      tx.pb((10, tx.pb((1, b"x"), (2, b"1")))),
                      tx.pb((10, tx.pb((2, 1)))), tx.pb((10, 1)),
                      thumb + proto((8, b"x"), (9, 1)), thumb + proto((9, 1)),
                      thumb + proto((8, b"y")), thumb + proto((8, b"x"), (8, b"x"))):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                rx.manifest({1: 1, 3: JOB, 5: [item(extra=extra)]})

    async def test_malformed_preview_stops_before_decision(self):
        for extra in (tx.pb((10, b"\x0a\x02x")), proto((10, proto((1, b"x")))) * 4):
            async with self.share(manifest(item(extra=extra))):
                await self.task
                self.assertEqual(self.states, ["verifying", "failed"])
