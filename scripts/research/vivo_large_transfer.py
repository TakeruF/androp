# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in 100 MiB regression, synthetic peers on IPv4 loopback only."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import hashlib
from pathlib import Path
import secrets
import sys
import tarfile
import tempfile
from types import SimpleNamespace

from aiohttp import ClientError, ClientSession, web

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'Sources'), str(ROOT/'tests')]
from test_vivo_pc import fixture_tls, loopback
from vivo_pc import receive_pc_offer, send_pc_offer
from vivo_pc_upload import send_pc_upload

SIZE = 100 << 20
CUT = 2 << 20
CHUNK = 64 << 10


async def paced_blocks(stream, size, paced):
    """Rate-limit reads, never socket writes or deadlines in the engine."""
    received = 0
    pauses = {25: .35, 50: 1.25, 75: .65}
    async for block in stream.iter_chunked(size):
        if paced:
            received += len(block)
            await asyncio.sleep(len(block) / (4 << 20) + pauses.pop(received >> 20, 0))
        yield block
    if paced and pauses:
        raise AssertionError('Short paced transfer')


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def fixture(path):
    data = bytes(range(256)) * 4096
    digest = hashlib.sha256()
    with path.open('xb') as output:
        for _ in range(SIZE // len(data)):
            output.write(data)
            digest.update(data)
    return digest.hexdigest()


async def phone_to_pc(case, source, folder, digest, tls, pin, *, paced=False):
    """Real control WebSocket and ZIP GET between both post-handoff roles."""
    file_size = source.stat().st_size
    waiting = asyncio.get_running_loop().create_future()
    ended = asyncio.Event()
    source_result = asyncio.get_running_loop().create_future()
    task = None
    written = 0
    downloaded = 0
    interrupted = False
    saved = []

    @asynccontextmanager
    async def accept_download():
        try:
            request, response = await waiting
            await response.prepare(request)
            yield request.query, response
        finally:
            ended.set()

    async def download(request):
        nonlocal task
        if waiting.done() or ended.is_set():
            raise web.HTTPForbidden()
        task = request.query['taskId']
        response = web.StreamResponse(headers={'Content-Type':'application/zip'})
        waiting.set_result((request, response))
        await ended.wait()
        return response

    def sent(done, total):
        nonlocal written, interrupted
        written = done
        if case == 'drop' and done >= CUT and not interrupted:
            interrupted = True
            waiting.result()[0].transport.abort()

    async def websocket(request):
        ws = web.WebSocketResponse(max_msg_size=131072)
        await ws.prepare(request)
        try:
            source_result.set_result(await send_pc_offer(ws, [source], accept_download, sent))
        except Exception as error:
            source_result.set_result(error)
        return ws

    async def approve(files):
        check(files == ((source.name, file_size),), 'Wrong ZIP offer')
        return case != 'refuse'

    async with loopback(tls, websocket, download) as (client, origin):
        async with client.ws_connect(origin+'/websocket', ssl=pin, max_msg_size=131072) as ws:
            @asynccontextmanager
            async def get(params):
                async with client.get(origin+'/download', params=params, ssl=pin,
                                      allow_redirects=False) as response:
                    async def chunks(size):
                        nonlocal downloaded
                        async for block in paced_blocks(response.content, size, paced):
                            downloaded += len(block)
                            yield block

                    yield SimpleNamespace(status=response.status, history=response.history,
                                          content=SimpleNamespace(iter_chunked=chunks))

            try:
                received = await receive_pc_offer(ws, get, folder, approve, lambda *_: None, saved)
            except (ClientError, ConnectionError) as error:
                received = error
            sent_result = await source_result

    if case == 'refuse':
        check(received is False and sent_result is False and task is None and not written,
              'Refusal should prevent GET')
    elif case == 'drop':
        check(interrupted and 0 < downloaded <= written and CUT <= written < file_size
              and isinstance(sent_result, (ClientError, ConnectionError))
              and isinstance(received, (ClientError, ConnectionError)), 'ZIP disconnect not observed')
        print(f'ZIP break: {type(sent_result).__name__}, {type(received).__name__}, '
              f'{downloaded} bytes received', flush=True)
    else:
        check(received is True and sent_result is True and written == downloaded > file_size, 'ZIP did not finish')
        check(len(saved) == 1 and saved[0]['sha256'] == digest, 'Incorrect saved record')
        with (folder/source.name).open('rb') as received_file:
            check(hashlib.file_digest(received_file, 'sha256').hexdigest() == digest, 'Bad ZIP digest')
    if case != 'retry':
        check(not saved and not list(folder.iterdir()), 'Partial ZIP published or left behind')
    return task, written


def verify_tar(path, source, digest):
    with tarfile.open(path, mode='r:') as archive:
        check(archive.getnames() == [source.name], 'Wrong TAR contents')
        item = archive.getmember(source.name)
        check(item.isfile() and item.size == SIZE, 'Wrong TAR entry')
        with archive.extractfile(item) as member:
            check(hashlib.file_digest(member, 'sha256').hexdigest() == digest, 'Bad TAR digest')


async def pc_to_phone(case, source, folder, digest, tls, pin, *, paced=False):
    """The PC Suite sender talks to a synthetic authenticated HTTPS peer."""
    token = secrets.token_hex(32)
    offer = None
    body_bytes = 0
    verified = False
    interrupted = False
    uploads = 0
    sent = 0

    @web.middleware
    async def paired(request, handler):
        if request.headers.get('newToken') != token or request.headers.get('X-ES-HTTP-VERSION') != '1':
            raise web.HTTPUnauthorized()
        return await handler(request)

    async def info(request):
        nonlocal offer
        offer = await request.json()
        check(offer['id'] == request.query['id'] and offer['totalCount'] == 1
              and offer['totalSize'] == SIZE, 'Wrong TAR offer')
        if case == 'refuse':
            raise web.HTTPForbidden()
        return web.json_response('')

    async def upload(request):
        nonlocal body_bytes, verified, interrupted, uploads
        uploads += 1
        check(offer and request.query == {'id': offer['id'], 'type':'tar'}, 'Wrong TAR request')
        with tempfile.TemporaryDirectory(dir=folder) as workspace:
            path = Path(workspace)/'body.tar'
            with path.open('xb') as output:
                async for block in paced_blocks(request.content, CHUNK, paced):
                    output.write(block)
                    body_bytes += len(block)
                    if case == 'drop' and body_bytes >= CUT:
                        interrupted = True
                        request.transport.abort()
                        return web.Response(status=500)
            await asyncio.to_thread(verify_tar, path, source, digest)
            verified = True
        return web.json_response({'status':0, 'data':offer})

    def progress(done, total):
        nonlocal sent
        sent = done

    app = web.Application(middlewares=[paired])
    app.router.add_post('/pc_file_manager/drop_files_info', info)
    app.router.add_post('/upload/drop_file_to_phone', upload)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    try:
        await web.TCPSite(runner, '127.0.0.1', 0, ssl_context=tls).start()
        origin = f'https://127.0.0.1:{runner.addresses[0][1]}'
        async with ClientSession(base_url=origin, trust_env=False) as client:
            try:
                result = await send_pc_upload([source], client.post, progress,
                                              certificate_sha256=pin.fingerprint, session_token=token)
            except (ValueError, ClientError, ConnectionError) as error:
                result = error
    finally:
        await runner.cleanup()
    check(uploads == (0 if case == 'refuse' else 1), 'Unexpected upload count')
    if case == 'refuse':
        check(isinstance(result, ValueError) and not body_bytes and not sent, 'TAR refusal failed')
    elif case == 'drop':
        check(interrupted and CUT <= body_bytes < SIZE and isinstance(result, (ClientError, ConnectionError)),
              'TAR disconnect not observed')
        print(f'TAR break: {type(result).__name__}, {body_bytes} bytes received', flush=True)
    else:
        check(result is True and verified and sent == body_bytes > SIZE, 'TAR did not finish')
    check(not list(folder.iterdir()), 'Temporary TAR left behind')
    return offer['id'], body_bytes


async def main(*, paced=False):
    with tempfile.TemporaryDirectory(prefix='.anDrop-vivo-large-') as temp:
        root = Path(temp)
        tls, pin = fixture_tls(root)
        source = root/'試験.bin'
        digest = fixture(source)
        print(f'Synthetic file: {SIZE} bytes, SHA-256 {digest}', flush=True)
        for transfer in (phone_to_pc, pc_to_phone):
            with tempfile.TemporaryDirectory(dir=root) as directory:
                previous = None
                for case in ('refuse', 'drop', 'retry'):
                    start = asyncio.get_running_loop().time()
                    async with asyncio.timeout(120):
                        task, count = await transfer(case, source, Path(directory), digest, tls, pin,
                                                     paced=paced and case == 'retry')
                    if case == 'drop':
                        previous = task
                    if case == 'retry':
                        check(task and previous and task != previous, 'Reused task after disconnect')
                    elapsed = asyncio.get_running_loop().time() - start
                    print(f'{transfer.__name__} {case} {count} archive bytes OK ({elapsed:.1f} s)', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--paced', action='store_true', help='Retry at up to 4 MiB/s with three stalls')
    asyncio.run(main(paced=parser.parse_args().paced))
