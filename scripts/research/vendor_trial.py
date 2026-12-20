# SPDX-License-Identifier: GPL-3.0-only
"""Drive the anDrop trial lifecycle with local vendor experiments.

This module lives outside the application. It owns both ends of every test
and accepts no addresses, credentials, file paths or radio input. The Swift
host test replays the resulting in-memory trial events, including consent.
"""
import argparse
import asyncio
from dataclasses import dataclass
from pathlib import Path
import runpy
import secrets
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent.parent / 'Sources'), str(HERE), str(HERE / 'xiaomi-lyra-route')]
from engine import Engine
from transfer_trial import TransferTrial, DATA, NAME, DIGEST


@dataclass(frozen=True)
class Receipt:
    saved: bytes
    confirmed: bool


async def xiaomi():
    # The control sequence and file checks run at the MiShare Packet boundary.
    # This local path has no Android system service or NetBus connection.
    import xiaomi_fixture as f
    from xiaomi_transfer import FilePacket, Peer, Transfer
    with tempfile.TemporaryDirectory() as folder, Transfer(Peer.PHONE, Path(folder)) as tx:
        tx.control(tx.sender, f.OFFER)
        tx.control(tx.receiver, f.ACCEPT)
        tx.receive_file(tx.sender, FilePacket(f.FILE, f.NAME, (DATA,)))
        tx.control(tx.sender, f.COMPLETE)
        saved = tx.destination.read_bytes()
        tx.control(tx.receiver, f.DONE)
        return Receipt(saved, tx.state == 'complete')


async def vivo():
    # The receiving code checks the task, size and SHA-256 and sends status 1.
    # The loopback sender also has to observe that status before it returns.
    from vivo_large_transfer import fixture_tls, phone_to_pc
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source, destination = root / NAME, root / 'inbox'
        source.write_bytes(DATA)
        destination.mkdir()
        task, written = await phone_to_pc('retry', source, destination, DIGEST, *fixture_tls(root))
        return Receipt((destination / NAME).read_bytes(), bool(task) and written > len(DATA))


def _honor_worker():
    # The signed DFile workers only get the lab sandbox and loopback. Exchange
    # checks both DTCP completion and file publication before returning.
    lab = runpy.run_path(str(HERE / 'honor-dtcp-handoff.py'))
    with tempfile.TemporaryDirectory(dir='/private/tmp', prefix='androp-dfile.') as folder:
        # DFile workers can write only inside this fixture. Scope all temporary
        # files to it in this dedicated child, never in the host application.
        tempfile.tempdir = folder
        root = Path(folder)
        source, destination = root / NAME, root / 'inbox'
        source.write_bytes(DATA)
        destination.mkdir()
        lab['build'](root)
        lab['exchange'](root, source, destination, lab['DEFAULT_HMTP_PORT'])
        sys.stdout.buffer.write((destination / NAME).read_bytes())


async def honor():
    process = await asyncio.create_subprocess_exec(
        sys.executable, '-B', str(Path(__file__).resolve()), '--honor-worker',
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE)
    work = asyncio.create_task(process.communicate())
    try:
        data, _ = await asyncio.shield(work)
        return Receipt(data, process.returncode == 0)
    except asyncio.CancelledError:
        # Allow the sandbox workers to close and remove their staging directory.
        await asyncio.gather(work, return_exceptions=True)
        raise


ADAPTERS = {'xiaomi': xiaomi, 'vivo': vivo, 'honor': honor}


class LocalTrial(TransferTrial):
    actions = ('offline',)

    def __init__(self, engine, emit, adapter):
        super().__init__(engine, emit)
        self.adapter = adapter

    async def execute(self, op):
        if op != 'offline':
            return 'trial_failed'
        if not await self.decision('trial_local_offer'):
            return 'trial_local_declined'
        if self.engine.busy or self.engine.discovering or not self.engine.scan_enabled:
            return 'trial_busy'
        self.stage('trial_local_transferring')
        async with asyncio.timeout(60):
            receipt = await self.adapter()
        if (not isinstance(receipt, Receipt) or receipt.confirmed is not True
                or type(receipt.saved) is not bytes or receipt.saved != DATA):
            return 'trial_local_incomplete'
        return 'trial_local_verified'


async def exercise(adapter, *, approve=True):
    """Simulate the user's one-shot decision for a disposable local test only."""
    engine, events = Engine(), []
    session = secrets.token_hex(16)
    command = dict(command='trial', session=session)
    ready = asyncio.Event()

    def emit(event, **fields):
        if event == 'trial':
            events.append(fields)
            ready.set()

    engine.trial = LocalTrial(engine, emit, adapter)
    await engine.command(dict(command, action='offline'))
    try:
        await asyncio.wait_for(ready.wait(), 3)
        if events[0]['code'] == 'trial_local_offer':
            await engine.command(dict(command, action='decision', prompt=events[0]['prompt'], accept=approve))
        _, pending = await asyncio.wait({engine.trial.job}, timeout=70)
        if pending:
            raise TimeoutError('Local trial timed out')
        await engine.trial.job
    finally:
        if not engine.trial.job.done():
            engine.trial.job.cancel()
            await asyncio.gather(engine.trial.job, return_exceptions=True)
    if (not events[-1].get('finished') or any(e['session'] != session for e in events)
            or engine.peers or engine.devices or engine.outgoing or engine.session):
        raise RuntimeError('unexpected local trial state')
    return events


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vendor', choices=(*ADAPTERS, 'all'))
    args = parser.parse_args()
    for name in ADAPTERS if args.vendor == 'all' else (args.vendor,):
        for accept, expected in ((False, 'trial_local_declined'), (True, 'trial_local_verified')):
            events = await exercise(ADAPTERS[name], approve=accept)
            print(name, ' > '.join(e['code'] for e in events), flush=True)
            if events[-1]['code'] != expected:
                raise SystemExit('Local transfer did not finish as expected')


if __name__ == '__main__':
    if sys.argv[1:] == ['--honor-worker']:
        _honor_worker()
    else:
        asyncio.run(main())
