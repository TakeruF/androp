# SPDX-License-Identifier: GPL-3.0-only
"""Destination-side staging for an approved multi-file Lyra invitation."""
import asyncio
import hashlib
import os
from pathlib import Path
import tempfile
import threading

from lyra_session import require
from received_files import mark_download


async def disk_call(func, *args, stop=None):
    # Wait for the worker before cleaning up its open files, even after repeated cancels.
    job = asyncio.create_task(asyncio.to_thread(func, *args))
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        if stop is not None:
            stop.set()
        while not job.done():
            try:
                await asyncio.shield(job)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not job.cancelled():
            job.exception()
        raise


def verify_staged(items, stop):
    for path, _, size, digest in items:
        if stop.is_set():
            return
        hasher = hashlib.sha256()
        with path.open('rb') as source:
            require(os.fstat(source.fileno()).st_size == size, 'saved_size')
            while block := source.read(1024**2):
                if stop.is_set():
                    return
                hasher.update(block)
        require(hasher.hexdigest() == digest, 'saved_digest')
        mark_download(path)


def publish_batch(folder, items):
    published = []
    try:
        for source, name, size, digest in items:
            path = Path(name)
            for attempt in range(10000):
                final = folder / (name if not attempt else f'{path.stem} ({attempt}){path.suffix}')
                try:
                    os.link(source, final)
                    break
                except FileExistsError:
                    continue
            else:
                raise FileExistsError('Too many files with the same name')
            published.append((source, final, dict(path=str(final), bytes=size, sha256=digest)))
    except BaseException:
        for source, final, _ in reversed(published):
            try:
                if os.path.samestat(source.stat(), final.lstat()):
                    final.unlink()
            except FileNotFoundError:
                pass
        raise
    return [record for _, _, record in published]


class IncomingBatch:
    def __init__(self, folder, approve, guard, confirming, saved):
        self.folder = folder
        self.approve_receive = approve
        self.guard = guard
        self.confirming = confirming
        self.saved = saved
        self.directory = None
        self.paths = {}
        self.committed = False
        self.offered_files = ()
        self.thumbnail = None

    async def approve(self, files, total):
        name, _, _ = next(iter(files.values()))
        self.offered_files = tuple((name, size) for name, size, _ in files.values())
        if not await self.approve_receive(name, total, count=len(files)):
            return False
        self.guard()
        self.directory = tempfile.TemporaryDirectory(dir=self.folder, prefix='.anDrop-')
        return True

    def open(self, identity):
        self.guard()
        path = Path(self.directory.name) / str(len(self.paths))
        output = path.open('xb')
        self.paths[identity] = path
        return output

    async def write(self, output, block):
        self.guard()
        await disk_call(output.write, block)

    async def commit(self, files, digests):
        self.guard()
        self.confirming()
        items = [(self.paths[identity], name, size, digests[identity])
                 for identity, (name, size, _) in files.items()]
        stop = threading.Event()
        await disk_call(verify_staged, items, stop, stop=stop)
        self.guard()
        # The commit and result update have no suspension point between them.
        self.saved.extend(publish_batch(self.folder, items))
        self.committed = True

    def close(self):
        if self.directory is not None:
            self.directory.cleanup()
