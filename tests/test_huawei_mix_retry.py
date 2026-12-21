# SPDX-License-Identifier: GPL-3.0-only
"""Mixed Huawei Share discovery and retry with synthetic LAN events."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_huawei_discovery_legacy import HOST, LOCAL, mobile, runtime
from test_huawei_hbn_discovery import direct, with_mid
from test_huawei_native_compat import record
from test_huawei_onehop import announce


HBN_HOST = '192.168.30.4'


class MixedRetry(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.clock = self.enterContext(patch.object(runtime, 'time')).monotonic
        self.clock.return_value = 10.0
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=False, busy=False,
                           trusted_only=False, _observer_sleep=False, brand_hints={}, session=None,
                           picker_token=None, destination=self.folder, reset=AsyncMock())
        self.engine.name = 'Fixture'
        self.share = runtime.HuaweiRuntime(self.engine, Mock())
        self.share.local, self.share.enabled = LOCAL, True
        self.share.listener, self.share.port, self.share.identity = object(), 12345, 'fixture'
        self.share.receiver = Mock()
        self.read = self.share.receiver.transfer.auth.read_frame
        self.read.side_effect = EOFError
        self.share.announce()
        self.hbn_query = announce(wlanIp=HBN_HOST, coapUri=f'coap://{HBN_HOST}/device_discover',
                                  serviceData='port:4444,')

    async def incoming(self, response=None, *, check_reply=None, elapsed=.11):
        stream, children = Mock(), Mock()
        stream.peer_address.return_value = HOST
        searches = []
        loop = asyncio.get_running_loop()

        def finish_check():
            self.clock.return_value += elapsed
            self.share.datagram(record(self.hbn_query, HBN_HOST))
            if check_reply is not None:
                self.share.datagram(record(check_reply))

        def emit_datagram(destination, raw):
            if b'device_discover\xff' not in raw:
                return
            body = json.loads(raw.split(b'device_discover\xff', 1)[1].rstrip(b'\0'))
            if body['mode'] != 1:
                return
            searches.append((destination, body['bType']))
            if body['bType'] == 3:
                loop.call_soon(finish_check)
            elif response is not None:
                self.share.datagram(record(response))

        with patch.object(self.share, 'send_datagram', side_effect=emit_datagram):
            await self.share.receive(stream, children)
        children.close.assert_called_once()
        return stream, searches

    async def test_incoming_retry_rechecks_broadcast_cooldown_after_unicast_wait(self):
        # First opening gets no usable reply. One other phone is searching in 4.2 format.
        _, searches = await self.incoming()
        self.assertEqual(searches, [(HOST, 3), ('broadcast', 0)])
        self.read.assert_not_called()

        # The individual check can run again, and the broadcast becomes due
        # while we are waiting for its answer.
        self.clock.return_value = 13.02
        fresh = direct(seqNo=0, serviceData='port:2468,')
        stream, searches = await self.incoming(fresh)
        self.assertEqual(searches, [(HOST, 3), ('broadcast', 0)])
        self.read.assert_called_once_with(stream, 4)
        self.share.receiver.inspect_offer.assert_not_called()
        self.engine.approve_receive.assert_not_called()
        self.assertFalse(self.share.visible_peers() or self.share.incoming_queries)

    async def test_incoming_retry_still_honors_the_shared_broadcast_cooldown(self):
        await self.incoming(elapsed=.19)
        self.clock.return_value = 13.02
        _, searches = await self.incoming(direct(seqNo=0, serviceData='port:2468,'), elapsed=.11)
        self.assertEqual(searches, [(HOST, 3)])
        self.read.assert_not_called()
        self.assertFalse(self.share.visible_peers())

    async def test_current_reply_during_unicast_wait_needs_no_broadcast(self):
        await self.incoming()
        self.clock.return_value = 13.02
        current = mobile(bType=5, mode=0, serviceData='port:7777,')
        stream, searches = await self.incoming(check_reply=current)
        self.assertEqual(searches, [(HOST, 3)])
        self.read.assert_called_once_with(stream, 4)
        peer, = self.share.peers.values()
        self.assertEqual((peer['host'], peer['port']), (HOST, 7777))
        self.share.receiver.inspect_offer.assert_not_called()

    async def test_reopened_picker_keeps_fresh_route_after_restart_and_send_failure(self):
        self.engine.discovering, self.engine.picker_token = True, object()
        self.share.announce()
        old = with_mid(direct(seqNo=65535, serviceData='port:2468,'), 7)
        self.share.datagram(record(old))
        row, = self.share.visible_peers()
        selected = self.folder / 'fixture.txt'
        selected.write_text('fixture', encoding='utf-8')
        with patch.object(runtime.subprocess, 'Popen', side_effect=ConnectionRefusedError) as launch:
            await self.share.send(row['id'], [selected], row['name'], None, preserve_originals=True)
            launch.assert_called_once()
            first = launch.call_args.args[0]
            self.assertEqual(first[first.index('--port') + 1], '2468')
            self.engine.discovering, self.engine.picker_token = False, None
            self.share.sync_nearby_visibility()

            self.clock.return_value = 11.0
            self.engine.discovering, self.engine.picker_token = True, object()
            self.share.announce()
            self.share.datagram(record(self.hbn_query, HBN_HOST))
            # Same phone after a restart with a new advertised port and reset
            # sequence. A delayed copy of the previous reply arrives afterward.
            fresh = with_mid(direct(seqNo=0, serviceData='port:7777,'), 7)
            self.share.datagram(record(fresh))
            self.clock.return_value = 11.2
            self.share.datagram(record(old))
            self.assertEqual(self.share.visible_peers(), [row])
            self.assertEqual(self.share.peers[row['id']]['last'], 11.0)

            await self.share.send(row['id'], [selected], row['name'], None, preserve_originals=True)
            self.assertEqual(launch.call_count, 2)
            second = launch.call_args.args[0]
            self.assertEqual(second[second.index('--port') + 1], '7777')
        self.assertFalse(self.share.senders)
        self.assertEqual([call.args[1] for call in self.engine.update.call_args_list].count('failed'), 2)
