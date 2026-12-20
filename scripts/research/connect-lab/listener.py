# SPDX-License-Identifier: GPL-3.0-only
"""Connect Lab worker. No peer addresses in arguments, output or files."""
import asyncio
import base64
import contextlib
import io
import json
import struct
import subprocess
import sys
import time

from vendor_lan import failure_code, observe
from lyra_discovery import classify_lyra_mdns
from vivo_connbase import ConnectionEvent, parse_connection_frame
import vivo_lab


KINDS = {
    'lyra': ('share_service', 'share_bitmap', 'connect_info', 'txt', 'advertisement', 'query'),
    'vivo': ('mobile_pc_share', 'pad_pc_share', 'mobile_pcsuite', 'pad_pcsuite',
             'pc_share_query', 'pc_share', 'advertisement', 'query'),
}
LISTENER_STEPS = ('listening', 'on_link', 'join_denied', 'join_port_busy', 'join_unavailable',
                  'receive_denied', 'receive_port_busy', 'receive_unavailable')
REPLY_STEPS = {'route', 'reserve_tcp', 'bind_udp', 'join_udp', 'wait_query', 'datagram', 'query',
               'send_reply', 'reply_sent', 'query_encoding', 'query_framing', 'query_fields', 'query_service'}
OPENING_STEPS = {'listen', 'accepted', 'header', 'body', 'parse', 'eof', 'read_timeout', 'disconnected',
                 'header_prefix', 'header_size', 'body_json', 'body_fields', 'body_port'}


class Trace:
    """Only the first occurrence of each allowed milestone, relative to this worker."""
    def __init__(self, action):
        self.start = time.monotonic()
        self.steps = {}
        if action in KINDS:
            families = ('v4_', 'v6_') if action == 'lyra' else ('v4_',)
            self.allowed = {'interfaces', 'no_link'} | {
                family + kind for family in families for kind in LISTENER_STEPS + KINDS[action]
            }
        else:
            self.allowed = REPLY_STEPS | OPENING_STEPS if action == 'open' else REPLY_STEPS

    def __call__(self, step):
        if step in self.allowed and step not in self.steps:
            self.steps[step] = max(0, min(120_000, int((time.monotonic() - self.start) * 1000)))

    def report(self, verdict):
        return '|'.join([verdict, *(f'{step}:{ms}' for step, ms in self.steps.items())])


def verdict(family, codes):
    # Discovery stages are independent. Never splice one device's query
    # together with another device's response to infer a connected session.
    if family not in KINDS:
        raise ValueError
    prefix = 'lan_' + family + '_'
    problem = next((value for value in ('denied', 'port_busy', 'unavailable',
                                        'partial_denied', 'partial_busy', 'partial')
                    if prefix + value in codes), None)
    for kind in KINDS[family]:
        if prefix + kind in codes or (family == 'lyra' and prefix + 'ipv6_' + kind in codes):
            return kind + '+' + problem if problem else kind
    return problem or 'silent'


def run(line, *, trace=None):
    options = {'trace': trace} if trace else {}
    if line in ('vivo', 'lyra'):
        return verdict(line, asyncio.run(observe(families=[line], **options)))
    if line.startswith(('reply ', 'open ')):
        mode, phone = line.split(' ', 1)
        # The CLI also prints interactive prompts. Never relay arbitrary text.
        with contextlib.redirect_stdout(io.StringIO()):
            if mode == 'open':
                outcome = vivo_lab.run(phone, opening=True, **options)
                return outcome if outcome in {
                    'no_query', 'no_tcp', 'link_changed', 'frame_incomplete', 'frame_invalid',
                    'sender_mismatch', 'other_frame', 'request_port', 'request_no_port',
                } else 'failed'
            outcome = vivo_lab.run(phone, **options)
        return {'no_query': 'no_query', 'query_received > reply_sent': 'replied'}[outcome]
    if line == 'self_check':
        service = b'\x0a_lyra-mdns\x04_udp\x05local\0'
        request = struct.pack('!6H', 0, 0, 1, 0, 0, 0) + service + struct.pack('!HH', 12, 1)
        pc = vivo_lab.pc_response('02aabbccddee', '2026-12-16 00:00:00')
        obj = json.loads(base64.b64decode(pc.split(b'compatGsonStr:')[1]))
        query = (b'M-SEARCH * HTTP/1.1\r\nopenId:\r\ndeviceId:abc123\r\n'
                 b'Service:com.vivo.share.CONNECT_PC\r\n\r\n')
        body = (b'{"id":87654321,"type":1,"target_id":"abc123","bytes":[0],'
                b'"service_id":"com.vivo.share.CONNECT_PC"}')
        frame = b'PAY_LOAD_1' + struct.pack('>I', len(body)) + body
        opening = parse_connection_frame(frame, expected_id=vivo_lab.share_query_sender(query))
        if (classify_lyra_mdns(request, detailed=True) == 'query'
                and opening == ConnectionEvent('share', 'request', False)
                and vivo_lab.classify_vivo_ssdp(pc, detailed=True) == 'pc_share'
                and obj['deviceType'] == 'pc'
                and verdict('lyra', ['lan_lyra_partial_denied']) == 'partial_denied'
                and verdict('vivo', ['lan_vivo_pc_share', 'lan_vivo_partial_busy']) == 'pc_share+partial_busy'):
            return 'checked'
    return 'invalid'


def outcome(line, trace):
    try:
        return run(line, trace=trace)
    except ValueError:
        return 'invalid'
    except OSError as error:
        return failure_code(error)
    except subprocess.SubprocessError:
        return 'unavailable'
    except Exception:
        return 'failed'


def main():
    line = sys.stdin.buffer.readline(40)
    if not line.endswith(b'\n') or not line.isascii():
        return 'invalid'
    command = line[:-1].decode('ascii')
    if command.startswith('trace '):
        command = command[6:]
        if command not in KINDS and not command.startswith(('reply ', 'open ')):
            return 'invalid'
        trace = Trace(command.partition(' ')[0])
        return trace.report(outcome(command, trace))
    return outcome(command, None)


if __name__ == '__main__':
    print(main(), flush=True)
