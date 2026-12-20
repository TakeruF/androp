# SPDX-License-Identifier: GPL-3.0-only
"""Local controller for a single, explicitly selected Lyra peer.

The UI can never supply an address, a file path or raw identity material.
The external worker speaks JSON lines. Its private details stay in this process.
"""
import asyncio
import base64
import contextlib
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import sys
import tempfile
import unicodedata

from identity import IdentityError, temporary_identity
from network_routes import interfaces

NAME = 'anDropFixture.txt'
DATA = b'anDropFixture'
DIGEST = hashlib.sha256(DATA).digest()
PRIVATE = tuple(map(ipaddress.IPv4Network, ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16']))


def network():
    candidates = [link for link in interfaces() if link.interface.startswith('en')
                  and 16 <= link.network.prefixlen <= 30
                  and any(link.network.subnet_of(block) for block in PRIVATE)]
    return next((link for link in candidates if link.interface == 'en0'),
                candidates[0] if len(candidates) == 1 else None)


def candidate(obj, link):
    if obj.get('protocol') != 'xiaomi-lyra':
        return None
    try:
        addr = ipaddress.IPv4Address(obj['address'])
        peer, name = obj['id'], obj['name']
        if (not isinstance(peer, str) or not isinstance(name, str)
                or addr not in link.network or str(addr) == link.address
                or addr in (link.network.network_address, link.network.broadcast_address)):
            return None
        host, _, port = peer.rpartition(':')
        if (host != 'mlx:' + str(addr) or not re.fullmatch('[1-9][0-9]{0,4}', port)
                or not 1024 <= int(port) <= 65535):
            return None
        label = ''.join(c for c in name if unicodedata.category(c)[0] != 'C').strip()[:64]
        if not label or label == str(addr):
            return None
        return peer, label
    except (KeyError, TypeError, ValueError):
        return None


def expected_offer(message):
    files = message.get('files')
    return (type(files) is list and len(files) == 1 and type(files[0]) is dict
            and files[0].get('name') == NAME and type(files[0].get('size')) is int
            and files[0]['size'] == len(DATA) and type(message.get('total')) is int
            and message['total'] == len(DATA) and message.get('waits') is True)


def verify(folder, message):
    path = folder / NAME
    if message.get('names') != [NAME] or message.get('folder') != str(folder):
        return False
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
            info = os.fstat(f.fileno())
            return (stat.S_ISREG(info.st_mode) and info.st_size == len(DATA)
                    and hashlib.sha256(f.read(len(DATA) + 1)).digest() == DIGEST)
    except OSError:
        return False


async def write(process, **message):
    process.stdin.write(json.dumps(message, separators=(',', ':')).encode() + b'\n')
    await process.stdin.drain()


async def decline(process, stream, job, outcome):
    """Give the worker time to send its refusal before closing stdin cancels its tasks."""
    await write(process, do='answer', id=job, accept=False)
    try:
        async with asyncio.timeout(3):
            async for ui, msg in stream:
                if ui or msg.get('id') != job:
                    continue
                event = msg.get('event')
                if event == 'lost' or (event == 'busy' and msg.get('on') is False):
                    return outcome
    except TimeoutError:
        pass
    return 'interrupted'


@contextlib.asynccontextmanager
async def worker(binary, link, folder, home, peer='discover'):
    env = {'LOCALAPPDATA': str(home), 'ANDROP_LYRA_ONLY_PEER': peer, 'TMPDIR': str(folder)}
    proc = await asyncio.create_subprocess_exec(
        str(binary), '--lyra', '--name', 'anDrop Lab', '--address', link.address,
        '--prefix', str(link.network.prefixlen), '--folder', str(folder),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, env=env, limit=131072)
    try:
        yield proc
    finally:
        # Never remove the temporary identity until the worker has actually exited.
        if proc.returncode is None:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()


async def events(proc, commands):
    async def read():
        line = await proc.stdout.readline()
        if not line:
            raise ConnectionError
        msg = json.loads(line)
        if type(msg) is not dict or msg.get('event') == 'discovery_failed':
            raise ConnectionError
        if msg.get('event') == 'identity_failed':
            raise IdentityError('invalid_certificate')
        return msg
    output = asyncio.create_task(read())
    command = asyncio.create_task(commands.get())
    try:
        while True:
            ready, _ = await asyncio.wait((output, command), return_when=asyncio.FIRST_COMPLETED)
            if output in ready:
                yield False, output.result()
                output = asyncio.create_task(read())
            if command in ready:
                yield True, command.result()
                command = asyncio.create_task(commands.get())
    finally:
        output.cancel()
        command.cancel()
        await asyncio.gather(output, command, return_exceptions=True)


class Lab:
    def __init__(self, binary, display):
        self.binary, self.display = binary, display
        self.commands = asyncio.Queue(8)

    async def choose(self, proc, link):
        peers = {}
        async with contextlib.aclosing(events(proc, self.commands)) as stream:
            async for ui, msg in stream:
                if ui:
                    if msg.get('action') == 'authorize':
                        for peer, (token, label) in peers.items():
                            if msg.get('token') == token and sum(n == label for _, n in peers.values()) == 1:
                                return peer, label
                    continue
                if msg.get('event') == 'discovery_ready':
                    if not peers:
                        self.display('scanning')
                    continue
                if msg.get('event') == 'peer':
                    result = candidate(msg, link)
                    if result is None:
                        key = msg.get('id')
                        if not isinstance(key, str) or key not in peers:
                            continue
                        del peers[key]
                        self.display('choose' if peers else 'scanning',
                                     choices=[dict(id=t, name=n) for t, n in peers.values()])
                        continue
                    peer, name = result
                    if peer not in peers and len(peers) >= 20:
                        continue
                    if peer in peers and peers[peer][1] == name:
                        continue
                    peers[peer] = (secrets.token_hex(12), name)
                elif msg.get('event') == 'peer_gone' and msg.get('id') in peers:
                    del peers[msg['id']]
                else:
                    continue
                self.display('choose' if peers else 'scanning',
                             choices=[dict(id=token, name=label) for token, label in peers.values()])

    async def exchange(self, proc, link, selected, root):
        peer, name = selected
        source = root / NAME
        source.write_bytes(DATA)
        addr = peer[4:].split(':')[0]
        self.display('rediscovering')
        phase = 'rediscovering'
        job = prompt = None
        async with contextlib.aclosing(events(proc, self.commands)) as stream:
            async for ui, msg in stream:
                if ui:
                    if msg.get('token') != prompt or not prompt:
                        continue
                    if phase == 'ready' and msg.get('action') == 'send':
                        job = 'trial-' + secrets.token_hex(12)
                        await write(proc, do='send', peer=peer, id=job, files=[str(source)])
                        phase, prompt = 'sending', None
                        self.display(phase)
                    elif phase == 'offer' and msg.get('action') in ('accept', 'decline'):
                        if msg['action'] == 'decline':
                            return await decline(proc, stream, job, 'declined')
                        await write(proc, do='answer', id=job, accept=True)
                        phase, prompt = 'receiving', None
                        self.display(phase)
                    continue
                event, key = msg.get('event'), msg.get('id')
                if event == 'peer' and key == peer:
                    if candidate(msg, link) != selected:
                        return 'changed'
                    if phase in ('rediscovering', 'refreshing'):
                        phase, prompt = 'ready', secrets.token_hex(12)
                        self.display(phase, name=name, token=prompt)
                elif event == 'peer_gone' and key == peer and phase == 'ready':
                    # TTL expiry is not proof of a disconnect. Remove the send
                    # button but keep existing inbound jobs and reply waits alive.
                    phase, prompt = 'refreshing', None
                    self.display(phase)
                elif event == 'asked':
                    if not isinstance(key, str) or not re.fullmatch('xlyra:[a-f0-9-]{36}', key):
                        return 'invalid'
                    if phase in ('ready', 'refreshing', 'waiting') and msg.get('address') == addr and expected_offer(msg):
                        phase, job, prompt = 'offer', key, secrets.token_hex(12)
                        self.display(phase, name=name, token=prompt)
                    else:
                        if phase in ('ready', 'refreshing', 'waiting'):
                            return await decline(proc, stream, key, 'invalid')
                        await write(proc, do='answer', id=key, accept=False)
                elif job and key == job:
                    if phase == 'sending' and event == 'send':
                        state = msg.get('state')
                        if state == 'sent':
                            phase, job = 'waiting', None
                            self.display(phase)
                        elif state not in ('asking', 'sending'):
                            return 'declined' if state == 'declined' else 'send_failed'
                    elif event == 'stored' and phase == 'receiving':
                        return 'verified' if verify(root / 'incoming', msg) else 'mismatch'
                    elif event == 'lost' or (event == 'busy' and msg.get('on') is False):
                        return 'interrupted'

    async def qr(self, image, lifetime):
        self.display('qr', image=base64.b64encode(image).decode('ascii'), seconds=lifetime)

    async def run(self):
        link = await asyncio.to_thread(network)
        if not link:
            return 'no_lan'
        with tempfile.TemporaryDirectory(prefix='anDrop-Lyra-') as temp:
            root = Path(temp)
            incoming = root / 'incoming'
            incoming.mkdir(mode=0o700)
            async with worker(self.binary, link, incoming, root) as proc:
                try:
                    selected = await asyncio.wait_for(self.choose(proc, link), 60)
                except TimeoutError:
                    return 'no_selection'
            self.display('signing_in')
            auth = root / 'identity'
            auth.mkdir(mode=0o700)
            async with temporary_identity(auth, self.qr, authorized=True) as home:
                if link != await asyncio.to_thread(network):
                    return 'changed'
                async with worker(self.binary, link, incoming, home, selected[0]) as proc:
                    return await asyncio.wait_for(self.exchange(proc, link, selected, root), 300)


def display(code, **payload):
    print(json.dumps(dict(code=code, **payload), separators=(',', ':')), flush=True)


async def control(binary):
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=2048)
    transport, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    lab = Lab(binary, display)
    task = asyncio.current_task()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)

    async def input_loop():
        while line := await reader.readline():
            message = json.loads(line)
            if type(message) is not dict or message.get('action') == 'stop':
                break
            await lab.commands.put(message)

    jobs = []
    try:
        if (await reader.readline()).strip() != b'{"action":"discover"}':
            return 'cancelled'
        jobs = [asyncio.create_task(lab.run()), asyncio.create_task(input_loop())]
        done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        return jobs[0].result() if jobs[0] in done else 'cancelled'
    finally:
        for job in jobs:
            if not job.done():
                job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        transport.close()


if __name__ == '__main__':
    os.umask(0o077)
    try:
        result = asyncio.run(control(Path(sys.executable).with_name('nekodrop-xiaomi')))
    except IdentityError as exc:
        result = {'timed_out': 'expired', 'unapproved_endpoint': 'endpoint',
                  'invalid_certificate': 'certificate', 'not_approved': 'not_approved'}.get(str(exc), 'sign_in_failed')
    except asyncio.CancelledError:
        result = 'cancelled'
    except TimeoutError:
        result = 'timeout'
    except Exception:
        result = 'interrupted'
    with contextlib.suppress(BrokenPipeError):
        display(result, finished=True)
