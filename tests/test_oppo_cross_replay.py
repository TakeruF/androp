# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Offline sender replays for Engine.receive. No Bluetooth, network or OEM software.

Control order follows scripts/research/post-discovery.md, oppo-cross-brand.md
and virtual-union/wire/ReturnServer.java. The OShare Union example uses a
synthetic ZIP to exercise Mac approval and saving. Its file bytes and the
simulated transport are not observations of an OEM transfer.
"""
import asyncio
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine as eng
from transfer_trial import DATA, NAME


def archive(profile):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, 'w') as output:
        entry = zipfile.ZipInfo('0/' + NAME if profile == 'xiaomi' else NAME)
        if profile == 'vivo':
            entry.extract_version = 10
        output.writestr(entry, DATA)
    if profile == 'vivo':
        raw.truncate(output.start_dir)  # One stored local record, no central directory.
        raw.getbuffer()[7] |= 0x08  # PD2224 sets the UTF-8 flag even for ASCII names.
    return raw.getvalue()


class CrossReplayTests(unittest.IsolatedAsyncioTestCase):
    async def replay(self, profile, accept=True, bandwidth_index=None):
        receiver = eng.Engine()
        session = {'id': 'lab', 'direction': 'receive', 'central': 'lab',
                   'count': 1, 'peer': 'Lab', 'local_address': '127.0.0.1'}
        receiver.session = session
        task = '1' * 32
        offer = {'id': task, 'senderName': 'Lab', 'senderId': task[:12], 'fileName': NAME,
                 'mimeType': 'text/plain', 'fileCount': 1, 'totalSize': len(DATA)}
        if profile == 'xiaomi':
            offer['taskId'] = task
        hello = {'versions': [1]} if profile in ('vivo', 'oppo_union') else {'version': 1, 'versions': [1]}
        version_index = 1 if profile == 'oppo' else 0
        # OShare 17.25.5 mb.h.O(1) reuses action index 0 for the offer.
        offer_index = 0 if profile == 'oppo_union' else version_index + 1
        incoming = [
            eng.wire('action', version_index, 'versionNegotiation', hello),
            eng.wire('action', offer_index, 'sendRequest', offer),
            eng.wire('ack', 100, 'status'),
        ]
        if bandwidth_index is not None:
            incoming.insert(0, eng.wire('action', bandwidth_index, 'wlanBandwidth'))
        replies, requests, before_get = [], [], []
        bandwidth_ack = asyncio.Event()

        async def receive():
            if len(incoming) == 3 and bandwidth_index is None:
                if profile == 'oppo':
                    await bandwidth_ack.wait()  # Legacy peer waits for implicit ACK.
                else:
                    # The first frame arrives after the no-UDP measurement completes.
                    await asyncio.sleep(.5 if profile == 'oppo_union' else .01)
            return SimpleNamespace(type=eng.WSMsgType.TEXT, data=incoming.pop(0))

        async def reply(message):
            replies.append(eng.parse_wire(message))
            if replies[-1][2] == 'wlanBandwidth':
                bandwidth_ack.set()

        def event(kind, **fields):
            if kind == 'transfer' and fields.get('state') == 'request':
                requests.append((fields['name'], fields['count'], fields['total']))
                receiver.decisions[session['id']].set_result(accept)

        async def chunks(_):
            yield archive(profile)

        ws, client = MagicMock(), MagicMock()
        ws.__aenter__.return_value = ws
        ws.receive, ws.send_str = receive, reply
        ws._response.connection.transport.get_extra_info.return_value.getpeercert.return_value = b'fixture'
        client.__aenter__.return_value = client
        client.ws_connect = AsyncMock(return_value=ws)
        def download(*args, **kwargs):
            before_get.append((len(requests), replies[-1]))
            return client.get.return_value
        client.get.side_effect = download
        response = client.get.return_value.__aenter__.return_value
        response.status, response.content.iter_chunked = 200, chunks
        with tempfile.TemporaryDirectory() as folder, patch.object(eng, 'emit', event), \
                patch.object(eng, 'TCPConnector'), patch.object(eng, 'client_socket_factory'), \
                patch.object(eng, 'ClientSession', return_value=client):
            receiver.destination = folder
            options = {} if profile == 'oppo' else {'union': True}
            if profile == 'honor':
                options['honor_union'] = True
            if profile == 'vivo':
                options = {'vivo_union': True}
            await asyncio.wait_for(receiver.receive(session, '127.0.0.1', 4567, None, **options), 2)
            self.assertEqual(session['state'], 'complete' if accept else 'declined')
            self.assertEqual(requests, [(NAME, 1, len(DATA))])
            self.assertEqual(client.get.call_count, int(accept))
            if accept:
                self.assertEqual(before_get, [(1, ('ack', offer_index, 'sendRequest', {}))])
                self.assertEqual(client.get.call_args.kwargs['params'], {'taskId': task})
                self.assertEqual((Path(folder) / NAME).read_bytes(), DATA)
            else:
                self.assertEqual(list(Path(folder).iterdir()), [])
        expected = []
        if profile == 'oppo' or bandwidth_index is not None:
            expected.append(('ack', bandwidth_index or 0, 'wlanBandwidth', {'speed': '0.00'}))
        expected.append(('ack', version_index, 'versionNegotiation', {'version': 1, 'threadLimit': 1}))
        if accept:
            expected.append(('ack', offer_index, 'sendRequest', {}))
            expected.append(('action', 100, 'status', {'taskId': task, 'id': task, 'type': 1, 'reason': 'ok'}))
        else:
            reason = 'user refuse' if profile == 'honor' else 'declined'
            expected.append(('action', 101, 'status', {'taskId': task, 'type': 3, 'reason': reason}))
        self.assertEqual(replies, expected)

    async def test_oppo_no_udp_implicit_and_explicit_bandwidth(self):
        for index in (None, 37):
            with self.subTest(index=index):
                await self.replay('oppo', bandwidth_index=index)

    async def test_delayed_union_handoff(self):
        for profile in ('xiaomi', 'vivo', 'honor'):
            for accept in (True, False):
                with self.subTest(profile=profile, accept=accept):
                    await self.replay(profile, accept)

    async def test_oppo_union_version_first(self):
        # OShare 17.25.5 jb.b$a waits 500 ms before sending versions=[1].
        for accept in (True, False):
            with self.subTest(accept=accept):
                await self.replay('oppo_union', accept)

    async def test_union_answers_explicit_bandwidth_request(self):
        await self.replay('honor', bandwidth_index=37)


if __name__ == '__main__':
    unittest.main(verbosity=2)
