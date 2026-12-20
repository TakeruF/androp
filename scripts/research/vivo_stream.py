# SPDX-License-Identifier: GPL-3.0-only
"""One fixed 100 MiB PC Suite upload, interrupted and retried on a disposable guest."""
import asyncio
import base64
from dataclasses import dataclass
import hashlib
import json
import re
import tarfile
import time

from aiohttp import ClientConnectionError

NAME = 'androp-large.bin'
SIZE = 100 << 20
CUT = 2 << 20
CHUNK = 64 << 10
APP = 'local.androp.codec'


def blocks(size):
    """Position-dependent data detects duplicated or reordered chunks."""
    body = bytes(range(256)) * (CHUNK // 256)
    for offset in range(0, size, CHUNK):
        yield offset.to_bytes(8, 'big') + body[8:]


@dataclass
class Attempt:
    cut: bool
    task: str = ''
    digest: str = ''

    def generate(self, path):
        digest = hashlib.sha256()
        with path.open('xb') as target:
            for block in blocks(SIZE):
                target.write(block)
                digest.update(block)
        self.digest = base64.b64encode(digest.digest()).decode('ascii')

    async def capture(self, content, output):
        # The small JSON endpoints retain the 8 KiB read limit. Only this
        # synthetic upload reads directly from the bounded request stream.
        with output.open('xb') as target:
            header = await content.readexactly(tarfile.BLOCKSIZE)
            entry = tarfile.TarInfo.frombuf(header, 'utf-8', 'strict')
            if entry.name != NAME or entry.size != SIZE or not entry.isfile():
                raise ValueError('Unexpected streaming TAR')
            target.write(header)
            for expected in blocks(CUT if self.cut else SIZE):
                block = await content.readexactly(CHUNK)
                if block != expected:
                    raise ValueError('Wrong large fixture chunk')
                target.write(block)
            if not self.cut:
                footer = await content.readexactly(2 * tarfile.BLOCKSIZE)
                if any(footer) or await content.read(1):
                    raise ValueError('Invalid streaming TAR end')
                target.write(footer)

    def receive(self, phone, offer, path):
        """Re-use oem.guest's emulator checks for each binary staging command."""
        guest = phone.guest
        if (guest('shell', 'getprop', 'ro.hardware') != 'ranchu'
                or guest('shell', 'cmd', 'connectivity', 'airplane-mode') != 'enabled'):
            raise RuntimeError('Inactive lab guest')
        # adb push streams the TAR without a JSON/base64 expansion. Pipe only
        # the fixed fixture from the offline shell into this test app's files.
        remote = '/data/local/tmp/androp-vivo-stream.tar'
        guest('push', str(path), remote)
        guest('shell', 'cat', remote, '|', 'run-as', APP, 'dd', 'bs=65536',
              'of=files/vivo-stream.tar')
        with path.open('rb') as source:
            digest = hashlib.file_digest(source, 'sha256').hexdigest()
        actual = guest('exec-out', 'run-as', APP, 'sha256sum', 'files/vivo-stream.tar')
        if actual.split()[:1] != [digest]:
            raise ValueError('Guest TAR staging mismatch')
        metadata = json.dumps({'offer': offer, 'cut': self.cut})
        guest('shell', '-T', 'run-as', APP, 'dd', 'of=files/vivo-stream.json', stdin=metadata)
        if phone.codec('VivoLink', '--es', 'mode', 'stream') != 'vivo_tar_started':
            raise RuntimeError('PC Suite stream did not start')
        end = time.monotonic() + 45
        while time.monotonic() < end:
            status = guest('exec-out', 'run-as', APP, 'cat', 'files/vivo-link-stream', allow_error=True)
            if re.fullmatch('tar_[A-Za-z0-9_]{1,64}', status):
                print('vivo Android stream:', status, flush=True)
                raise RuntimeError('PC Suite stream failed')
            if status.startswith('{') and len(status) <= 16384:
                return self.validate(json.loads(status))
            time.sleep(.15)
        raise TimeoutError('Guest did not finish PC Suite stream')

    def validate(self, result):
        if result.get('id') != self.task or not self.task:
            raise ValueError('Stale guest report')
        if self.cut:
            if (result.get('progress') != CUT or result.get('complete') is not False
                    or 'receipt' in result or result.get('partialBytes') not in (0, CUT)):
                raise ValueError('Unexpected interrupted task result')
            print('vivo Android onEnd(false), bytes consumed', CUT,
                  'private partial exists', result.get('partialExists', 'unknown'),
                  'bytes', result['partialBytes'], flush=True)
            return None
        if (result.get('progress') != SIZE or result.get('complete') is not True
                or result.get('sha256') != self.digest or not self.digest):
            raise ValueError('PC Suite saved stream mismatch')
        return result['receipt']


async def retry(phone, trial):
    previous = Attempt(cut=True)
    events = []
    try:
        await trial(phone, events, large=previous)
    except ClientConnectionError:
        if events[-1:] != ['android_incomplete'] or not previous.task:
            raise
    else:
        raise RuntimeError('Interrupted upload was accepted')
    print('vivo 2 MiB cut:', ' → '.join(events), flush=True)
    events = []
    current = Attempt(cut=False)
    task = await trial(phone, events, large=current)
    if task != current.task or task == previous.task or previous.digest != current.digest:
        raise RuntimeError('Fresh retry expected for the same bytes')
    print('vivo 100 MiB fresh task, SHA-256', base64.b64decode(current.digest).hex(),
          ' → '.join(events), flush=True)
