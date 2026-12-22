# SPDX-License-Identifier: GPL-3.0-only
import asyncio
import hashlib
import ipaddress
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from engine import Engine, t
from lyra_control import CONVERSATION, HEADER, PUSH, envelope, message
from lyra_listen import listen
from network_routes import LANAddress


def sync_frame(device):
    info = message((3, 128))
    if device is not None:
        info += message((2, device))
    return envelope(9, message((2, 1), (3, info)))


class LyraReceiveKindTests(unittest.IsolatedAsyncioTestCase):
    async def check_receive(self, device, kind, label, language, *, following=b''):
        frame = sync_frame(device)
        payload = frame + following
        packet = HEADER.pack(CONVERSATION, PUSH, 0, 128, 0, 0, 0, len(payload)) + payload
        link = LANAddress('en0', '192.168.0.3', ipaddress.ip_network('192.168.0.0/24'))
        sock = MagicMock()
        sock.__enter__.return_value.getsockname.return_value = (link.address, 5000)
        data = b'abc'
        engine = Engine()
        engine.lyra_name = 'Mac'
        ready = asyncio.Event()
        events = []

        def emit(event, **fields):
            if event == 'transfer':
                events.append(fields)
                if fields['state'] == 'request':
                    ready.set()

        async def accept_service(receiver, _ident, _name, _stage):
            self.assertEqual(await receiver.control.read(), frame)

        async def receive(_inbox, approve, save, _stage, _progress, *, batch):
            self.assertTrue(await approve('sample.txt', len(data)))
            await save('sample.txt', data, None)
            await save('sample.txt', None, hashlib.sha256(data).hexdigest())
            return True

        with (
            tempfile.TemporaryDirectory() as destination,
            patch('engine.LANG', language),
            patch('engine.emit', emit),
            patch('lyra_listen.interfaces', return_value=[link]),
            patch('lyra_listen.announce'),
            patch('lyra_listen.lan_socket', return_value=sock),
            patch.object(asyncio.get_running_loop(), 'sock_recvfrom',
                         AsyncMock(return_value=(packet, ('192.168.0.4', 5001)))),
            patch('lyra_listen.Control.send', new_callable=AsyncMock),
            patch('lyra_listen.Receiver.accept_service', accept_service),
            patch('lyra_listen.Inbox.receive', receive),
            patch('android_files.mark_download'),
        ):
            engine.destination = destination
            task = asyncio.create_task(listen(engine, emit, t))
            engine.lyra_listener = task
            try:
                await asyncio.wait_for(ready.wait(), 2)
                request, = events
                self.assertIn(request['id'], engine.decisions)
                self.assertEqual(list(Path(destination).iterdir()), [])
                await engine.command(dict(command='decision', id=request['id'], accept=True))
                await asyncio.wait_for(task, 2)
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.assertEqual([event['state'] for event in events], ['request', 'confirming', 'complete'])
            complete = events[-1]
            for event in (request, complete):
                self.assertEqual((event['peer'], event['device_kind'], event['device_brand']),
                                 (label, kind, 'Xiaomi'))
                self.assertEqual((event['device_identifier'], event['transport_identifier']), ('', ''))
            self.assertEqual(complete['id'], request['id'])
            saved, = complete['files']
            self.assertEqual(Path(saved['path']).read_bytes(), data)

    async def test_explicit_kind_reaches_approval_and_completion(self):
        for hint, kind, en, zh in (
            (1, 'phone', 'Xiaomi phone (unverified)', '小米手机（未经验证）'),
            (2, 'tablet', 'Xiaomi tablet (unverified)', '小米平板（未经验证）'),
        ):
            for language, label in (('en', en), ('zh', zh)):
                with self.subTest(kind=kind, language=language):
                    device = message((5, hint), (6, b'Unverified sender name'))
                    await self.check_receive(device, kind, label, language)

    async def test_unknown_kind_still_reaches_approval_and_completion(self):
        following = sync_frame(message((5, 2)))
        for device in (None, message((6, b'Xiaomi tablet')), message((5, 21)),
                       message((5, b'2')), b'\x28\x80'):
            for language, label in (('en', 'Xiaomi device (unverified)'),
                                    ('zh', '小米设备（未经验证）')):
                with self.subTest(device=device, language=language):
                    await self.check_receive(device, 'unknown', label, language, following=following)
