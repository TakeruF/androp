# SPDX-License-Identifier: GPL-3.0-only
"""Lyra selection and retry with synthetic discovery and no network access."""
import asyncio
from contextlib import contextmanager
from dataclasses import replace
import errno
import ipaddress
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from lyra_control import ProtocolError
from lyra_discovery import Withdrawal
from lyra_express import Express
from lyra_sender import batch_sources, open_source
from test_lyra_device_groups import LINK, LyraFixture


class LyraRoutesTests(LyraFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.files = [Path(directory) / name for name in ('a.txt', 'b.txt')]
        for path in self.files:
            path.write_text('data')
        self.trace = []
        self.links = self.enterContext(patch('lyra_sender.interfaces', return_value=[LINK]))
        self.digest = self.enterContext(patch('lyra_sender.build_digest', return_value=b'fixture'))
        self.enterContext(patch('lyra_sender.lan_socket', self.socket))
        self.negotiate = AsyncMock()
        self.service = AsyncMock()
        self.channels = self.enterContext(patch(
            'lyra_sender.Session', side_effect=lambda control: SimpleNamespace(
                control=control, negotiate=self.negotiate, open_service=self.service)))
        self.express = Mock(send=AsyncMock(), send_batch=AsyncMock())
        self.express_type = self.enterContext(patch('lyra_sender.Express', return_value=self.express))

    @contextmanager
    def socket(self, address, _kind):
        sock = Mock()
        sock.connect.side_effect = lambda endpoint: self.trace.append(('connect', endpoint))
        sock.getsockname.return_value = (address, 1234)
        sock.getpeername.return_value = ('192.168.1.3', 5000)
        try:
            yield sock
        finally:
            self.trace.append('closed')

    def withdraw(self, candidate):
        self.observed(Withdrawal(candidate._instance, candidate.host, candidate.interface,
                                 candidate.kind, candidate.medium, candidate.port,
                                 candidate.local_address, candidate.network))

    def rank(self, candidate):
        return self.published()[candidate.peer_id]['lyra_rank']

    def states(self):
        return [event['state'] for event in self.transfer_events()]

    async def send(self, candidate, count=1):
        await self.engine.send(candidate.peer_id, self.files[:count])

    def test_refresh_uses_last_complete_advertisement_not_expiry_or_medium(self):
        first = self.discover(medium=256, ttl=100)
        self.clock.return_value += 1
        second = self.discover(port=6000, ttl=2)
        self.assertEqual((self.rank(first), self.rank(second)), ('1', '0'))
        self.clock.return_value += 1
        self.discover(medium=256, ttl=1)
        self.assertEqual((self.rank(first), self.rank(second)), ('0', '1'))
        self.assertEqual(len(self.published()), 2)
        self.clock.return_value += 1
        self.assertEqual(self.published(), {})

    async def test_only_recent_file_completion_beats_newer_advertisements(self):
        older = self.discover(medium=128)
        self.clock.return_value += 1
        newer = self.discover(medium=256, port=6000)
        self.service.side_effect = lambda _app, _digest, stage: stage('service_accepted')

        async def missing_receipt(_name, _source, _app, stage, *_args):
            for step in ('express', 'invitation', 'accepted', 'stream', 'confirming'):
                stage(step)
            raise TimeoutError

        self.express.send.side_effect = missing_receipt
        await self.send(older)
        self.assertEqual(self.states()[-1], 'failed')
        self.assertEqual(self.rank(newer), '0')
        self.assertEqual(self.channels.call_count, 1)
        self.express.send.side_effect = lambda _n, _s, _a, stage, *_args: stage('complete')
        await self.send(older)
        self.clock.return_value += 1
        self.discover(medium=256, port=6000)
        self.assertEqual(self.rank(older), '0')
        self.assertEqual(self.rank(newer), '1')
        self.discover(medium=128, ttl=9)
        self.clock.return_value += 1
        self.discover(medium=256, port=6000)
        self.assertEqual(self.rank(older), '0')
        with patch('lyra_routes.SUCCESS_TTL', 2):
            self.assertEqual(self.rank(newer), '0')

    async def test_withdrawal_immediately_publishes_survivors_and_erases_success(self):
        selected = self.discover()
        sibling = self.discover(port=6000)
        same_port = self.discover(medium=256)
        await self.send(selected)
        self.events.reset_mock()
        self.withdraw(selected)
        self.assertEqual(self.events.call_args.args, ('peers',))
        self.assertEqual({p['id'] for p in self.events.call_args.kwargs['peers']},
                         {sibling.peer_id, same_port.peer_id})
        self.clock.return_value += 1
        self.discover()
        self.clock.return_value += 1
        self.discover(port=6000)
        self.assertEqual(self.rank(sibling), '0')

    async def test_retry_uses_freshest_other_port_one_transfer_and_same_open_file(self):
        selected = self.discover(medium=256)
        self.discover(port=6000)
        self.clock.return_value += 1
        fallback = self.discover(port=7000, medium=128)
        self.clock.return_value += 1
        self.discover(port=selected.port, medium=128)
        sources = []

        async def send(_name, source, _app, stage, *_args):
            sources.append(source)
            stage('express')
            if len(sources) == 1:
                raise TimeoutError
            stage('invitation')
            stage('complete')

        self.express.send.side_effect = send
        with patch('lyra_sender.open_source', wraps=open_source) as opened:
            await self.send(selected)
        opened.assert_called_once()
        self.assertEqual(len(sources), 2)
        self.assertIs(sources[0], sources[1])
        self.assertTrue(sources[0].stream.closed)
        self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed',
                                      ('connect', (fallback.host, fallback.port)), 'closed'])
        self.assertEqual([c.args[0] for c in self.negotiate.await_args_list], [256, 128])
        self.assertEqual(self.channels.call_count, 2)
        self.assertIsNot(self.channels.call_args_list[0].args[0], self.channels.call_args_list[1].args[0])
        self.assertEqual(self.states(), ['preparing', 'connecting', 'waiting', 'complete'])
        self.assertEqual(len({event['id'] for event in self.transfer_events()}), 1)
        self.assertEqual(self.rank(fallback), '0')
        self.digest.assert_called_once()
        self.assertFalse(self.engine.outgoing)

    async def test_unreachable_retries_batch_once_and_never_tries_a_third_port(self):
        selected = self.discover()
        self.discover(port=6000)
        self.discover(port=7000)
        self.negotiate.side_effect = [OSError(errno.EHOSTUNREACH, ''), TimeoutError]
        with patch('lyra_sender.batch_sources', wraps=batch_sources) as prepared:
            await self.send(selected, count=2)
        prepared.assert_called_once()
        self.assertEqual(self.channels.call_count, 2)
        self.assertEqual(self.trace[1::2], ['closed', 'closed'])
        self.assertEqual(self.states(), ['preparing', 'connecting', 'failed'])
        self.express.send_batch.assert_not_awaited()

    async def test_batch_reuses_manifest_and_prefers_last_completed_alternative(self):
        selected = self.discover()
        completed = self.discover(port=6000)
        await self.send(completed)
        self.trace.clear()
        self.clock.return_value += 1
        self.discover(port=7000, medium=256)
        self.express.send_batch.side_effect = [OSError(errno.ENETUNREACH, ''), None]
        with patch('lyra_sender.batch_sources', wraps=batch_sources) as prepared:
            await self.send(selected, count=2)
        prepared.assert_called_once()
        one, two = self.express.send_batch.await_args_list
        self.assertIs(one.args[0], two.args[0])
        self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed',
                                      ('connect', (completed.host, completed.port)), 'closed'])
        self.assertEqual(self.states()[-3:], ['preparing', 'connecting', 'complete'])

    async def test_same_port_and_other_devices_are_never_alternatives(self):
        selected = self.discover()
        self.discover(medium=256)
        for fields in ({'host': '192.168.1.4'}, {'interface': 'en1'}, {'kind': 2},
                       {'instance': '1234abce'}, {'name': 'Other'}):
            self.discover(port=6000, **fields)
        for field, value in (('name', 'Other'), ('kind', 'tablet'), ('interface', 'en1'),
                             ('host', '192.168.1.4'), ('lyra_group', '')):
            self.observed(replace(selected, peer_id='fixture-' + field, port=7000, **{field: value}))
        self.negotiate.side_effect = TimeoutError
        await self.send(selected)
        self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed'])
        self.assertEqual(self.states()[-1], 'failed')

    async def test_account_send_never_switches_to_another_port(self):
        selected = self.discover()
        self.discover(port=6000)
        self.engine.xiaomi_name = 'Mac'
        self.engine.xiaomi_binding = SimpleNamespace(active=True, generation=1)
        self.negotiate.side_effect = TimeoutError
        with patch('lyra_sender.account_channel', side_effect=TimeoutError):
            await self.send(selected)
        self.assertEqual(self.states()[-1], 'failed')
        self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed'] * 2)
        self.negotiate.assert_awaited_once()
        self.express.send.assert_not_awaited()

    async def test_no_retry_on_refusal_reset_protocol_or_unrelated_io_error(self):
        selected = self.discover()
        self.discover(port=6000)
        for error in (ConnectionRefusedError(errno.ECONNREFUSED, ''),
                      ConnectionResetError(errno.ECONNRESET, ''), BrokenPipeError(errno.EPIPE, ''),
                      OSError(errno.EIO, ''), OSError(errno.EACCES, ''), ProtocolError('remote_closed'),
                      ProtocolError('service_rejected'), ProtocolError('not_accepted'),
                      ProtocolError('proxy_rejected'), ProtocolError('unexpected_reply')):
            with self.subTest(error=error):
                self.trace.clear()
                self.service.side_effect = error
                await self.send(selected)
                self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed'])
                self.assertEqual(self.states()[-1], 'failed')

    async def test_real_express_partial_invitation_timeout_has_no_retry_single_or_batch(self):
        selected = self.discover()
        self.discover(port=6000)
        self.express_type.side_effect = Express
        for count in (1, 2):
            with self.subTest(count=count):
                self.trace.clear()
                writer = Mock()
                with (patch.object(Express, 'start', return_value=(None, 1, 1234)),
                      patch('asyncio.open_connection', return_value=(None, writer)),
                      patch.object(Express, 'post', side_effect=TimeoutError) as post):
                    await self.send(selected, count)
                post.assert_awaited_once()
                writer.close.assert_called_once()
                self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed'])
                self.assertEqual(self.states()[-2:], ['waiting', 'failed'])

    async def test_real_express_closes_partial_lanes_before_retry(self):
        selected = self.discover()
        fallback = self.discover(port=6000)
        self.express_type.side_effect = Express
        writer = Mock()
        writer.close.side_effect = lambda: self.trace.append('lane closed')
        with (patch.object(Express, 'start', side_effect=[(None, 2, 1234), TimeoutError]),
              patch('asyncio.open_connection', side_effect=[(None, writer), TimeoutError]),
              patch.object(Express, 'post') as post):
            await self.send(selected, 2)
        post.assert_not_awaited()
        self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'lane closed',
                                      'closed', ('connect', (fallback.host, fallback.port)), 'closed'])
        self.assertEqual(self.states(), ['preparing', 'connecting', 'failed'])

    async def test_timeout_does_not_switch_after_withdrawal_or_expiry_even_on_rediscovery(self):
        for action in ('expire', 'withdraw', 'withdraw-sibling'):
            with self.subTest(action=action):
                self.trace.clear()
                selected = self.discover(ttl=1)
                sibling = self.discover(port=6000)

                async def lose_route(*_args):
                    if action == 'expire':
                        self.clock.return_value += 1
                        self.discover()
                    elif action == 'withdraw':
                        self.withdraw(selected)
                        self.discover()
                    else:
                        self.withdraw(sibling)
                    raise TimeoutError

                self.negotiate.side_effect = lose_route
                await self.send(selected)
                self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed'])
                self.assertEqual(self.states()[-1], 'failed')

    async def test_recheck_both_lifetimes_after_retry_interface_lookup(self):
        for which in ('selected', 'sibling'):
            with self.subTest(which=which):
                selected = self.discover()
                sibling = self.discover(port=6000)
                self.negotiate.side_effect = TimeoutError
                self.trace.clear()
                async def in_thread(operation, *args):
                    result = operation(*args)
                    if operation is self.links and self.links.call_count == 2:
                        lost = selected if which == 'selected' else sibling
                        self.withdraw(lost)
                        self.observed(lost)
                    return result

                self.links.reset_mock()
                with patch('lyra_sender.asyncio.to_thread', side_effect=in_thread):
                    await self.send(selected)
                self.assertEqual(self.links.call_count, 2)
                self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed'])
                self.assertEqual(self.states()[-1], 'failed')

    async def test_invitation_rechecks_publication_even_after_successful_connect(self):
        selected = self.discover()
        self.discover(port=6000)
        posted = Mock()

        async def send(_name, _data, _app, stage, *_args):
            stage('express')
            self.withdraw(selected)
            stage('invitation')
            posted()

        self.express.send.side_effect = send
        await self.send(selected)
        posted.assert_not_called()
        self.assertEqual(self.states(), ['preparing', 'connecting', 'failed'])
        self.assertEqual(self.channels.call_count, 1)

    async def test_scan_restart_with_identical_ids_cannot_resume_or_promote_an_old_route(self):
        selected = self.discover()
        sibling = self.discover(port=6000)
        await self.send(selected)
        old_callback = self.observed
        self.trace.clear()

        async def restart(*_args):
            await self.stop_scan()
            await self.engine.command({'command': 'scan', 'value': True})
            await asyncio.sleep(0)
            self.observed(selected)
            self.clock.return_value += 1
            self.observed(sibling)
            old_callback(selected)
            raise TimeoutError

        self.negotiate.side_effect = restart
        await self.send(selected)
        self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed'])
        self.assertEqual(self.states()[-1], 'failed')
        self.assertEqual(self.rank(sibling), '0')

    async def test_network_changes_block_retry_including_same_interface_and_subnet(self):
        for new_links in ([], [SimpleNamespace(**{**vars(LINK), 'interface': 'en1'})],
                          [SimpleNamespace(**{**vars(LINK), 'address': '192.168.1.4'})],
                          [SimpleNamespace(**{**vars(LINK), 'network': ipaddress.ip_network('192.168.0.0/16')})],
                          [SimpleNamespace(**{**vars(LINK), 'address': '192.168.1.3'})]):
            with self.subTest(links=new_links):
                selected = self.discover()
                self.discover(port=6000)
                self.trace.clear()
                self.links.side_effect = [[LINK], new_links]
                self.negotiate.side_effect = TimeoutError
                await self.send(selected)
                self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed'])
                self.assertEqual(self.states()[-1], 'failed')
                self.assertFalse(self.engine.lyra_peers)

    async def test_discovery_link_is_checked_before_first_socket_and_invalidated_immediately(self):
        selected = self.discover()
        self.discover(port=6000)
        self.links.return_value = [SimpleNamespace(**{**vars(LINK), 'address': '192.168.1.4'})]
        self.events.reset_mock()
        await self.send(selected)
        self.assertEqual(self.trace, [])
        self.assertEqual(self.states(), ['preparing', 'failed'])
        self.assertFalse(self.engine.lyra_peers)
        self.events.assert_any_call('peers', peers=[])

    async def test_stale_interface_lookup_cannot_connect_to_or_evict_a_new_lan_observation(self):
        selected = self.discover()

        async def in_thread(operation, *args):
            result = operation(*args)
            if operation is self.links:
                self.discover(local_address='192.168.1.4')
            return result

        with patch('lyra_sender.asyncio.to_thread', side_effect=in_thread):
            await self.send(selected)
        self.assertEqual(self.trace, [])
        self.assertEqual(self.states(), ['preparing', 'failed'])
        self.assertEqual(self.engine.lyra_peers[selected.peer_id].candidate.local_address, '192.168.1.4')

    async def test_new_lan_cannot_inherit_success_or_be_revoked_by_old_lan(self):
        selected = self.discover()
        sibling = self.discover(port=6000)
        await self.send(selected)
        returned = self.discover(local_address='192.168.1.4')
        self.assertEqual(returned.peer_id, selected.peer_id)
        self.assertEqual(set(self.published()), {selected.peer_id})
        self.clock.return_value += 1
        self.discover(port=6000, local_address='192.168.1.4')
        self.withdraw(selected)
        self.assertEqual(self.rank(selected), '1')
        self.assertEqual(self.rank(sibling), '0')

    async def test_late_completion_does_not_promote_republished_route(self):
        selected = self.discover()

        async def complete(_name, _data, _app, stage, *_args):
            stage('invitation')
            self.withdraw(selected)
            self.discover()
            self.clock.return_value += 1
            self.discover(port=6000)
            stage('complete')

        self.express.send.side_effect = complete
        await self.send(selected)
        self.assertEqual(self.states()[-1], 'complete')
        self.assertEqual(self.rank(selected), '1')

    async def test_cancel_during_first_attempt_and_sibling_send_do_not_duplicate_transfer(self):
        selected = self.discover()
        sibling = self.discover(port=6000)
        started = asyncio.Event()

        async def stall(*_args):
            started.set()
            await asyncio.Future()

        self.negotiate.side_effect = stall
        task = asyncio.create_task(self.send(selected))
        await asyncio.wait_for(started.wait(), 2)
        identifier, = self.engine.outgoing
        await self.send(sibling)
        self.assertEqual(self.states()[-1], 'failed')
        self.assertEqual(list(self.engine.outgoing), [identifier])
        await self.engine.command({'command': 'cancel', 'id': identifier})
        self.assertTrue(task.cancelled())
        self.assertEqual(self.states()[-1], 'cancelled')
        self.assertEqual(self.trace, [('connect', (selected.host, selected.port)), 'closed'])
        self.assertFalse(self.engine.outgoing)

    async def test_pending_cancellation_overrides_timeout_before_retry(self):
        selected = self.discover()
        self.discover(port=6000)

        async def cancel(*_args):
            transfer, = self.engine.outgoing.values()
            transfer['cancel_requested'] = True
            raise TimeoutError

        self.negotiate.side_effect = cancel
        with self.assertRaises(asyncio.CancelledError):
            await self.send(selected)
        self.assertEqual(self.states()[-1], 'cancelled')
        self.assertEqual(self.channels.call_count, 1)
        self.assertFalse(self.engine.outgoing)
