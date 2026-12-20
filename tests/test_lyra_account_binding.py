# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic registrations and anonymous, local engine IPC only."""
import asyncio
import base64
import json
from pathlib import Path
import socket
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
BETA = ROOT / 'scripts/research/xiaomi-beta'
sys.path[:0] = [str(ROOT / 'Sources'), str(BETA), str(BETA.parent / 'lyra-lab')]
import engine
import lyra_account_binding as ipc
import xiaomi_link


def bind(data):
    return json.dumps({'command': 'bind', 'record': base64.b64encode(data).decode()}).encode() + b'\n'


CLEAR = b'{"command":"clear"}\n'
OFFLINE_BIND = b'{"command":"bind","record":"e30="}\n'
FIRST, SECOND = b'synthetic-record-A', b'synthetic-record-B'


class Binding(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for name in ('_androp_xiaomi_beta', '_androp_xiaomi_account_beta'):
            self.enterContext(patch.object(sys, name, True, create=True))
        self.enterContext(patch.object(socket, 'getaddrinfo', side_effect=AssertionError))
        self.enterContext(patch.object(socket.socket, 'connect', side_effect=AssertionError))
        self.events = asyncio.Queue()
        self.emit = self.enterContext(patch.object(engine, 'emit', side_effect=self.event))
        self.model = engine.Engine()
        self.binding = self.model.xiaomi_binding
        self.now = 100.0
        self.enterContext(patch.object(ipc, 'time', SimpleNamespace(time=lambda: self.now)))
        self.real_validate = xiaomi_link.validate_record
        self.validator = self.enterContext(patch.object(xiaomi_link, 'validate_record', side_effect=self.validate))
        self.host, self.child = socket.socketpair()
        self.host.setblocking(False)
        self.child.setblocking(False)
        self.addCleanup(self.host.close)
        self.addCleanup(self.child.close)
        self.task = None

    def event(self, event, **payload):
        if event == 'xiaomi_binding':
            self.events.put_nowait(payload)

    def validate(self, data):
        if data == b'expired':
            raise xiaomi_link.LinkError('expired')
        if data not in (FIRST, SECOND):
            raise ValueError('synthetic-parser-error')
        return {'expiresAt': 110}

    async def asyncTearDown(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.assertTrue(self.events.empty())
        for marker in (FIRST, SECOND, b'synthetic-parser-error'):
            self.assertNotIn(marker.decode(), str(self.emit.call_args_list))
            self.assertNotIn(base64.b64encode(marker).decode(), str(self.emit.call_args_list))

    async def send(self, raw):
        if self.task is None:
            self.task = asyncio.create_task(self.binding.watch(self.child))
        await asyncio.get_running_loop().sock_sendall(self.host, raw)

    async def state(self, expected):
        async with asyncio.timeout(2):
            self.assertEqual(await self.events.get(), {'state': expected})

    def inactive(self):
        self.assertFalse(self.binding.active)
        with self.assertRaises(RuntimeError):
            self.binding.record()

    async def test_flags_no_ipc_and_normal_commands_cannot_bind(self):
        for beta, account in ((False, False), (False, True), (True, False), (1, True), (True, 1)):
            with patch.object(sys, '_androp_xiaomi_beta', beta), patch.object(sys, '_androp_xiaomi_account_beta', account):
                self.assertIsNone(engine.Engine().xiaomi_binding)
        await self.model.command(json.loads(bind(FIRST)))
        self.inactive()
        self.validator.assert_not_called()
        with patch('lyra_transfer.send_selected') as sender, patch.object(self.model, 'send_selected') as other:
            await self.model.send('lyra:synthetic', [])
            sender.assert_not_called()
            other.assert_not_called()
        self.assertEqual(self.emit.call_args.kwargs['state'], 'failed')

    async def test_fragmentation_coalescing_revalidation_rebind_and_eof(self):
        await self.send(bind(FIRST)[:-1])
        await asyncio.sleep(0)
        self.inactive()
        await self.send(b'\n')
        await self.state('ready')
        generation = self.binding.generation
        self.assertTrue(self.binding.record() == FIRST)
        await self.model.command({'command': 'clear'})
        self.assertTrue(self.binding.active)
        await self.send(bind(FIRST) + bind(SECOND))
        await self.state('ready')
        self.assertEqual(self.validator.call_count, 3)
        self.assertEqual(self.binding.generation, generation + 1)
        self.assertTrue(self.binding.record() == SECOND)
        await self.send(CLEAR + CLEAR + bind(FIRST))
        await self.state('off')
        await self.state('ready')
        self.host.shutdown(socket.SHUT_WR)
        await self.state('off')
        await self.task
        self.inactive()
        self.assertEqual(self.child.fileno(), -1)

    async def test_local_validator_with_synthetic_registration_and_tampering(self):
        if __package__:
            from . import test_lyra_account_auth as fixture
        else:
            import test_lyra_account_auth as fixture
        signer = fixture.key()
        issuer = fixture.issue(fixture.subject('test issuer'), signer, signer, ca=True)
        raw = fixture.registration(fixture.MAC_A, fixture.key(), issuer, signer)
        self.validator.side_effect = self.real_validate
        await self.send(bind(raw))
        await self.state('ready')
        self.assertTrue(self.binding.record() == raw)
        await self.send(bind(raw.replace(fixture.MAC_A.encode(), fixture.MAC_B.encode())))
        await self.state('invalid')
        self.inactive()
        await self.send(bind(fixture.registration(fixture.MAC_A, fixture.key(), issuer, signer, end=-1)))
        await self.state('expired')
        self.inactive()
        self.assertEqual(self.emit.call_count, 3)

    async def test_rebind_restarts_receiver_and_retires_old_picker_selection(self):
        from lyra_discovery import LyraWLAN
        from lyra_receive import LyraReceiver
        from native_discovery import NativeDiscovery
        receiver = self.model.lyra_receiver = LyraReceiver(self.model, self.emit)
        picker = self.model.native_discovery = NativeDiscovery(self.model, self.emit, lyra_only=True)
        self.model._observe_enabled = True

        async def idle(*args):
            await asyncio.Future()

        self.enterContext(patch.object(receiver, '_listen', idle))
        self.enterContext(patch.object(picker, '_listen', idle))
        self.enterContext(patch.object(self.model, 'publish_peers'))
        receiver.sync()
        self.assertIsNone(receiver._task)
        await self.send(bind(FIRST))
        await self.state('ready')
        previous = receiver._task
        self.assertIsNotNone(previous)
        await self.send(bind(SECOND))
        await self.state('ready')
        self.assertTrue(previous.cancelled())
        self.assertIsNot(previous, receiver._task)
        self.assertIsNotNone(receiver._task)
        await self.model.command({'command': 'scan', 'value': True})
        candidate = LyraWLAN(12345, 'test', 10, 1, record_tag=b'tag',
                             account_tag=b'account', owners=frozenset({b'owner'}))
        picker._found(candidate, '192.0.2.1', 'en0', 0)
        row, = picker.rows()
        self.assertIsNotNone(picker.select(row['id']))
        await self.send(bind(FIRST))
        await self.state('ready')
        self.assertIsNone(picker.select(row['id']))
        await self.send(CLEAR)
        await self.state('off')
        self.assertFalse(picker._active)
        self.assertIsNone(receiver._task)
        await asyncio.gather(*self.model.jobs, return_exceptions=True)

    async def test_syntax_canonical_base64_and_validation_fail_closed(self):
        for raw in (
            b'\xff', b'[]', b'', b'\xef\xbb\xbf{}', b'{"command":"clear"}\r',
            b'{"command":"bind","record":"YQ==","record":"YQ=="}',
            b'{"command":"bind","command":"clear"}', b'{"command":"clear","record":null}',
            b'{"command":"link"}', b'{"command":"bind","record":3}',
            b'{"command":"bind","record":"YR=="}', b'{"command":"bind","record":"YQ== "}',
            b'{"command":"bind","record":"-_=="}', b'{"command":"bind","record":"YQ==","x":1}',
        ):
            await self.send(bind(FIRST) + raw + b'\n')
            await self.state('ready')
            await self.state('invalid')
            self.inactive()
        self.assertTrue(all(c.args == (FIRST,) for c in self.validator.call_args_list))
        await self.send(bind(FIRST) + bind(b'invalid') + bind(b'expired'))
        for expected in ('ready', 'invalid', 'expired'):
            await self.state(expected)
        self.inactive()

    async def test_byte_limit_includes_lf_discard_to_next_lf_and_partial_eof(self):
        line = bind(FIRST)
        await self.send(b' ' * (24000 - len(line)) + line)
        await self.state('ready')
        await self.send(b' ' * 24000)
        await self.state('invalid')
        self.inactive()
        await self.send(bind(SECOND) + CLEAR + bind(FIRST))
        await self.state('off')
        await self.state('ready')
        self.assertEqual(self.validator.call_count, 2)
        await self.send(CLEAR[:-1])
        self.host.shutdown(socket.SHUT_WR)
        await self.state('invalid')
        await self.task
        self.inactive()

    async def test_expiry_without_newline_while_waiting_for_approval(self):
        self.now = 109.96
        await self.send(bind(FIRST) + b'{')
        await self.state('ready')
        session = dict(id='approval', direction='receive', protocol='lyra', central='', count=1)
        self.model.session = session
        session['task'] = asyncio.create_task(self.model.approve_receive(session, {'totalSize': 1}))
        await asyncio.sleep(0)
        self.assertIn('approval', self.model.decisions)
        self.now = 110
        self.inactive()
        await self.state('expired')
        self.assertTrue(session['cancel_requested'])
        self.assertNotIn('approval', self.model.decisions)
        self.assertIsNone(self.model.session)

    async def test_rotation_waits_for_old_lyra_jobs_only(self):
        await self.send(bind(FIRST))
        await self.state('ready')
        generation = self.binding.generation
        stopping, finish = asyncio.Event(), asyncio.Event()

        async def transfer():
            try:
                await asyncio.Future()
            finally:
                stopping.set()
                await finish.wait()

        job = asyncio.create_task(transfer())
        session = dict(id='old', protocol='lyra', direction='send', task=job)
        other = dict(id='other', protocol='other', task=Mock())
        self.model.outgoing.update(old=session, other=other)
        await self.send(bind(SECOND))
        async with asyncio.timeout(2):
            await stopping.wait()
        self.inactive()
        self.assertGreater(self.binding.generation, generation)
        self.assertTrue(self.events.empty())
        finish.set()
        await self.state('ready')
        self.assertTrue(job.done() and session['cancel_requested'])
        self.assertEqual(list(self.model.outgoing), ['other'])
        other['task'].cancel.assert_not_called()
        self.assertTrue(self.binding.record() == SECOND)

    async def test_ordinary_engine_owns_reader_and_closes_on_shutdown(self):
        loop = asyncio.get_running_loop()
        self.enterContext(patch.object(sys, 'argv', ['anDropEngine', '--xiaomi-linked-engine']))
        sys._androp_xiaomi_input = self.child
        self.addCleanup(vars(sys).pop, '_androp_xiaomi_input', None)
        for method in ('connect_read_pipe', 'add_signal_handler', 'remove_signal_handler'):
            self.enterContext(patch.object(loop, method))
        self.enterContext(patch.object(self.model, 'scanning', new_callable=AsyncMock))
        self.enterContext(patch.object(self.model.huawei, 'run', new_callable=AsyncMock))

        async def stdin():
            await loop.sock_sendall(self.host, bind(FIRST))
            await self.state('ready')
            self.assertTrue(self.binding.active)
            self.assertFalse(hasattr(sys, '_androp_xiaomi_input'))
            return b''

        with patch.object(asyncio.StreamReader, 'readline', side_effect=stdin):
            await self.model.run()
        self.inactive()
        self.assertEqual(self.child.fileno(), -1)


# Execute the hook in a fresh interpreter so descriptor 2 of the test runner
# never changes. All bundle metadata is synthetic, supplied from memory.
_HOOK = r"""
import asyncio, io, os, plistlib, runpy, socket, sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path[:0] = ['Sources', 'scripts/research/xiaomi-beta', 'scripts/research/lyra-lab']
case = sys.argv.pop(1)

def forbidden(*args, **kwargs):
    os._exit(90)

def audit(event, args):
    if event in ('socket.connect', 'socket.bind', 'socket.sendto', 'socket.getaddrinfo',
                 'socket.gethostbyname', 'subprocess.Popen', 'os.system') or (
            event == 'socket.__new__' and args[1] not in (-1, socket.AF_UNIX)):
        forbidden()

sys.addaudithook(audit)
import lyra_channel
diagnostic = any(arg.partition('=')[0] == '--xiaomi-binding-offline-check' for arg in sys.argv[1:])
if diagnostic:
    # Import the real account modules without TLS, Bluetooth or an engine.
    sys.modules['aiohttp'] = SimpleNamespace()
    sys.modules['engine'] = SimpleNamespace(
        Engine=forbidden, LANTrace=forbidden, TransferError=ValueError, emit=forbidden,
        t=forbidden, transfer_error_detail=forbidden, transfer_failure_fields=forbidden)
    import lyra_account_binding, xiaomi_link
    xiaomi_link.main = forbidden
    checked = []
    validate = xiaomi_link.validate_record
    def check(data):
        if data != b'{}':
            forbidden()
        checked.append(True)
        return validate(data)
    xiaomi_link.validate_record = check
    if case == 'missing-library':
        sys.modules['lyra_account_channel'] = None
    if case == 'ignore-clear':
        decode = lyra_account_binding._decode
        lyra_account_binding._decode = lambda line: ('invalid', None, 0) if b'clear' in line else decode(line)
    if case == 'fragmented':
        receive = asyncio.SelectorEventLoop.sock_recv
        asyncio.SelectorEventLoop.sock_recv = lambda loop, sock, size: receive(loop, sock, 1)
    if case == 'no-eof':
        timeout = asyncio.timeout
        asyncio.timeout = lambda seconds: timeout(0.1)
elif '--xiaomi-offline-check' in sys.argv:
    import ssl
    ssl.SSLContext.set_default_verify_paths = lambda self: None
    sys.modules['bleak'] = SimpleNamespace(BleakClient=forbidden, BleakScanner=forbidden)

if case == 'vendor':
    sys._androp_vendor_beta = True
if case == 'wrong-platform':
    sys.platform = 'linux'
sys._androp_xiaomi_account_beta = case != 'missing'
sys.frozen = case != 'unfrozen'
sys.executable = '/synthetic.app/Contents/Resources/Engine/anDropEngine'
bundle = 'com.takeruf.anDrop.beta' if case != 'wrong' else 'com.takeruf.anDrop'
def plist(path, *args, **kwargs):
    assert str(path) == '/synthetic.app/Contents/Info.plist'
    if case == 'unreadable':
        raise OSError
    return io.BytesIO(plistlib.dumps({'CFBundleIdentifier': bundle}))
with patch.object(Path, 'open', plist):
    try:
        runpy.run_path('scripts/research/xiaomi-beta/worker.py')
    except SystemExit as exc:
        if diagnostic and exc.code == 0 and (checked != [True] or not all(name in sys.modules for name in
                ('lyra_account_channel', 'lyra_account_auth', 'identity'))):
            forbidden()
        raise
    except Exception:
        forbidden()  # An uncaught exception must not pass as a controlled exit 1.
if sys.argv[1:] != ['--xiaomi-linked-engine']:
    forbidden()
channel = sys._androp_xiaomi_input
assert not channel.get_inheritable() and not channel.getblocking()
assert os.path.samestat(os.fstat(2), os.stat(os.devnull))
os.write(2, b'ignored')
assert channel.recv(64) == b'{"command":"clear"}\n'
channel.close()
"""


class Worker(unittest.TestCase):
    def run_hook(self, case, *args, data=CLEAR, null=False):
        kind = socket.SOCK_DGRAM if case == 'datagram' else socket.SOCK_STREAM
        host, child = socket.socketpair(type=kind)
        with host, child:
            host.sendall(data)
            if kind == socket.SOCK_STREAM and case != 'no-eof':
                host.shutdown(socket.SHUT_WR)
            result = subprocess.run([sys.executable, '-I', '-B', '-c', _HOOK, case, *args], cwd=ROOT,
                                    stdin=subprocess.PIPE if case == 'stdin' else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL if null else child,
                                    timeout=12)
            child.close()
            if result.returncode == 0:
                host.settimeout(2)
                self.assertEqual(host.recv(64), b'')
            return result

    def test_linked_flag_needs_exact_args_build_bundle_and_stream(self):
        flag = '--xiaomi-linked-engine'
        for case in ('missing', 'wrong', 'unreadable', 'unfrozen', 'wrong-platform', 'vendor', 'extra', 'ok'):
            with self.subTest(case=case):
                args = [flag, '--xiaomi-account'] if case == 'extra' else [flag]
                result = self.run_hook(case, *args)
                self.assertEqual(result.returncode, 0 if case == 'ok' else 2)
                self.assertEqual(result.stdout, b'')

    def test_only_linked_descriptor_failure_allows_restart(self):
        flag = '--xiaomi-linked-engine'
        for case in ('null', 'datagram', 'wrong', 'unreadable', 'missing', 'vendor', 'unfrozen', 'wrong-platform'):
            with self.subTest(case=case):
                result = self.run_hook(case, flag, null=case != 'datagram')
                self.assertEqual(result.returncode, 78 if case in ('null', 'datagram') else 2)
                self.assertEqual(result.stdout, b'')
        for args in ((flag, flag), (flag + '=1',), (flag, '--xiaomi-account')):
            with self.subTest(args=args):
                self.assertEqual(self.run_hook('extra', *args, null=True).returncode, 2)

    def test_binding_offline_check_requires_account_build_exact_args_and_ipc(self):
        flag = '--xiaomi-binding-offline-check'
        fixture = OFFLINE_BIND + CLEAR
        for case in ('ok', 'fragmented', 'missing', 'vendor', 'unfrozen', 'wrong-platform', 'wrong',
                     'datagram', 'null', 'stdin', 'missing-library', 'ignore-clear', 'no-eof'):
            with self.subTest(case=case):
                result = self.run_hook(case, flag, data=fixture, null=case == 'null')
                if case in ('ok', 'fragmented'):
                    self.assertEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, b'Xiaomi binding offline check passed\n')
                else:
                    bad_build = case in ('missing', 'vendor', 'unfrozen', 'wrong-platform')
                    self.assertEqual(result.returncode, 2 if bad_build else 1)
                    self.assertEqual(result.stdout, b'')
        for args in ((flag, flag), (flag + '=1',), (flag, '--xiaomi-account'), ('--xiaomi-linked-engine', flag)):
            with self.subTest(args=args):
                result = self.run_hook('extra', *args, data=fixture)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b'')

    def test_binding_offline_check_accepts_only_the_fixture(self):
        fixture = OFFLINE_BIND + CLEAR
        for data in (b'', OFFLINE_BIND, CLEAR, CLEAR + OFFLINE_BIND, fixture + CLEAR, fixture[:-1],
                     fixture.replace(b'e30=', b'YQ=='), bind(b'{}') + CLEAR,
                     b'{"command":"link","consent":true}\n'):
            with self.subTest(data=data):
                result = self.run_hook('fragmented', '--xiaomi-binding-offline-check', data=data)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b'')

    def test_offline_check_with_and_without_account_flag(self):
        for case in ('missing', 'account'):
            result = self.run_hook(case, '--xiaomi-offline-check')
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b'Xiaomi offline check passed\n')
