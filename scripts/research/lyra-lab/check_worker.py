#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the two independently built programs together without networking."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'tests'))
from test_lyra_identity import MockService, lab

BINARY = ROOT/'build/native-13910/compiled/debug/nekodrop-xiaomi'


def check(directory, result):
    process = subprocess.run([BINARY, '--lyra-check-identity'],
        env={'LOCALAPPDATA': str(directory), 'ANDROP_LYRA_ONLY_PEER': 'mlx:192.0.2.1:12345'},
        capture_output=True, stdin=subprocess.DEVNULL, timeout=5)
    event = 'identity_checked' if result else 'identity_failed'
    if process.returncode != (0 if result else 1) or json.loads(process.stdout) != {'event': event}:
        raise AssertionError('Unexpected offline certificate check result')


async def verify():
    service = MockService(unittest.TestCase())
    with tempfile.TemporaryDirectory() as root, patch.object(lab.aiohttp, 'ClientSession', side_effect=service.client):
        async with lab.temporary_identity(root, AsyncMock(return_value=True), authorized=True) as path:
            check(path, True)
            target = path/'nekodrop/xiaomi-account'
            (target/'credentials.json').write_text('{"Sid":"miconnect","UserId":"456"}')
            check(path, False)
            (target/'credentials.json').write_text('{"Sid":"miconnect","UserId":"123"}')
            (target/'device-key.pem').unlink()
            check(path, False)
        if any(Path(root).iterdir()):
            raise AssertionError('Unexpected files left behind')
    print('Offline worker accepted test certificate, rejected wrong account and missing key. Cleanup OK.')


if __name__ == '__main__':
    asyncio.run(verify())
