# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in, one-process-per-run test against the installed Mac client library."""
import asyncio
import ctypes as c
import hashlib
import secrets
import ssl
import subprocess
import tempfile
from pathlib import Path

from aiohttp import web
from oshare_mac import MacOffer

LIB = Path('/Applications/O+Connect.app/Contents/Resources/daemon/libs/libOshareLib.dylib')
DIGEST = '84d0dc9f09a1605fc45b8b70cdb0545539e583363aec5bdc650877547648c623'


async def check(root):
    from Foundation import NSRunLoop, NSDate
    if hashlib.sha256(LIB.read_bytes()).hexdigest() != DIGEST:
        raise RuntimeError('Unsupported O+Connect library build')
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-keyout', 'key', '-out', 'cert', '-subj', '/CN=localhost'],
                   check=True, cwd=root, stderr=subprocess.PIPE)
    tls.load_cert_chain(root/'cert', root/'key')
    content = secrets.token_bytes(65537)
    name = 'anDrop-' + secrets.token_hex(12) + '.bin'
    offer = MacOffer(name, content)
    events = []
    lib = c.CDLL(str(LIB))
    device = b'anDrop-local'
    host = b'127.0.0.1'

    @c.CFUNCTYPE(None, c.c_void_p, c.c_void_p, c.c_long, c.c_long)
    def socket_state(*args):
        pass

    @c.CFUNCTYPE(None, c.c_void_p, c.c_void_p)
    def info(*args):
        pass

    @c.CFUNCTYPE(None, *([c.c_char_p] * 5))
    def state(peer, task, status, value, file_id):
        if peer == device and task == offer.task.encode():
            events.append((status, value))

    # Keep callbacks alive until the isolated test process exits.
    lib.configInfo(info)
    lib.configSocketState(socket_state)
    lib.createFileTransfer.restype = c.c_void_p
    instance = c.c_void_p(lib.createFileTransfer())
    if not instance:
        raise RuntimeError('No transfer instance')
    lib.setReceivePath(instance, bytes(root))
    lib.callbackTransferState(instance, state)
    check.callbacks = (info, socket_state, state)

    async def pump():
        while True:
            NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(.005))
            await asyncio.sleep(.01)

    runner = web.AppRunner(offer.application(), access_log=None)
    await runner.setup()
    pump_task = asyncio.create_task(pump())
    try:
        await web.TCPSite(runner, host.decode(), 0, ssl_context=tls).start()
        port = runner.addresses[0][1]
        if lib.startClient(device, host, c.c_long(port), host) != 1:
            raise RuntimeError('Client failed to start')
        if lib.registerRecevice(device, instance) != 1:
            raise RuntimeError('Native receiver not ready')
        await asyncio.wait_for(offer.result, 12)
        await asyncio.sleep(.5)
        paths = [Path(value.decode()) for code, value in events if code == b'SUCCESS']
        if len(paths) != 1 or paths[0].name != name or paths[0].resolve().parent not in (
                root.resolve(), (Path.home()/'Library/Caches/oshareTemp').resolve()):
            raise RuntimeError('Unexpected output location')
        if paths[0].is_symlink() or paths[0].read_bytes() != content:
            raise RuntimeError('Native output did not match')
        paths[0].unlink()
        codes = [code for code, _ in events]
        print('Bytes matched:', len(content), 'receipts: 101, 1', 'callbacks:', codes, flush=True)
        if b'TASK_SUCCESS' not in codes or b'TASK_FAILED' in codes:
            raise RuntimeError('Inconsistent native final state')
    finally:
        boundary = len(events)
        offer.disconnect.set()
        await runner.cleanup()
        await asyncio.sleep(.2)
        print('After explicit socket close:', [code for code, _ in events[boundary:]], flush=True)
        pump_task.cancel()
        await asyncio.gather(pump_task, return_exceptions=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(check(Path(folder)))
