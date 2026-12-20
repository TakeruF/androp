# SPDX-License-Identifier: GPL-3.0-only
"""Bounded host tests of the bridge to the Android PC Suite upload handler."""
import asyncio
import base64
import contextlib
import hashlib
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research'))
import vivo_stream
from vivo_link import trial
from test_vivo_link import TestPhone


class VivoStream(unittest.IsolatedAsyncioTestCase):
    def test_missing_and_stale_reports_never_complete(self):
        attempt = vivo_stream.Attempt(cut=False, task='retry', digest='expected')
        ok = dict(id='retry', progress=vivo_stream.SIZE, complete=True, sha256='expected', receipt={})
        self.assertEqual(attempt.validate(ok), {})
        for update in (dict(id='previous'), dict(progress=vivo_stream.CUT),
                       dict(complete=False), dict(sha256='changed')):
            with self.subTest(update=update), self.assertRaises(ValueError):
                attempt.validate({**ok, **update})
        attempt.cut = True
        cut = dict(id='retry', progress=vivo_stream.CUT, complete=False, partialBytes=0)
        for update in (dict(receipt={}), dict(complete=True), dict(progress=0),
                       dict(partialBytes=vivo_stream.SIZE)):
            with self.subTest(update=update), self.assertRaises(ValueError):
                attempt.validate({**cut, **update})

    async def test_reordered_or_unterminated_stream_rejected(self):
        attempt = vivo_stream.Attempt(cut=False)
        with tempfile.TemporaryDirectory() as folder, patch.object(vivo_stream, 'SIZE', 2*vivo_stream.CHUNK):
            meta = tarfile.TarInfo(vivo_stream.NAME)
            meta.size = vivo_stream.SIZE
            a, b = vivo_stream.blocks(meta.size)
            for idx, bad in enumerate((b+a+bytes(1024), a+a+bytes(1024), a+b, a+b+bytes(1025))):
                reader = asyncio.StreamReader()
                reader.feed_data(meta.tobuf()+bad)
                reader.feed_eof()
                with self.subTest(case=idx), self.assertRaises((ValueError, asyncio.IncompleteReadError)):
                    await attempt.capture(reader, Path(folder)/str(idx))

    async def test_cut_then_fresh_authenticated_upload(self):
        phone = TestPhone()
        attempts = []

        def receive(attempt, peer, offer, path):
            self.assertIs(peer, phone)
            attempts.append(attempt.task)
            self.assertEqual(offer['id'], attempt.task)
            if attempt.cut:
                self.assertEqual(path.stat().st_size, vivo_stream.CUT + 512)
                return attempt.validate(dict(id=attempt.task, progress=vivo_stream.CUT,
                                             complete=False, partialBytes=0))
            with tarfile.open(path, 'r:') as archive:
                self.assertEqual(archive.getnames(), [vivo_stream.NAME])
                with archive.extractfile(vivo_stream.NAME) as member:
                    digest = hashlib.file_digest(member, 'sha256').digest()
            return attempt.validate(dict(id=attempt.task, progress=vivo_stream.SIZE,
                                         complete=True, sha256=base64.b64encode(digest).decode(),
                                         receipt=dict(status=0, data=offer)))

        with patch.object(vivo_stream, 'SIZE', 8 << 20), \
                patch.object(vivo_stream.Attempt, 'receive', receive), \
                contextlib.redirect_stdout(io.StringIO()):
            await vivo_stream.retry(phone, trial)
        for values in (attempts, phone.frames, phone.hellos, phone.issued):
            self.assertEqual(len(set(values)), 2)
