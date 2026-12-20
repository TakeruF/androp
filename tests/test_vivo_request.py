# SPDX-License-Identifier: GPL-3.0-only
"""Ordinary beta picker → PC Suite request. Synthetic discovery and local streams."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
from native_discovery import NativeDiscovery
from test_vivo_connbase import PC, PHONE, SHARE, SUITE, fixture
from test_vivo_native import IP, LINK, mobile_reply
from vivo_discovery import picker_reply
import vivo_native
import vivo_request


class VivoRequest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.events = []
        self.enterContext(patch.object(engine, 'emit', lambda event, **kw: self.events.append((event, kw))))
        self.app = engine.Engine()
        self.app.name = 'private-mac'
        self.app.native_discovery = NativeDiscovery(self.app, engine.emit)
        self.enterContext(patch.object(self.app.native_discovery, '_set'))  # no multicast
        self.app._observe_enabled = True
        self.interfaces = self.enterContext(patch.object(vivo_native, 'interfaces', return_value=[LINK]))
        self.real_connect = vivo_request._connect
        self.connect = self.enterContext(patch.object(vivo_request, '_connect'))
        self.identity = picker_reply(mobile_reply(services=SUITE))[2]
        await self.open_picker()

    async def open_picker(self):
        await self.app.command(dict(command='scan', value=False))
        await self.app.command(dict(command='scan', value=True))
        self.announce()
        row = self.events[-1][1]['vivo_requests'][0]
        self.assertEqual(row['address'], IP)
        self.assertEqual(self.events[-1][1]['peers'], [])
        self.request = dict(command='vivo_request', id=row['id'], attempt='c' * 32, confirmed=True)
        self.events.clear()

    def announce(self):
        self.app.vivo._record_target(self.identity, IP, LINK, self.app._picker_search(), PC)

    def codes(self, attempt='c' * 32):
        return [data['code'] for event, data in self.events
                if event == 'vivo_request_status' and data['attempt'] == attempt]

    async def test_local_busy_does_not_replace_the_selected_device_reply(self):
        reader = asyncio.StreamReader()
        other = 'd' * 32

        async def reply():
            await self.app.command(self.request | dict(attempt=other))
            reader.feed_data(fixture(service_id=SUITE, bytes=[11]))
            reader.feed_eof()

        writer = Mock(drain=AsyncMock(side_effect=reply))
        self.connect.return_value = reader, writer
        await self.app.command(self.request)
        self.assertEqual(self.codes(other), ['busy'])
        self.assertEqual(self.codes(), ['connecting', 'sent', 'phone_busy'])
        self.assertEqual([data['detail'] for event, data in self.events if event == 'diagnostic'],
                         ['vivo_request_connecting', 'vivo_request_busy',
                          'vivo_request_sent', 'vivo_request_phone_busy'])
        self.connect.assert_awaited_once()
        writer.write.assert_called_once()
        writer.close.assert_called_once()
        self.assertFalse(self.app.busy or self.app.trusted_ids or self.app.decisions)

    async def test_return_to_listening_cancels_old_reply_before_reselection(self):
        reader = asyncio.StreamReader()
        sent = asyncio.Event()
        writer = Mock(drain=AsyncMock(side_effect=sent.set))
        self.connect.return_value = reader, writer
        old = self.request
        job = asyncio.create_task(self.app.command(old))
        async with asyncio.timeout(2):
            await sent.wait()
            self.assertEqual(self.codes(), ['connecting', 'sent'])
            await self.app.command(dict(command='scan', value=False))
            reader.feed_data(fixture(service_id=SUITE, bytes=[28]))
            reader.feed_eof()
            with self.assertRaises(asyncio.CancelledError):
                await job
        self.assertTrue(self.app.vivo.enabled)
        self.assertEqual(self.codes(), ['connecting', 'sent', 'cancelled'])
        self.assertFalse(any(event == 'vivo_progress' for event, _ in self.events))
        writer.close.assert_called_once()
        await self.open_picker()
        self.assertNotEqual(self.request['id'], old['id'])
        await self.app.command(old)
        self.assertEqual(self.codes(), ['expired'])
        self.connect.assert_awaited_once()

    async def loopback(self):
        # Redirect only the selected endpoint. Exercise the actual socket creation,
        # local binding, framing and reply handling, never a LAN listener.
        queue = asyncio.Queue()
        host = '127.0.0.1'
        server = await self.enterAsyncContext(await asyncio.start_server(
            lambda r, w: queue.put_nowait((r, w)), host, 0))
        port = server.sockets[0].getsockname()[1]

        async def connect(target):
            self.assertEqual((target.phone, target.link, vivo_request.WLAN_PORT), (IP, LINK, 10191))
            local = replace(LINK, interface='lo0', address=host)
            with patch.object(vivo_request, 'WLAN_PORT', port):
                return await self.real_connect(replace(target, phone=host, link=local))

        self.connect.side_effect = connect
        job = asyncio.create_task(self.app.command(self.request))
        reader, writer = await asyncio.wait_for(queue.get(), 2)
        self.addCleanup(writer.close)
        return job, reader, writer

    async def read_request(self):
        job, reader, writer = await self.loopback()
        async with asyncio.timeout(2):
            header = await reader.readexactly(14)
            self.assertEqual(header, b'PAY_LOAD_1' + (195 - 14).to_bytes(4, 'big'))
            body = await reader.readexactly(195 - 14)
        self.assertEqual(json.loads(body), dict(bytes=[0], channel=0, type=1, id=87654321,
                         deviceName='anDrop', service_id=SUITE, target_id=PC,
                         open_Id='', account='', extra_info='{}'))
        self.assertEqual(self.codes(), ['connecting', 'sent'])
        self.assertFalse(job.done())
        self.assertFalse(self.app.vivo.rows())
        return job, reader, writer

    async def test_fragmented_reply_never_opens_upload_or_grants_trust(self):
        for fields, result in ((dict(bytes=[1]), 'accepted'), (dict(bytes=[2]), 'declined'),
                               (dict(bytes=[1], target_id=PC), 'mismatch'),
                               (dict(bytes=[1], service_id=SHARE), 'unexpected'),
                               (dict(bytes=[3]), 'unexpected'), (dict(bytes=[True]), 'unexpected')):
            with self.subTest(result=result):
                await self.open_picker()
                job, reader, writer = await self.read_request()
                reply = fixture(**(dict(service_id=SUITE, extra_info='{"port":8080}') | fields))
                for chunk in (reply[:5], reply[5:17], reply[17:]):
                    writer.write(chunk)
                    await writer.drain()
                    await asyncio.sleep(0)
                await asyncio.wait_for(job, 2)
                self.assertEqual(await asyncio.wait_for(reader.read(1), 2), b'')
                writer.close()
                self.assertEqual(self.codes(), ['connecting', 'sent', result])
                self.assertFalse(self.app.busy or self.app.trusted_ids or self.app.decisions)
                self.assertIsNone(self.app.vivo_requester.job)
                diagnostics = [data for event, data in self.events if event == 'diagnostic']
                self.assertEqual(diagnostics, [dict(detail='vivo_request_' + code, phase='discovery')
                                               for code in self.codes()])
                for private in (IP, LINK.address, PHONE, PC, 'private', self.request['id']):
                    self.assertNotIn(private, str(self.events))
                self.announce()
                await self.app.command(self.request)
                self.assertEqual(self.codes()[-1], 'expired')
                self.connect.assert_awaited_once()
                self.connect.reset_mock()

    async def test_consent_and_opaque_picker_handle_required(self):
        self.connect.assert_not_called()
        await self.app.command({k: v for k, v in self.request.items() if k != 'confirmed'})
        self.assertEqual(self.codes(), ['invalid'])
        for extra in (dict(confirmed=False), dict(confirmed=1), dict(confirmed='true'),
                      dict(id=IP), dict(port=10179), dict(paths=['private.pdf']), dict(address=IP)):
            await self.app.command(self.request | extra)
            self.assertEqual(self.codes()[-1], 'invalid')
        self.events.clear()
        for attempt in (None, 42, 'private', 'A' * 32):
            await self.app.command(self.request | dict(attempt=attempt))
        self.assertFalse(self.events)
        old = self.request
        await self.open_picker()
        await self.app.command(old)
        self.assertEqual(self.codes(), ['expired'])
        self.connect.assert_not_called()
        self.assertEqual(len(self.app.vivo.rows()), 1)

    async def test_beta_only_and_not_a_file_recipient(self):
        with patch.object(sys, '_androp_vendor_beta', False):
            normal = engine.Engine()
            self.assertIsNone(normal.vivo_requester)
            await normal.command(self.request)
            self.assertFalse(self.events)
        with patch.object(self.app, 'send_selected') as sender, patch.object(self.app, 'update') as update:
            await self.app.command(dict(command='send', peer=self.request['id'], paths=['private.pdf']))
            sender.assert_not_called()
            self.assertEqual(update.call_args.args[1], 'failed')
        self.connect.assert_not_called()
        self.assertFalse(self.app.busy)

    async def test_pending_selection_loses_eligibility_before_connect(self):
        for change in (dict(command='configure', trusted_only=True), dict(command='observer_sleep', value=True),
                       dict(command='scan', value=False), dict(command='enabled', value=False)):
            with self.subTest(change=change):
                await self.open_picker()
                await self.app.command(change)
                await self.app.command(self.request)
                self.assertEqual(self.codes(), ['expired'])
                await self.app.command(dict(command='configure', observer_sleep=False, trusted_only=False))
        self.connect.assert_not_called()

    async def test_new_route_after_connect_prevents_any_write(self):
        self.interfaces.side_effect = [[LINK], []]
        job, reader, _ = await self.loopback()
        await asyncio.wait_for(job, 2)
        self.assertEqual(self.codes(), ['connecting', 'expired'])
        self.assertEqual(await asyncio.wait_for(reader.read(1), 2), b'')
        self.assertFalse(self.app.vivo.rows())

    async def test_concurrent_request_and_cancellation(self):
        for reason in (dict(command='vivo_request_cancel', attempt='c' * 32),
                       dict(command='observer_sleep', value=True),
                       dict(command='configure', trusted_only=True), dict(command='scan', value=False)):
            with self.subTest(reason=reason):
                await self.open_picker()
                job, reader, writer = await self.read_request()
                other = 'd' * 32
                await self.app.command(self.request)
                await self.app.command(self.request | dict(attempt=other))
                await self.app.command(dict(command='vivo_request_cancel', attempt=other))
                self.assertEqual(self.codes(other), ['busy'])
                self.assertFalse(job.cancelling())
                await self.app.command(reason)
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(job, 2)
                self.assertEqual(self.codes(), ['connecting', 'sent', 'cancelled'])
                self.assertEqual(await asyncio.wait_for(reader.read(1), 2), b'')
                writer.close()
                self.assertIsNone(self.app.vivo_requester.job)
                await self.app.command(dict(command='configure', observer_sleep=False, trusted_only=False))

    async def test_disconnect_and_reply_timeout(self):
        for status in ('closed', 'no_reply'):
            with self.subTest(status=status), patch.object(vivo_request, 'REPLY_TIMEOUT', 0.2):
                await self.open_picker()
                job, reader, writer = await self.read_request()
                if status == 'closed':
                    writer.write(b'PAY_LOAD_1')
                    writer.write_eof()
                await asyncio.wait_for(job, 2)
                self.assertEqual(self.codes(), ['connecting', 'sent', status])
                self.assertEqual(await asyncio.wait_for(reader.read(1), 2), b'')
                writer.close()

    async def test_no_sent_before_write(self):
        for error, status in ((TimeoutError, 'timeout'), (PermissionError, 'permission'),
                              (ConnectionRefusedError, 'refused'), (OSError, 'unavailable')):
            self.connect.side_effect = error
            await self.app.command(self.request)
            self.assertEqual(self.codes(), ['connecting', status])
            self.events.clear()
