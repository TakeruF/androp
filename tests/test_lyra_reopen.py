# SPDX-License-Identifier: GPL-3.0-only
"""Lyra success ranking across chooser scans with synthetic advertisements."""
import asyncio
from contextlib import nullcontext
from dataclasses import replace
import ipaddress
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from lyra_discovery import Withdrawal
from lyra_routes import SUCCESS_TTL
from test_lyra_device_groups import LINK, LyraFixture, advertisement


class LyraReopenTests(LyraFixture):
    async def reopen(self):
        await self.stop_scan()
        await self.engine.command({'command': 'scan', 'value': True})
        await asyncio.sleep(0)

    def complete(self, candidate):
        self.engine.lyra_completed(self.engine.lyra_peers[candidate.peer_id])

    def ranks(self, *candidates):
        published = self.published()
        return tuple(published[candidate.peer_id]['lyra_rank'] for candidate in candidates)

    def rediscover_with_newer_route(self, candidate):
        self.observed(candidate)
        self.clock.return_value += 1
        return self.discover(port=6000, medium=256)

    async def test_reopen_ranks_new_advertisements_after_real_send_path_completes(self):
        sent = self.discover()
        old = self.engine.lyra_peers[sent.peer_id]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'file.txt'
            path.write_text('fixture')
            channel = SimpleNamespace(negotiate=AsyncMock(), open_service=AsyncMock())
            express = SimpleNamespace(send=AsyncMock())
            with (patch('lyra_sender.interfaces', return_value=[LINK]),
                  patch('lyra_sender.lan_socket', return_value=nullcontext(Mock())),
                  patch('lyra_sender.build_digest', return_value=b'fixture'),
                  patch('lyra_sender.Session', return_value=channel),
                  patch('lyra_sender.Express', return_value=express)):
                await self.engine.send(sent.peer_id, [path])
            express.send.assert_awaited_once()
        self.assertEqual(self.transfer_events()[-1]['state'], 'complete')

        await self.reopen()
        self.assertEqual(self.published(), {})
        with patch('lyra_sender.send_selected') as send:
            await self.engine.send(sent.peer_id, ['no longer published'])
        send.assert_not_awaited()
        self.assertEqual(self.transfer_events()[-1]['state'], 'failed')

        # The previous advertisement would already have expired while closed.
        self.clock.return_value += 20
        newer = self.rediscover_with_newer_route(sent)
        self.assertIsNot(self.engine.lyra_peers[sent.peer_id].lifetime, old.lifetime)
        self.assertEqual(self.ranks(sent, newer), ('0', '1'))

    async def test_withdrawal_before_rediscovery_forgets_only_the_matching_success(self):
        surviving = self.discover(port=7000)
        self.complete(surviving)
        self.clock.return_value += 1
        sent = self.discover()
        self.complete(sent)
        await self.reopen()

        self.observed(Withdrawal(sent._instance, sent.host, sent.interface, sent.kind,
                                 sent.medium, sent.port, sent.local_address, sent.network))
        self.assertEqual(self.published(), {})
        self.observed(surviving)
        newer = self.rediscover_with_newer_route(sent)
        self.assertEqual(self.ranks(surviving, newer, sent), ('0', '1', '2'))

    async def test_success_loses_priority_exactly_at_five_minutes(self):
        sent = self.discover()
        self.complete(sent)
        deadline = self.clock.return_value + SUCCESS_TTL
        await self.reopen()
        self.clock.return_value = deadline - 2
        newer = self.rediscover_with_newer_route(sent)
        self.assertEqual(self.ranks(sent, newer), ('0', '1'))
        self.clock.return_value = deadline
        self.assertEqual(self.ranks(sent, newer), ('1', '0'))

    async def test_success_already_expired_when_readvertised(self):
        sent = self.discover()
        self.complete(sent)
        await self.reopen()
        self.clock.return_value += SUCCESS_TTL
        newer = self.rediscover_with_newer_route(sent)
        self.assertEqual(self.ranks(sent, newer), ('1', '0'))

    async def test_live_advertisement_expired_before_close_does_not_carry_success(self):
        sent = self.discover(ttl=1)
        self.complete(sent)
        self.clock.return_value += 1
        await self.reopen()
        renewed, = advertisement()
        newer = self.rediscover_with_newer_route(renewed)
        self.assertEqual(self.ranks(sent, newer), ('1', '0'))

    async def test_new_lan_does_not_inherit_success_or_preserve_it_for_a_return(self):
        for changes in ({'local_address': '192.168.1.4'},
                        {'network': ipaddress.ip_network('192.168.0.0/16')}):
            with self.subTest(changes=changes):
                sent = self.discover()
                self.complete(sent)
                await self.reopen()
                moved = replace(sent, lyra_group='fixture-other-lan', **changes)
                self.observed(moved)
                self.clock.return_value += 1
                alternate, = advertisement(port=6000)
                alternate = replace(alternate, lyra_group=moved.lyra_group, **changes)
                self.observed(alternate)
                self.assertEqual(self.ranks(moved, alternate), ('1', '0'))

                newer = self.rediscover_with_newer_route(sent)
                self.assertEqual(self.ranks(sent, newer), ('1', '0'))

    async def test_interface_snapshot_forgets_success_while_awaiting_an_advertisement(self):
        sent = self.discover()
        self.complete(sent)
        await self.reopen()
        self.engine.prune_peers(links=[SimpleNamespace(**{**vars(LINK), 'interface': 'en1'})])
        newer = self.rediscover_with_newer_route(sent)
        self.assertEqual(self.ranks(sent, newer), ('1', '0'))

    async def test_disabling_scan_while_closed_forgets_success(self):
        sent = self.discover()
        self.complete(sent)
        await self.stop_scan()
        await self.engine.command({'command': 'enabled', 'value': False})
        await self.engine.command({'command': 'enabled', 'value': True})
        await self.engine.command({'command': 'scan', 'value': True})
        await asyncio.sleep(0)
        newer = self.rediscover_with_newer_route(sent)
        self.assertEqual(self.ranks(sent, newer), ('1', '0'))

    async def test_unexpected_observer_exit_forgets_pending_success(self):
        sent = self.discover()
        self.complete(sent)
        failed = asyncio.Event()

        async def interrupted(_callback):
            await failed.wait()
            raise OSError('fixture')

        with patch('engine.lyra_discovery.observe', interrupted):
            await self.reopen()
            task = self.engine.lyra_task
            failed.set()
            with self.assertRaises(OSError):
                await task
        await self.engine.command({'command': 'scan', 'value': True})
        await asyncio.sleep(0)
        newer = self.rediscover_with_newer_route(sent)
        self.assertEqual(self.ranks(sent, newer), ('1', '0'))

    async def test_retention_keeps_only_the_most_recent_successes_at_capacity(self):
        with patch('lyra_routes.MAX_RECENT_SUCCESSES', 2):
            completed = []
            for port in (5000, 7000, 8000):
                sent = self.discover(port=port)
                self.complete(sent)
                completed.append(sent)
                await self.reopen()
                self.clock.return_value += 1
        for sent in completed:
            self.observed(sent)
        self.clock.return_value += 1
        newer = self.discover(port=6000)
        self.assertEqual(self.ranks(*completed, newer), ('3', '1', '0', '2'))

    def test_peer_publication_uses_one_clock_snapshot_at_advertisement_expiry(self):
        self.discover(ttl=1)
        self.clock.reset_mock()
        self.clock.return_value = 100.99
        self.assertEqual(len(self.published()), 1)
        self.clock.assert_called_once_with()
        self.clock.return_value = 101
        self.assertEqual(self.published(), {})
