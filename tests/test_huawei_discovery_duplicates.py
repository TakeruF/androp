# SPDX-License-Identifier: GPL-3.0-only
"""An accepted Nearby reply belongs to one TCP opening, even across a rebind."""
import asyncio
import unittest
from unittest.mock import patch

import test_huawei_legacy_routing as routing
from test_huawei_discovery_legacy import HOST, mobile, runtime
from test_huawei_hbn_discovery import with_mid
from test_huawei_native_compat import active_sender_reply, record


class DiscoveryDuplicates(unittest.IsolatedAsyncioTestCase):
    # Use the same mock listener and stop at the first read, before authentication.
    setUp = routing.LegacyRouting.setUp
    listen = routing.LegacyRouting.listen
    accept = routing.LegacyRouting.accept
    replace = routing.LegacyRouting.replace
    finish = routing.LegacyRouting.finish
    assert_stopped = routing.LegacyRouting.assert_stopped

    async def reopen(self, reply):
        old, first = self.accept()
        await asyncio.sleep(0)
        self.share.datagram(record(reply))
        self.assertTrue(self.share._awaiting_discovery.event.is_set())
        self.replace()  # Same LAN, before receive() resumes.
        self.now.return_value += 2
        new, second = self.accept()
        await asyncio.sleep(0)
        self.assertIsNotNone(self.share._awaiting_discovery.check_started)
        self.assertEqual(old.poll(), 0)
        return new, first, second

    async def test_duplicate_con_is_acked_but_only_current_sender_reaches_read(self):
        previous = active_sender_reply(devicename='Previous')
        new, first, second = await self.reopen(previous)
        with patch.object(self.share, 'send_datagram') as send:
            self.share.datagram(record(previous))
            send.assert_called_once_with(HOST, b'\x60\x00' + previous[2:4])
        self.now.return_value += .01
        current = active_sender_reply(devicename='Current', deviceId='{"UDID":"other"}')
        self.share.datagram(record(with_mid(current, 263)))
        await self.finish(first, second)
        self.read.assert_called_once_with(new, 4)
        self.assertEqual(self.engine.reset.call_args.args[0]['peer'], 'Current')

    async def test_duplicate_port_bearing_non_alone_times_out_without_ack_or_route(self):
        reply = b'\x50' + mobile(mode=10, bType=3, seqNo=0)[1:]
        with patch.object(runtime, 'DISCOVERY_GRACE', .03):
            new, first, second = await self.reopen(reply)
            with patch.object(self.share, 'send_datagram') as send:
                self.share.datagram(record(reply))
                send.assert_not_called()
            await self.finish(first, second)
        self.read.assert_not_called()
        self.assertEqual(new.poll(), 0)
        self.assertFalse(self.share._incoming_candidates(HOST))
        self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected', phase='undiscovered_peer')

    def test_retry_by_mid_body_source_or_original_expiry(self):
        raw = active_sender_reply()

        def accepted(at, data, host=HOST):
            self.now.return_value = at
            wait = self.share._awaiting_discovery = runtime._DiscoveryWait(host, asyncio.Event(), at)
            self.share.datagram(record(data, host=host))
            return wait.event.is_set()

        self.assertTrue(accepted(10, raw))
        self.assertTrue(accepted(11, with_mid(raw, 1)))
        self.assertTrue(accepted(12, active_sender_reply(devicename='Renamed')))
        self.assertTrue(accepted(13, active_sender_reply(deviceId='{"UDID":"other"}')))
        other = '192.168.30.4'
        self.assertTrue(accepted(14, active_sender_reply(wlanIp=other), other))
        self.assertFalse(accepted(10 + runtime.PEER_LIFETIME - .01, raw))
        self.assertTrue(accepted(10 + runtime.PEER_LIFETIME, raw))
