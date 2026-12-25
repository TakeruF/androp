# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in control records. Never dump opaque bodies, credentials or file bytes."""
import base64
import json
import re
import time
import traceback
from pathlib import Path

# Unknown values and nested encoded data stay structural. No raw fallback on parse errors.
_VALUES = set("""deviceName device_name deviceType deviceId target_id senderId senderName id type bytes
    service_id channel serviceRecord Service version versions port ip wlan wlan_accept state number
    isFast pv threadLimit fileCount fileName totalSize mimeType name size speed flags model brand
    file fileList vivoOptionalParams extra_info status""".split())


def _view(value, depth=0, allow=True):
    if depth > 6:
        return '<depth>'
    if isinstance(value, dict):
        result = {}
        for k, v in list(value.items())[:80]:
            key = k if re.fullmatch('[a-zA-Z_][a-zA-Z0-9_.-]{0,63}', k) else '<unknown>'
            if k == 'extra_info' and isinstance(v, str):
                try:
                    v = json.loads(v)
                except ValueError:
                    v = None
            result[key] = _view(v, depth + 1, allow and k in _VALUES)
        return result
    if isinstance(value, list):
        return [_view(v, depth + 1, allow) for v in value[:500]]
    if not allow:
        return {'type': type(value).__name__, 'length': len(str(value))}
    if isinstance(value, str):
        return value[:320]
    return value


def describe(data, protocol):
    if isinstance(data, str):
        data = data.encode()
    result = {'length': len(data)}
    try:
        if protocol == 'HONOR':
            from honor_discovery import classify_honor_lan
            result['type'] = classify_honor_lan(data)
            return result
        if protocol == 'UDP2200':
            lines = data.decode('ascii').splitlines()
            headers = dict(line.split(':', 1) for line in lines[1:] if ':' in line)
            if 'compatGsonStr' in headers:
                value = json.loads(base64.b64decode(headers['compatGsonStr'], validate=True))
            else:
                value = headers
        elif protocol == 'TCP10191':
            result['header'] = data[:14].hex() if data.startswith(b'PAY_LOAD_1') else 'unexpected'
            value = json.loads(data[14:])
        elif protocol == 'WSS':
            head, _, body = data.partition(b'?')
            if re.fullmatch(rb'(action|ack):[0-9]{1,10}:[A-Za-z0-9_]{1,64}', head):
                result['action'] = head.decode()
            value = json.loads(body or b'{}')
        elif data in (b'3', b'ready', b'cancel'):
            return dict(result, hex=data.hex())
        else:
            value = json.loads(data)
        if isinstance(value, dict):
            if protocol == 'TCP10191':
                from vivo_connbase import _SERVICES, _SUITE_EVENTS, _EVENTS, _PC_SUITE
                service = value.get('service_id')
                events = _SUITE_EVENTS if service == _PC_SUITE else _EVENTS
                codes = value.get('bytes')
                checks = {
                    'service_id': isinstance(service,str) and service in _SERVICES,
                    'target_id': isinstance(value.get('target_id'),str),
                    'id': type(value.get('id')) is int and value['id']==87654321,
                    'type': (type(value.get('type')) is int and value['type']==1) or value.get('type')=='1',
                    'bytes': isinstance(codes,list) and len(codes)==1 and type(codes[0]) is int and codes[0] in events,
                    'extra_info': isinstance(value.get('extra_info',''),str),
                }
                result['unexpected'] = [key for key,ok in checks.items() if not ok]
            result['shape'] = {k:[type(v).__name__,len(v) if isinstance(v,(str,list,dict)) else None]
                               for k,v in list(value.items())[:80] if re.fullmatch('[a-zA-Z_][a-zA-Z0-9_.-]{0,63}',k)}
            result['fields'] = _view(value)
            if protocol == 'GATT' and set(value) <= _VALUES and all(type(v) in (bool,int) for v in value.values()):
                result['hex'] = data.hex()
    except (ValueError, TypeError, RecursionError):
        result['invalid'] = True
    return result


class WireTrace:
    raw = False

    def detail(self, layer, **fields):
        if not self.raw or not self.session or time.monotonic() >= self.deadline:
            return
        try:
            text = json.dumps(dict(ms=time.time_ns()//1000000, layer=layer, **fields),
                              ensure_ascii=False, allow_nan=False, separators=(',', ':'))
            if len(text.encode()) > 262144:
                text = json.dumps(dict(layer=layer, truncated=True, length=len(text)))
            self.emit('wire_trace', session=self.session, text=text)
        except Exception:
            return

    def failure(self, error):
        if self.raw:
            self.detail('error', exception=type(error).__name__, errno=getattr(error,'errno',None),
                        stack=[f'{Path(f.filename).name}:{f.lineno} {f.name}'
                               for f in traceback.extract_tb(error.__traceback__, limit=-16)])

    def packet(self, layer, direction, data, **fields):
        if self.raw and isinstance(data, (bytes, bytearray, str)):
            try:
                self.detail(layer, direction=direction, **fields, **describe(bytes(data) if isinstance(data,bytearray) else data, layer))
            except Exception:
                pass

    def channel(self, ws, transfer):
        return Channel(ws, self, transfer)


class Channel:
    def __init__(self, ws, trace, transfer):
        self.ws, self.trace, self.transfer = ws, trace, transfer

    def __getattr__(self, name):
        return getattr(self.ws, name)

    async def receive(self, *args, **kwargs):
        frame = await self.ws.receive(*args, **kwargs)
        if frame.type.name in ('CLOSE','CLOSED','CLOSING','ERROR'):
            self.trace.detail('WSS', step=frame.type.name, transfer=self.transfer)
        self.trace.packet('WSS', 'rx', getattr(frame, 'data', None), transfer=self.transfer)
        return frame

    async def send_str(self, data, *args, **kwargs):
        self.trace.packet('WSS', 'tx', data, transfer=self.transfer)
        return await self.ws.send_str(data, *args, **kwargs)
