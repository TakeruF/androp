# SPDX-License-Identifier: GPL-3.0-only
"""The ordinary sharing UI's Lyra engine boundary, without network access."""
import asyncio
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from engine import Engine


class LyraMultiUITests(unittest.IsolatedAsyncioTestCase):
    async def test_selected_paths_reach_one_lyra_send(self):
        model = Engine()
        model.discovering = True
        peer = SimpleNamespace(peer_id='lyra-test', name='Phone')
        model.lyra_peers[peer.peer_id] = (peer, time.monotonic() + 60)
        paths = ['/fixture/one.jpg', '/fixture/two.pdf']
        request_id = uuid.uuid4().hex
        with patch('lyra_sender.send_selected', new_callable=AsyncMock) as send:
            await model.command({'command': 'send', 'peer': peer.peer_id,
                                 'peer_label': 'Phone', 'request_id': request_id,
                                 'paths': paths})
        send.assert_awaited_once()
        engine, session, selected_peer, selected_paths, _ = send.await_args.args
        self.assertIs(engine, model)
        self.assertEqual(session['id'], request_id)
        self.assertIs(selected_peer, peer)
        self.assertEqual(selected_paths, paths)

    async def test_multi_offer_requires_one_explicit_decision(self):
        for decision in (True, False):
            with self.subTest(decision=decision):
                model = Engine()
                model.lyra_name = 'Mac'
                model.auto_accept_trusted = True
                model.trusted_ids = {'sender:synthetic'}
                session = {'id': 'multi', 'direction': 'receive', 'protocol': 'lyra',
                           'central': '', 'count': 2}
                model.session = session
                with patch('engine.emit') as emit:
                    task = asyncio.create_task(model.approve_receive(
                        session, {'fileName': 'one.jpg', 'totalSize': 30,
                                  'senderId': 'synthetic'}))
                    await asyncio.sleep(0)
                    self.assertFalse(task.done())
                    requests = [call.kwargs for call in emit.call_args_list
                                if call.kwargs.get('state') == 'request']
                    self.assertEqual(len(requests), 1)
                    self.assertEqual((requests[0]['count'], requests[0]['total']), (2, 30))
                    await model.command({'command': 'decision', 'id': 'multi',
                                         'accept': decision})
                    self.assertEqual(await task, decision)
                    self.assertEqual(model.decisions, {})

    async def test_completion_event_keeps_all_received_paths(self):
        model = Engine()
        session = {'id': 'multi', 'direction': 'receive'}
        files = [{'path': '/fixture/one.jpg', 'bytes': 10},
                 {'path': '/fixture/two.pdf', 'bytes': 20}]
        with patch('engine.emit') as emit:
            model.complete_received_files(session, files, 2, 30)
        emit.assert_called_once()
        event = emit.call_args.kwargs
        self.assertEqual((event['state'], event['count'], event['total'], event['completed']),
                         ('complete', 2, 30, 30))
        self.assertEqual([item['path'] for item in event['files']],
                         ['/fixture/one.jpg', '/fixture/two.pdf'])
