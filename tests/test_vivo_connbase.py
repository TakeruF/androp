# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic ConnBase frames only. No vendor app, socket or session needed."""
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from vivo_connbase import (ConnectionEvent, ShareRequest, UnexpectedPort, parse_connection_frame,
                           read_connection_frame, read_share_request)
from vivo_discovery import classify_vivo_ssdp

SHARE = 'com.vivo.share.CONNECT_PC'
SUITE = 'com.vivo.pcsuite.SERVICE'
PHONE = 'abc123'
PC = '02aabbccddee'


def envelope(body):
    return b'PAY_LOAD_1' + struct.pack('>I', len(body)) + body


def fixture(**fields):
    body = {'id':87654321, 'type':1, 'service_id':SHARE, 'target_id':PHONE,
            'deviceName':'携帯', 'open_Id':'', 'bytes':[0], 'account':''}
    return envelope(json.dumps(body | fields, ensure_ascii=False, separators=(',',':')).encode())


class ConnBase(unittest.IsolatedAsyncioTestCase):
    async def test_query_and_fragmented_request(self):
        query = (b'M-SEARCH * HTTP/1.1\r\nopenId:\r\ndeviceId:abc123\r\n'
                 b'Service:com.vivo.share.CONNECT_PC\r\n\r\n')
        self.assertEqual(classify_vivo_ssdp(query, detailed=True), 'pc_share_query')
        frame = fixture()
        self.assertEqual(int.from_bytes(frame[10:14], 'big'), len(frame)-14)
        stream = asyncio.StreamReader()
        read = asyncio.create_task(read_connection_frame(stream, expected_id=PHONE))
        for i in range(0, len(frame), 3):
            stream.feed_data(frame[i:i+3])
            await asyncio.sleep(0)
        self.assertEqual(await read, ConnectionEvent('share','request',False))

    async def test_coalesced_control_and_no_sensitive_output(self):
        stream = asyncio.StreamReader()
        extra = json.dumps({'port':'8080','deviceType':'phone','unknown':'do not retain'})
        stream.feed_data(fixture(extra_info=extra, open_Id='synthetic', account='synthetic')
                         + fixture(service_id=SUITE, bytes=[1]))
        stream.feed_eof()
        first = await read_connection_frame(stream, expected_id=PHONE)
        self.assertEqual(asdict(first), {'service':'share','event':'request','has_port_hint':True})
        self.assertEqual(await read_connection_frame(stream, expected_id=PHONE),
                         ConnectionEvent('suite','phone_accept',False))
        self.assertTrue(stream.at_eof())

    async def test_truncated_or_oversize_frame(self):
        partial = asyncio.StreamReader()
        partial.feed_data(fixture()[:-1])
        partial.feed_eof()
        with self.assertRaises(asyncio.IncompleteReadError):
            await read_connection_frame(partial, expected_id=PHONE)
        large = asyncio.StreamReader()
        large.feed_data(b'PAY_LOAD_1' + bytes([255])*4)
        with self.assertRaises(ValueError):
            await read_connection_frame(large, expected_id=PHONE)

    async def test_only_selected_pc_share_uses_the_phone_listener_range(self):
        for port in range(8080, 8085):
            stream = asyncio.StreamReader()
            frame = fixture(extra_info=json.dumps({'port':str(port), 'ipAddress':'192.0.2.3'}))
            stream.feed_data(frame)
            stream.feed_eof()
            request = await read_share_request(stream, expected_id=PHONE)
            self.assertEqual(request, ShareRequest(port))
            self.assertNotIn(str(port), repr(request))
            self.assertEqual(asdict(parse_connection_frame(frame, expected_id=PHONE)),
                             {'service':'share', 'event':'request', 'has_port_hint':True})
        for rejected in (True, 0, 443, 8079, 8085, '8081', 8081.0):
            with self.assertRaises(UnexpectedPort):
                ShareRequest(rejected)

    def test_phone_and_pc_states_are_distinct(self):
        for service, name in [(SHARE, 'share'), (SUITE, 'suite')]:
            for code, event in enumerate(('request','phone_accept','phone_reject','pc_accept','pc_reject')):
                sender = PHONE if code < 3 else PC
                frame = fixture(type=1 if sender == PHONE else '1', service_id=service,
                                bytes=[code], target_id=sender)
                self.assertEqual(parse_connection_frame(frame, expected_id=sender),
                                 ConnectionEvent(name, event, False))

    def test_unrelated_or_malformed_control(self):
        invalid = [fixture(id=12345678), fixture(service_id=SHARE+'.extra'), fixture(type=True),
                   fixture(target_id=PC), fixture(bytes=[True]), fixture(bytes=[0,3]),
                   fixture(bytes=[5]), fixture() + b'x', fixture()[1:],
                   envelope(b'{"id":87654321,' + fixture()[15:]), envelope(b'\xff'),
                   fixture(extra_info='{"port":true}'), fixture(extra_info='{"port":-1}'),
                   fixture(extra_info='{"port":90000}'), fixture(extra_info='{"port":"1:1"}')]
        for packet in invalid:
            with self.assertRaises(ValueError):
                parse_connection_frame(packet, expected_id=PHONE)
