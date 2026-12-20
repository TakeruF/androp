# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic M4A transfers through the ordinary in-memory Lyra receiver."""
import unittest

if __package__:
    from . import test_lyra_reoffer as wire
else:
    import test_lyra_reoffer as wire


NAME = b"track.m4a"
MIME = b"audio/mp4"


def audio(size=13, *, name=NAME, mime=MIME, extra=b"", job=wire.JOB, request=1):
    entry = wire.item(name=name, size=size, mime=mime, extra=extra)
    body = wire.proto((1, request), (2, b"Fixture"), (3, job), (5, entry),
                      (7, b"android.intent.action.SEND"))
    return wire.proto((1, 1), (2, body))


class AudioRepeat(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.receiver = wire.Receive()
        self.addCleanup(self.receiver.doCleanups)

    async def test_save_and_receipt(self):
        receiver = self.receiver
        for size in (13, 0, wire.tx.CHUNK, wire.tx.CHUNK + 1):
            with self.subTest(size=size):
                initial = audio(size)
                content = (bytes(range(256)) * (size // 256 + 1))[:size]
                async with receiver.share(initial):
                    await receiver.decide(True)
                    await receiver.peer.send(wire.packet(2, initial))
                    await receiver.transfer(content, header=wire.start(name=NAME, size=size))
                    await receiver.complete({NAME.decode(): content})

    async def rejected(self, initial, *frames, service=wire.fixture.APPLE):
        receiver = self.receiver
        async with receiver.share(initial, service=service):
            await receiver.decide(True)
            for frame in frames:
                await receiver.peer.send(frame)
            await receiver.task
            self.assertEqual(receiver.states[-1], "failed")

    async def test_only_single_previewless_m4a(self):
        preview = wire.proto((1, b"thumb"))
        mixed = wire.manifest(wire.item(name=NAME, mime=MIME), wire.item(tag=b"other"))
        await self.rejected(audio(), wire.packet(2, audio()), service=wire.fixture.ANDROID)
        for initial in (audio(name=b"track.mp4"), audio(name=b"track.m4a.pdf"),
                        audio(name=b"track.M4A"), audio(mime=b"AUDIO/MP4"),
                        audio(mime=b"audio/x-m4a"), audio(mime=b"video/mp4"),
                        audio(mime=b"audio/mp4; codecs=mp4a"), mixed,
                        audio(extra=wire.proto((8, b"thumb"))),
                        audio(extra=wire.proto((9, 1))),
                        audio(extra=wire.proto((10, preview)))):
            with self.subTest(offer=initial[-65:]):
                await self.rejected(initial, wire.packet(2, initial))

    async def test_only_one_identical_repeat(self):
        initial = audio()
        for followup in ((wire.packet(2, audio(job=b"other")),),
                         (wire.packet(2, audio(request=2)),),
                         (wire.packet(2, audio(name=b"other.m4a")),),
                         (wire.packet(2, audio(size=14)),),
                         (wire.packet(3, initial),),
                         (wire.packet(2, initial), wire.packet(3, initial))):
            with self.subTest(frames=len(followup), last=followup[-1][:32]):
                await self.rejected(initial, *followup)

    async def test_direct_audio_still_works_without_repeat(self):
        receiver = self.receiver
        async with receiver.share(audio(mime=b"audio/x-m4a")):
            await receiver.decide(True)
            await receiver.transfer(b"anDropFixture", header=wire.start(name=NAME))
            await receiver.complete({NAME.decode(): b"anDropFixture"})

    async def test_repeat_before_decision_still_fails_without_reply(self):
        receiver = self.receiver
        async with receiver.share(audio()):
            await receiver.wait_request()
            await receiver.peer.send(wire.packet(2, audio()))
            await receiver.task
            self.assertEqual(receiver.states, ["verifying", "request", "failed"])

    async def test_disconnect_or_wrong_job_never_publishes(self):
        receiver = self.receiver
        for disconnect in (True, False):
            with self.subTest(disconnect=disconnect):
                async with receiver.share(audio()):
                    await receiver.decide(True)
                    await receiver.peer.send(wire.packet(2, audio()))
                    if disconnect:
                        await receiver.peer.send(wire.start(name=NAME))
                        await receiver.response(4)
                        receiver.reader.feed_eof()
                    else:
                        await receiver.transfer(b"anDropFixture", header=wire.start(name=NAME))
                        await receiver.peer.send(wire.finish(job=b"other"))
                    await receiver.task
                    self.assertEqual(receiver.states[-1], "failed")


if __name__ == "__main__":
    unittest.main()
