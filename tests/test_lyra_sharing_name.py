# SPDX-License-Identifier: GPL-3.0-only
"""Local Lyra names through the ordinary sender and receiver, up to consent."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
import lyra_advertise as ad
import lyra_receive as rx
import lyra_transfer as tx
from lyra_discovery import lyra_wlan_candidate

if __package__:
    from .test_lyra_advertise import DEVICE, LINK, PORT, reply
    from .test_lyra_channel import pair
else:
    from test_lyra_advertise import DEVICE, LINK, PORT, reply
    from test_lyra_channel import pair


def sync_name(link, tag):
    physical = tx.fields(tx.fields(tx.fields(link.sent[0][4:])[2])[2])
    device = tx.fields(tx.fields(physical[tag])[2])
    return device[6].decode()


class SharingName(unittest.TestCase):
    def test_advertised_label_matches_channel_name(self):
        for raw, expected in (
            ('anDrop Mac', 'anDrop Mac'), ('', 'anDrop'), (' \u3000 ', 'anDrop'),
            (' 家\u3000Mac ', '家 Mac'), ('A\u00a0\u2009B\u202fC', 'A  B C'),
            ('Ｃafe\u0301', 'Ｃafé'), ('a' * 61 + '家', 'a' * 61 + '家'),
            ('a' * 62 + '家', 'a' * 62), ('a' * 62 + 'e\u0301!', 'a' * 62 + 'é'),
        ):
            with self.subTest(raw=raw):
                name = tx.sharing_name(raw)
                self.assertEqual(name, expected)
                self.assertEqual(lyra_wlan_candidate(reply(ad._txt(PORT, DEVICE, name))).name, expected)


class OrdinarySend(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'note.pdf'
        self.file.write_bytes(b'x')
        self.events = self.enterContext(patch.object(engine, 'emit'))
        self.enterContext(patch.object(tx, 'emit', self.events))
        self.model = engine.Engine()
        self.model.lyra_receiver = rx.LyraReceiver(self.model, self.events)
        self.model.discovering = True
        self.model.native_discovery = Mock()
        self.model.native_discovery.select.return_value = SimpleNamespace(
            name='fixture', handle='fixture', host='memory', port=PORT, interface='memory', scope=0)

    def states(self):
        return [c.kwargs['state'] for c in self.events.call_args_list
                if c.args == ('transfer',) and c.kwargs['direction'] == 'send']

    async def test_invalid_name_fails_before_connect_and_releases_sender(self):
        for raw in ('\tMac', 'Mac\n', 'A\x00B', 'A\u2028B', 'A\u2029B', 'A\u200bB',
                    'A\u202eB', 'A\u0378B', 'A\ue000B', 'A\ud800B', 'a' * 64 + '\x7f'):
            with self.subTest(raw=raw), patch.object(tx.LyraKCP, 'connect', side_effect=OSError) as dial:
                self.events.reset_mock()
                self.model.name = raw
                await self.model.send('lyra:fixture', [self.file])
                dial.assert_not_called()
                self.assertEqual(self.states(), ['preparing', 'failed'])
                self.assertFalse(self.model.outgoing)
                with self.assertRaises(ValueError):
                    ad._txt(PORT, DEVICE, tx.sharing_name(raw))

    async def test_receiver_publishes_normalized_name(self):
        self.model.name = '家\u3000Mac'
        listener = self.model.lyra_receiver
        with patch.object(listener, '_eligible', return_value=True), patch.object(listener, '_listen') as listen:
            listener.sync()
            await listener._task
            listen.assert_awaited_once_with('家 Mac')

    async def test_normalized_name_in_both_sync_frames_and_received_offer(self):
        self.model.name = '家\u3000Mac'
        validate = tx.lyra_channel.bundle_id
        for app_id in ('com.takeruf.anDrop', 'com.takeruf.anDrop.beta'):
            def host_id(value=None):
                return validate(app_id if value is None else value)

            with (self.subTest(app_id=app_id), patch.object(tx, 'bundle_id', host_id),
                  patch.object(tx.lyra_channel, 'bundle_id', host_id)):
                self.events.reset_mock()
                await self.check_offer(app_id)

    async def check_offer(self, app_id):
        receiver = engine.Engine()
        receiver.name = 'Cafe\u0301\u00a0Mac'
        receiver.destination = str(self.file.parent)
        session = receiver.session = dict(id='01' * 16, protocol='lyra', direction='receive')
        left, right = pair()
        left.close, right.close = Mock(), Mock()

        @asynccontextmanager
        async def memory_lane(link, host, exchange):
            await exchange.send(tx.frame(1, tx.integer(3, PORT), tx.node(5, 4, bytes(16)),
                                         tx.node(1, 5, b'\x01')))
            yield None, None  # Stop at the first consent prompt, before any file data.

        with (patch.object(tx.LyraKCP, 'connect', return_value=left) as dial,
              patch.object(tx, 'open_stream', return_value=Mock()) as stream,
              patch.object(rx, 'interfaces', return_value=[LINK]),
              patch.object(rx, 'tcp_lane', memory_lane),
              patch.object(rx, 'manifest', wraps=rx.manifest) as manifest,
              patch.object(receiver, 'approve_receive', side_effect=asyncio.CancelledError) as consent):
            sending = asyncio.create_task(self.model.send('lyra:fixture', [self.file]))
            receiving = asyncio.create_task(rx.receive(receiver, self.events, LINK, '192.168.0.4',
                                                        DEVICE, right, session))
            try:
                await asyncio.wait((sending, receiving), timeout=3, return_when=asyncio.FIRST_COMPLETED)
            finally:
                sending.cancel()
                receiving.cancel()
                await asyncio.gather(sending, receiving)
        dial.assert_awaited_once()
        self.assertEqual(self.states(), ['preparing', 'connecting', 'waiting', 'cancelled'])
        consent.assert_awaited_once()
        self.assertEqual(sync_name(left, 3), '家 Mac')
        self.assertEqual(sync_name(right, 4), 'Café Mac')
        offer = manifest.call_args.args[0]
        self.assertEqual(offer[2].decode(), '家 Mac')
        self.assertEqual(offer[10].decode(), app_id)
        self.assertEqual(self.model.name, '家\u3000Mac')
        stream.return_value.write.assert_not_called()
