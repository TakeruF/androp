# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Receivers use the original list when Live Photo conversion is interrupted."""
import asyncio
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import motion_photos as motion
from test_motion_photos import JPEG, MOVIE
from test_vivo_pc_archive import pc_zip


class CancelledRecordsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.saved = []
        self.events = []
        self.pair = pc_zip([('a.jpg', JPEG), ('a.mp4', MOVIE)], late=False)

    def save(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        self.saved.append(dict(path=str(path), bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
        return path

    def archive(self, index, data=None):
        return self.save(f'{index:08x}-2222-4333-8444-555555555555@olive.zip',
                         self.pair if data is None else data)

    async def convert(self, command, image, video, output, timestamp):
        self.assertEqual(command, 'apple')
        self.assertEqual(video.read_bytes(), MOVIE)
        output.mkdir()
        (output / 'a.jpg').write_bytes(image.read_bytes())
        (output / 'a.mov').write_bytes(MOVIE)

    async def interrupt(self, at, *, cancel=True):
        started = asyncio.Event()
        calls = 0

        async def native(*args):
            nonlocal calls
            calls += 1
            await self.convert(*args)
            if calls == at:
                if not cancel:
                    raise RuntimeError('interrupted')
                started.set()
                await asyncio.Event().wait()

        with patch.object(motion, 'native', native):
            task = asyncio.create_task(motion.materialize_received(self.saved, self.events.append))
            try:
                if cancel:
                    await asyncio.wait_for(started.wait(), 3)
                    task.cancel()
                with self.assertRaises(asyncio.CancelledError if cancel else RuntimeError):
                    await task
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(calls, at)
        self.assertFalse(list(self.root.glob('.anDrop-LivePhoto-*')))

    def check_package(self, row, path):
        self.assertEqual(row['path'], str(path))
        self.assertEqual(row['kind'], 'live_photo')
        self.assertEqual((path / 'a.jpg').read_bytes(), JPEG)
        self.assertEqual((path / 'a.mov').read_bytes(), MOVIE)
        parts = [(p.name.encode(), p.read_bytes()) for p in sorted(path.iterdir())]
        self.assertEqual(row['bytes'], sum(len(data) for _, data in parts))
        contents = b''.join(name + b'\0' + len(data).to_bytes(8, 'big') + data for name, data in parts)
        self.assertEqual(row['sha256'], hashlib.sha256(contents).hexdigest())

    async def test_cancel_second_keeps_two_real_paths_and_collision_winner(self):
        first, second = self.archive(1), self.archive(2)
        existing = first.with_suffix('.pvt')
        existing.mkdir()
        (existing / 'keep').write_bytes(b'old')
        pending = self.saved[1].copy()
        await self.interrupt(2)
        package = self.root / (first.stem + ' (1).pvt')
        self.assertEqual(set(self.root.iterdir()), {existing, package, second})
        self.assertEqual((existing / 'keep').read_bytes(), b'old')
        self.assertEqual(len(self.saved), 2)
        self.check_package(self.saved[0], package)
        self.assertEqual(self.saved[1], pending)
        self.assertEqual(second.read_bytes(), self.pair)

    async def test_exception_keeps_order_skips_damage_and_unstarted_items(self):
        self.save('ordinary.zip', self.pair)
        first = self.archive(1)
        self.archive(2, b'broken')
        self.archive(3)
        self.archive(4)
        original = [row.copy() for row in self.saved]
        await self.interrupt(2, cancel=False)
        self.assertEqual(self.events, ['live_photo_converted', 'live_photo_conversion_failed'])
        self.check_package(self.saved[1], first.with_suffix('.pvt'))
        self.assertEqual(self.saved[:1] + self.saved[2:], original[:1] + original[2:])
        self.assertEqual({Path(r['path']) for r in self.saved}, set(self.root.iterdir()))

    async def test_cancel_before_publication_keeps_only_originals(self):
        originals = {self.archive(1), self.archive(2)}
        before = [row.copy() for row in self.saved]
        await self.interrupt(1)
        self.assertEqual(self.saved, before)
        self.assertEqual(set(self.root.iterdir()), originals)
        self.assertEqual(self.events, [])

    async def test_moved_package_does_not_consume_the_zip(self):
        from huawei_runtime import place_exclusive

        source = self.archive(1)
        moved = self.root / 'moved.pvt'

        def move_after_placement(output, package):
            place_exclusive(output, package)
            package.rename(moved)

        with patch.object(motion, 'native', self.convert), \
                patch('huawei_runtime.place_exclusive', move_after_placement):
            result = await motion.materialize_received(self.saved, self.events.append)
        self.assertEqual(self.events, ['live_photo_conversion_failed'])
        self.assertEqual([r['path'] for r in result], [str(source)])
        self.assertEqual(self.saved, result)
        self.assertEqual(source.read_bytes(), self.pair)
        self.assertTrue(moved.is_dir())

    async def test_kept_zip_and_motion_jpeg_have_one_record_each_on_stop(self):
        with tempfile.TemporaryDirectory(dir=self.root) as work:
            image, video = Path(work) / 'a.jpg', Path(work) / 'a.mp4'
            image.write_bytes(JPEG)
            video.write_bytes(MOVIE)
            photo = await motion.compose(image, video, Path(work) / 'motion.jpg')
            jpeg = self.save(photo.name, photo.read_bytes())
        first, second = self.archive(1), self.archive(2)
        before = [row.copy() for row in self.saved]
        with patch.object(Path, 'unlink', side_effect=PermissionError('fixture')):
            await self.interrupt(3)
        self.assertEqual(self.saved, before)
        expected = {jpeg, first, second, jpeg.with_suffix('.pvt'), first.with_suffix('.pvt')}
        self.assertEqual(set(self.root.iterdir()), expected)
        self.assertEqual(self.events, ['live_photo_converted', 'live_photo_converted',
                                       'live_photo_cleanup_failed'])


if __name__ == '__main__':
    unittest.main()
