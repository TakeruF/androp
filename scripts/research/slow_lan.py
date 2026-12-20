# SPDX-License-Identifier: GPL-3.0-only
"""Pace the TLS client on loopback. Never change the sender's real idle timeout."""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests'))
from test_send_integration import SendIntegrationTests


async def run():
    # A real 100 MB APK-shaped payload with no personal data. Use a repeating
    # pattern because the transport uses ZIP_STORED, not compression.
    payload = bytes(range(256)) * 390625
    pauses = {1: 3, 2: 11, 3: 4}
    started = time.monotonic()

    async def paced(response):
        received = bytearray()
        next_read = time.monotonic()
        async for piece in response.content.iter_chunked(65536):
            received.extend(piece)
            next_read += len(piece) / 245760
            index = len(received) // 25000000
            if index in pauses:
                delay = pauses.pop(index)
                print(f'{len(received)} bytes, {delay} s pause', flush=True)
                next_read += delay
            await asyncio.sleep(max(0, next_read - time.monotonic()))
        return received

    await SendIntegrationTests().transfer(
        fixtures=[('测试用アプリ.apk', payload)], read_body=paced, deadline=600,
        expected_mime='application/vnd.android.package-archive')
    elapsed = time.monotonic() - started
    if elapsed < 400 or pauses:
        raise RuntimeError("Incomplete pacing test")
    print(f'100 MB delivered and compared byte-for-byte in {elapsed:.1f} s, receipt confirmed')


if __name__ == '__main__':
    asyncio.run(run())
