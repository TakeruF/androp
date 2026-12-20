# SPDX-License-Identifier: GPL-3.0-only
"""Sender withdrawal after the final file reply, before the receipt."""
from contextlib import asynccontextmanager
import hashlib
import unittest
from unittest.mock import patch

if __package__:
    from . import test_lyra_audio_repeat as audio
else:
    import test_lyra_audio_repeat as audio

wire = audio.wire
CONTENT = b"anDropFixture"


class MacSender(wire.fixture.ShareClient):
    """Use the normal Mac sync and Darwin identity on the in-memory link."""
    platform = 5

    @classmethod
    async def open(cls, link):
        return await super().open(link, bundle_id="com.takeruf.anDrop.beta")


class CompletionWithdrawal(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def after_data(self, repeat):
        receiver = wire.Receive()
        digest = hashlib.sha256(CONTENT).hexdigest().encode()
        offer = audio.audio(len(CONTENT), extra=wire.proto((4, digest)))
        with patch.object(wire.fixture, "PhoneSender", MacSender):
            async with receiver.share(offer):
                await receiver.decide(True)
                if repeat:
                    await receiver.peer.send(wire.packet(2, offer))
                await receiver.transfer(CONTENT, header=wire.start(name=audio.NAME, size=len(CONTENT)))
                self.assertFalse((receiver.dest / audio.NAME.decode()).exists())
                self.assertTrue(receiver.inbox.empty())
                yield receiver

    async def stopped(self, repeat, envelope, state, *, stale=False):
        with patch.object(wire.rx, "publish", wraps=wire.rx.publish) as publish:
            async with self.after_data(repeat) as receiver:
                if stale:
                    await receiver.peer.send(wire.finish(request=99))
                await receiver.peer.send(wire.packet(5 if stale else 4, envelope))
                await receiver.task
                publish.assert_not_called()
                self.assertEqual(list(receiver.dest.iterdir()), [])
                self.assertTrue(receiver.inbox.empty(), "unexpected receipt")
                self.assertEqual(receiver.states[-1], state)

    async def test_withdraw_after_verified_data(self):
        for repeat in (False, True):
            for reason in (0, 1):
                with self.subTest(repeat=repeat, reason=reason):
                    # The native writer omits zero-valued fields.
                    body = wire.proto((1, 1), (3, reason))
                    await self.stopped(repeat, wire.proto((1, 3), (2, body)), "cancelled")

    async def test_stale_completion_does_not_change_withdrawal_id(self):
        for repeat in (False, True):
            for request, state in ((1, "cancelled"), (99, "failed")):
                with self.subTest(repeat=repeat, request=request):
                    envelope = wire.proto((1, 3), (2, wire.proto((1, request))))
                    await self.stopped(repeat, envelope, state, stale=True)

    async def test_invalid_withdrawal_or_wrong_task(self):
        pb = wire.tx.pb
        cases = {
            "other request": pb((1, 3), (2, pb((1, 2)))),
            "extra task": pb((1, 3), (2, pb((1, 1), (2, b"other")))),
            "bad reason": pb((1, 3), (2, pb((1, 1), (3, 2)))),
            "duplicate id": pb((1, 3), (2, pb((1, 1), (1, 1)))),
            "empty body": pb((1, 3), (2, b"")),
            "wrong completion task": pb((1, 7), (2, pb((1, 1), (2, b"other")))),
        }
        for repeat in (False, True):
            for case, envelope in cases.items():
                with self.subTest(repeat=repeat, case=case):
                    await self.stopped(repeat, envelope, "failed")
            with self.subTest(repeat=repeat, case="tag only"):
                await self.stopped(repeat, pb((1, 3)), "declined")

    async def test_normal_completion(self):
        for repeat in (False, True):
            with self.subTest(repeat=repeat):
                async with self.after_data(repeat) as receiver:
                    await receiver.complete({audio.NAME.decode(): CONTENT})


if __name__ == "__main__":
    unittest.main()
