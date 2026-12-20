# SPDX-License-Identifier: GPL-3.0-only
"""Beta receiver command through native HONOR discovery, on loopback only."""
import asyncio
import ipaddress
import socket
import sys
import unittest
from unittest.mock import patch

from test_honor_native import query
import engine
import honor_contact as contact
import honor_native as native
import native_discovery
from honor_ble import Frame, encode_field
from network_routes import LANAddress


def opening(extra=b''):
    """One synthetic, unprotected first message. No later messages."""
    return Frame(0, encode_field(1, b'\x04') + encode_field(3, b'020000000042')
                 + extra + encode_field(5, b'\x02')).encode()


class HonorContactTests(unittest.IsolatedAsyncioTestCase):
    host = '127.0.0.1'

    def endpoint(self, kind):
        sock = socket.socket(socket.AF_INET, kind)
        self.addCleanup(sock.close)
        sock.setblocking(False)
        sock.bind((self.host, 0))
        return sock

    async def asyncSetUp(self):
        self.messages = []
        self.found = asyncio.Event()
        self.connected = asyncio.Event()
        self.phone = self.endpoint(socket.SOCK_DGRAM)
        self.mac = self.endpoint(socket.SOCK_DGRAM)
        link = LANAddress('lo0', self.host, ipaddress.ip_network('127.0.0.0/8'))
        for module in (native, contact):
            self.enterContext(patch.object(module, 'interfaces', return_value=[link]))
            self.enterContext(patch.object(module, '_link', lambda links: link if links == [link] else None))
            self.enterContext(patch.object(module, '_source',
                lambda host, selected, links: host == self.host and selected == link and links == [link]))
        self.enterContext(patch.object(native, '_listener', return_value=self.mac))
        self.enterContext(patch.object(native, 'wifi_channel', return_value=(36, 2)))
        # Opening the picker during a contact must not broadcast outside this test.
        self.enterContext(patch.object(native._Search, 'send'))
        self.enterContext(patch.object(native_discovery, 'observe'))
        self.enterContext(patch.object(contact, '_CONTROL_PORT', 0))
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.enterContext(patch.object(engine, 'emit', self.emit))
        self.enterContext(patch.object(engine, 'LANG', 'en'))
        self.model = engine.Engine()
        self.model.native_discovery = native_discovery.NativeDiscovery(self.model, self.emit)
        self.model._observe_enabled = True
        self.model._sync_receive_observer()
        self.addAsyncCleanup(self.shutdown)
        self.phone.sendto(self.discovery(), self.mac.getsockname())
        await asyncio.wait_for(self.found.wait(), 2)
        self.contact = self.model.native_discovery._honor_contact
        row, = self.rows()[-1]
        self.request = dict(command='honor_accept', id=row['id'], confirmed=True)

    def discovery(self):
        return query(flags=b'\0', token=b'external')

    async def shutdown(self):
        self.model._observe_enabled = False
        self.model._sync_receive_observer()
        await asyncio.gather(*self.model.jobs, return_exceptions=True)

    def emit(self, name, **fields):
        self.messages.append((name, fields))
        if name == 'honor_candidates' and fields['candidates']:
            self.found.set()
        if name == 'honor_progress' and fields['code'] == 'contact':
            self.connected.set()

    def rows(self):
        return [d['candidates'] for name, d in self.messages if name == 'honor_candidates']

    def progress(self):
        return [d['code'] for name, d in self.messages if name == 'honor_progress']

    def assert_quiet(self):
        self.assertIsNone(self.contact.job)
        self.assertIsNone(self.contact.listener)
        with self.assertRaises(BlockingIOError):
            self.phone.recv(256)

    async def start_contact(self):
        job = self.model.launch(self.model.command(self.request))
        loop = asyncio.get_running_loop()
        packet, origin = await asyncio.wait_for(loop.sock_recvfrom(self.phone, 256), 2)
        self.assertEqual(origin, self.mac.getsockname())
        self.assertEqual(packet[4:12], b'external')
        self.assertEqual(native.classify_honor_lan(packet), 'apple_response')
        self.assertEqual(self.progress(), ['sent'])
        self.assertEqual(self.rows()[-1], [])
        return job, self.contact.listener

    async def connect(self, listener):
        reader, writer = await asyncio.wait_for(asyncio.open_connection(*listener.getsockname()), 2)
        try:
            # An empty FIN is contact only. An open, idle socket is separate.
            writer.write_eof()
            self.assertEqual(await asyncio.wait_for(reader.read(1), 2), b'')
        finally:
            writer.close()
            await writer.wait_closed()

    async def probe(self, expected, *parts, eof=False, interrupt=None, late=False, origin='unknown'):
        job, listener = await self.start_contact()
        loop = asyncio.get_running_loop()
        if late:
            # The listener has already scheduled its deadline. Advance only
            # this isolated loop, to one second before the deadline.
            clock = loop.time
            offset = contact._WAIT - 1
            self.enterContext(patch.object(loop, 'slow_callback_duration', 60))
            self.enterContext(patch.object(loop, 'time', lambda: clock() + offset))
        client = self.endpoint(socket.SOCK_STREAM)
        await asyncio.wait_for(loop.sock_connect(client, listener.getsockname()), 2)
        await asyncio.wait_for(self.connected.wait(), 2)
        if late:
            # Cross the old deadline with the opening read still pending.
            offset += 1.25
            await asyncio.sleep(0.01)
            self.assertFalse(job.done())
        for index, part in enumerate(parts):
            if index:
                await asyncio.sleep(0.01)
                self.assertFalse(job.done(), 'closed before the complete opening')
            await loop.sock_sendall(client, part)
        if eof:
            client.shutdown(socket.SHUT_WR)
        if interrupt:
            await asyncio.sleep(0.01)
            self.assertFalse(job.done())
            await self.model.command(interrupt)
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(job, 2)
        else:
            await asyncio.wait_for(job, 3)
        try:
            self.assertEqual(await asyncio.wait_for(loop.sock_recv(client, 1), 2), b'')
        except ConnectionResetError:
            # Closing with unread bytes can reset a TCP stream on macOS.
            self.assertIn(expected, ('unrecognized', 'stopped'))
        self.assertEqual(listener.fileno(), -1)
        self.assertEqual(self.progress(), ['sent', 'contact', expected])
        self.assert_quiet()
        self.assertIsNone(self.model.session)
        self.assertFalse(self.model.trusted_ids or self.model.outgoing or self.model.decisions)
        self.assertFalse(self.model.devices or self.model.peers)
        self.assertNotIn('transfer', [event for event, _ in self.messages])
        diagnostics = [d for name, d in self.messages if name == 'diagnostic'
                       and d['detail'].startswith('honor_native_')]
        correlation = ('origin_' + origin,) if expected.startswith('hello') else ()
        self.assertEqual(diagnostics, [
            dict(detail='honor_native_' + code, phase='discovery')
            for code in ('query', 'allowed', 'sent', 'contact', *correlation, expected)])
        logged = repr([d for name, d in self.messages if name != 'honor_candidates'])
        for secret in (self.host, self.request['id'], 'external', 'private', '020000000042',
                       'opaque240', 'opaque243', 'opaque245'):
            self.assertNotIn(secret, logged)
        if parts:
            self.assertNotIn(b''.join(parts).hex(), logged)

    async def test_fragmented_opening_waits_for_complete_message(self):
        packet = opening()
        await self.probe('hello', packet[:1], packet[1:6], packet[6:-1], packet[-1:])

    async def test_extended_opening_does_not_publish_opaque_fields(self):
        extra = encode_field(240, b'opaque240') + encode_field(243, b'opaque243')
        await self.probe('hello_extended', opening(extra))

    async def advertise_device(self, device):
        primary = b'\x10\x0e\x80\x01' + bytes(6) + b'\x06' + device
        updated = self.discovery().replace(b'050e01010101', primary.hex().encode(), 1)
        self.found.clear()
        self.phone.sendto(updated, self.mac.getsockname())
        await asyncio.wait_for(self.found.wait(), 2)
        row, = self.rows()[-1]
        self.assertNotEqual(row['id'], self.request['id'])
        self.request['id'] = row['id']

    async def test_same_summary_is_a_diagnostic_only(self):
        await self.advertise_device(bytes.fromhex('020000000042'))
        await self.probe('hello', opening(), origin='consistent')

    async def test_same_address_with_different_device_stops(self):
        await self.advertise_device(bytes.fromhex('020000000043'))
        await self.probe('origin_changed', opening())

    async def test_bad_crc_precedes_device_check(self):
        await self.advertise_device(bytes.fromhex('020000000043'))
        packet = opening()
        await self.probe('unrecognized', packet[:-1] + bytes([packet[-1] ^ 1]))

    async def test_optional_245_opening_keeps_all_fields_private(self):
        extra = (encode_field(240, b'opaque240') + encode_field(243, b'opaque243')
                 + encode_field(245, b'opaque245'))
        await self.probe('hello_extra', opening(extra))

    async def test_late_contact_still_gets_its_own_opening_deadline(self):
        with patch.object(contact, '_REFRESH', 60), patch.object(contact, '_OPEN_WAIT', 4):
            await self.probe('hello', opening(), late=True)

    async def test_reordered_extension_fields_are_not_an_opening(self):
        extra = encode_field(243, b'opaque243') + encode_field(240, b'opaque240')
        await self.probe('unrecognized', opening(extra))

    async def test_malformed_opening_never_becomes_hello(self):
        packet = opening()
        await self.probe('unrecognized', packet[:-1] + bytes([packet[-1] ^ 1]))

    async def test_oversized_opening_is_rejected(self):
        extra = encode_field(240, b'x' * 8192) + encode_field(243, b'opaque243')
        await self.probe('unrecognized', opening(extra))

    async def test_truncated_opening_fin_is_distinct_from_empty_fin(self):
        await self.probe('unrecognized', opening()[:-1], eof=True)

    async def test_idle_peer_times_out_after_contact(self):
        with patch.object(contact, '_OPEN_WAIT', 0.1):
            await self.probe('silent')

    async def test_trust_change_while_reading_partial_opening(self):
        await self.probe('stopped', opening()[:5],
                         interrupt=dict(command='configure', trusted_only=True))

    async def test_opening_picker_while_waiting_for_first_byte(self):
        await self.probe('stopped', interrupt=dict(command='scan', value=True))

    async def test_command_requires_beta_and_exact_explicit_confirmation(self):
        with patch.object(sys, '_androp_vendor_beta', False):
            await self.model.command(self.request)
        for change in ({'id': 'X' * 32}, {'id': 5}, {'address': self.host}, {'port': 1234},
                       {'confirmed': 1}, {'confirmed': False}, {'confirmed': 'true'}):
            await self.model.command(self.request | change)
        await self.model.command(dict(command='honor_accept', id=self.request['id']))
        self.assertEqual(self.progress(), [])
        self.assertEqual(self.rows()[-1][0]['id'], self.request['id'])
        self.assert_quiet()

    async def test_one_return_connection_without_enrollment_or_file_session(self):
        job, listener = await self.start_contact()
        await self.connect(listener)
        await asyncio.wait_for(job, 2)
        self.assertEqual(listener.fileno(), -1)
        self.assertEqual(self.progress(), ['sent', 'contact'])
        self.assertIsNone(self.model.session)
        self.assertFalse(self.model.outgoing or self.model.trusted_ids or self.model.decisions)
        self.assertFalse(self.model.peers or self.model.devices)
        self.assertEqual({name for name, _ in self.messages},
                         {'honor_candidates', 'diagnostic', 'honor_progress'})
        logged = str([d for name, d in self.messages if name != 'honor_candidates'])
        for secret in (self.host, self.request['id'], 'external', 'private'):
            self.assertNotIn(secret, logged)
        await self.model.command(self.request)
        self.assertEqual(self.progress()[-1], 'expired')
        self.assert_quiet()

    async def test_repeat_search_cannot_erase_a_fast_contact(self):
        job, listener = await self.start_contact()
        responder = self.contact.responder
        responder._expire()
        await self.connect(listener)
        await asyncio.wait_for(job, 2)
        links = native.interfaces()
        args = (query(flags=b'\0', token=b'new'), self.phone.getsockname(), links[0], links, self.mac)
        responder.observe(*args)
        self.assertEqual(self.rows()[-1], [])
        self.assertEqual(self.progress(), ['sent', 'contact'])
        responder._answered[self.host] = 0
        responder._expire()
        responder.observe(*args)
        self.assertNotEqual(self.rows()[-1][0]['id'], self.request['id'])
        self.assert_quiet()

    async def test_expired_before_confirmation(self):
        self.contact.responder._pending[self.host].expires = 0
        await self.model.command(self.request)
        self.assertEqual(self.progress(), ['expired'])
        self.assertEqual(self.rows()[-1], [])
        self.assert_quiet()

    async def test_receiver_closed_before_confirmation(self):
        await self.model.command(dict(command='enabled', value=False))
        await asyncio.gather(*self.model.jobs, return_exceptions=True)
        self.assertIsNone(self.model.native_discovery._honor_contact)
        self.assertEqual(self.rows()[-1], [])
        await self.model.command(self.request)
        self.assertEqual(self.progress(), ['expired'])
        self.assert_quiet()

    async def test_bind_denied_sends_nothing(self):
        with patch.object(contact, 'bind_interface', side_effect=PermissionError):
            await self.model.command(self.request)
        self.assertEqual(self.progress(), ['permission'])
        self.assert_quiet()

    async def test_port_conflict_sends_nothing(self):
        occupied = self.endpoint(socket.SOCK_STREAM)
        occupied.listen(1)
        with patch.object(contact, '_CONTROL_PORT', occupied.getsockname()[1]):
            await self.model.command(self.request)
        self.assertEqual(self.progress(), ['port_busy'])
        self.assert_quiet()

    async def test_no_return_connection_releases_listener(self):
        with patch.object(contact, '_WAIT', 0.1):
            job, listener = await self.start_contact()
            await self.model.command(self.request)
            await asyncio.wait_for(job, 2)
        self.assertEqual(self.progress(), ['sent', 'busy', 'no_contact'])
        self.assertEqual(listener.fileno(), -1)
        self.assert_quiet()

    async def test_route_lost_before_tcp_return(self):
        job, listener = await self.start_contact()
        with patch.object(contact, 'interfaces', return_value=[]):
            await self.connect(listener)
            await asyncio.wait_for(job, 2)
        self.assertEqual(self.progress(), ['sent', 'stopped'])
        self.assert_quiet()

    async def test_unselected_sources_cannot_complete_the_check(self):
        # macOS may not have a second loopback address. Retain the real TCP
        # connection and change only the source tuple delivered by accept().
        loop = asyncio.get_running_loop()
        accept = loop.sock_accept

        async def unrelated(sock):
            conn, (_, port) = await accept(sock)
            return conn, ('127.0.0.2', port)

        with patch.object(loop, 'sock_accept', unrelated):
            job, listener = await self.start_contact()
            for _ in range(16):
                await self.connect(listener)
            await asyncio.wait_for(job, 2)
        self.assertEqual(self.progress(), ['sent', 'unavailable'])
        self.assert_quiet()

    async def interrupt(self, command):
        job, listener = await self.start_contact()
        await self.model.command(command)
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(job, 2)
        self.assertEqual(listener.fileno(), -1)
        self.assertEqual(self.progress(), ['sent', 'stopped'])
        await self.model.command(self.request)
        self.assertEqual(self.progress()[-1], 'expired')
        self.assert_quiet()

    async def test_trusted_only_interrupts_wait(self):
        await self.interrupt(dict(command='configure', trusted_only=True))

    async def test_recipient_picker_interrupts_wait(self):
        await self.interrupt(dict(command='scan', value=True))

    async def test_sleep_interrupts_wait(self):
        await self.interrupt(dict(command='observer_sleep', value=True))
