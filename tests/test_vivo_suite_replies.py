# SPDX-License-Identifier: GPL-3.0-only
"""X300 Pro WLAN refusal paths. Synthetic packets and in-memory streams only."""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_vivo_connbase import PC, PHONE, SHARE, SUITE, envelope, fixture
from test_vivo_native import IP, LINK, mobile_reply
from vivo_connbase import (ConnectionEvent, SenderMismatch, parse_connection_frame,
                           read_share_request)
from vivo_discovery import picker_reply
import vivo_native
import vivo_request


def refusal(value, **changes):
    # ConnBase u6.c.run replaces target_id with the phone's ID. No name
    # or account is needed in a negative response.
    fields = dict(id=87654321, type=1, service_id=SUITE, target_id=PHONE,
                  bytes=[value], requestType=0, isTunnel=False,
                  extra_info='{"connbaseVersion":3111,"mobilePcsuiteVersion":60011}')
    return envelope(json.dumps(fields | changes, separators=(',', ':')).encode())


class SuiteRefusals(unittest.IsolatedAsyncioTestCase):
    def test_only_documented_suite_failures_with_matching_sender(self):
        known = {11: 'phone_busy', 13: 'phone_cloud_busy', 28: 'phone_auth_failed'}
        for value, event in known.items():
            with self.subTest(value=value):
                frame = refusal(value)
                self.assertEqual(parse_connection_frame(frame, expected_id=PHONE),
                                 ConnectionEvent('suite', event, False))
                for other in (PC, PHONE.upper(), 'abc124'):
                    with self.assertRaises(SenderMismatch):
                        parse_connection_frame(frame, expected_id=other)
                for fields in (dict(service_id=SHARE), dict(id=12345678), dict(type=2),
                               dict(bytes=[value, 1]), dict(extra_info='{"port":true}'),
                               dict(extra_info='{"a":1,"a":1}')):
                    with self.assertRaises(ValueError):
                        parse_connection_frame(refusal(value, **fields), expected_id=PHONE)
        for value in (-1, 5, 10, 12, 14, 27, 29, 255, 267, 11.0, '13', True, None, [28]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_connection_frame(refusal(value), expected_id=PHONE)

    async def test_suite_failures_are_never_phone_share_offers(self):
        for value in (11, 13, 28):
            for service in (SUITE, SHARE):
                reader = asyncio.StreamReader()
                reader.feed_data(refusal(value, service_id=service, extra_info='{"port":"8084"}'))
                reader.feed_eof()
                with self.assertRaises(ValueError):
                    await read_share_request(reader, expected_id=PHONE)

    async def test_one_selected_request_ends_on_the_first_reply(self):
        for packet, status in (
            (refusal(11), 'phone_busy'), (refusal(13), 'phone_cloud_busy'),
            (refusal(28), 'phone_auth_failed'), (refusal(2), 'declined'),
            (refusal(11, target_id=PC), 'mismatch'), (refusal(13, target_id=PHONE.upper()), 'mismatch'),
            (refusal(28, target_id='abc124'), 'mismatch'), (refusal(2, target_id=PC), 'mismatch'),
            (refusal(13, service_id=SHARE), 'unexpected'), (refusal(12), 'unexpected'),
            (refusal(29), 'unexpected'), (refusal(11)[:-1], 'closed'),
            (fixture(bytes=[1], service_id=SUITE), 'accepted'),
        ):
            with self.subTest(status=status, length=len(packet)):
                await self.check_request(packet, status)

    async def check_request(self, packet, status):
        events = []
        engine = SimpleNamespace(busy=False, trusted_only=False, publish_peers=Mock())
        receiver = vivo_native.VivoReceiver(engine, Mock(), searching=lambda: 1)
        receiver.sync(enabled=False)
        identity = picker_reply(mobile_reply(services=SUITE))[2]
        receiver._record_target(identity, IP, LINK, 1, PC)
        self.addCleanup(receiver._reset_targets)
        requester = vivo_request.VivoRequester(receiver, lambda k, **v: events.append((k, v)))
        command = dict(command='vivo_request', id=receiver.rows()[0]['id'],
                       confirmed=True, attempt='d' * 32)
        reader = asyncio.StreamReader()

        def reply():
            reader.feed_data(packet[:13])
            loop = asyncio.get_running_loop()
            loop.call_soon(reader.feed_data, packet[13:])
            if status != 'closed':
                loop.call_soon(reader.feed_data, refusal(11))
            loop.call_soon(reader.feed_eof)

        writer = Mock(drain=AsyncMock(side_effect=reply))
        with patch.object(vivo_native, 'interfaces', return_value=[LINK]), \
                patch.object(vivo_request, '_connect', return_value=(reader, writer)) as connect:
            await requester.request(command | dict(confirmed=False))
            connect.assert_not_called()
            events.clear()
            async with asyncio.timeout(2):
                await requester.request(command)
            connect.assert_awaited_once()
            writer.write.assert_called_once()
            sent = json.loads(writer.write.call_args.args[0][14:])
            self.assertEqual(sent, dict(bytes=[0], deviceName='anDrop', channel=0, id=87654321,
                                        open_Id='', service_id=SUITE, target_id=PC,
                                        account='', type=1, extra_info='{}'))
            writer.close.assert_called_once()
            self.assertIsNone(requester.job)
            self.assertEqual(await reader.read(), b'' if status == 'closed' else refusal(11))
            expected = []
            for code in ('connecting', 'sent', status):
                expected.append(('diagnostic', dict(detail='vivo_request_' + code, phase='discovery')))
                expected.append(('vivo_request_status', dict(attempt=command['attempt'], code=code)))
            self.assertEqual(events, expected)
            for private in (PHONE, PC, IP, LINK.address, 'private', 'connbaseVersion'):
                self.assertNotIn(private, str(events))
            receiver._record_target(identity, IP, LINK, 1, PC)
            self.assertFalse(receiver.rows())
            await requester.request(command)
            self.assertEqual(events[-1][1]['code'], 'expired')
            connect.assert_awaited_once()
