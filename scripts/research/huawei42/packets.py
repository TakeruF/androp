# SPDX-License-Identifier: GPL-3.0-only
"""Generate three datagrams in memory using the shipping Python encoder."""
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from huawei_runtime import HuaweiRuntime

sys._androp_vendor_beta = True
share = HuaweiRuntime(SimpleNamespace(name='試験用 Mac', huawei_enabled=True, scan_enabled=True,
                                     trusted_only=False, _observer_sleep=False, busy=False), None)
share.enabled = True
share.listener = object()
share.local = SimpleNamespace(address='192.0.2.2')
share.identity = '010203040506'
share.port = 33651
packets = {}
for label, discovering, broadcast in [('publish', False, True), ('reply', False, False), ('query', True, True)]:
    target = '192.0.2.255' if broadcast else '192.0.2.3'
    raw = share.legacy_packet(target, discovering, broadcast=broadcast)
    fields = json.loads(raw[raw.index(b'\xff', 4) + 1:-1])
    if (fields['bType'] != 0 or fields['mode'] != (1 if discovering else 10)
            or ('coapUri' in fields) != discovering or raw[-1] != 0):
        raise RuntimeError(label)
    packets[label] = fields

if len(sys.argv) > 2:
    raise SystemExit('usage: packets.py [public-reference]')
if len(sys.argv) == 2:
    # These are the public parser's objects, not a reconstruction of reservedInfo.
    spec = importlib.util.spec_from_file_location(
        'huawei42_discovery_reply', Path(__file__).resolve().parent / 'discovery' / 'reply.py')
    reply = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reply)

    reference = sys.argv[1]
    sys.addaudithook(reply.offline)
    reply.ID = 'A1B2C3D4E5F6'  # Synthetic; same 12-character shape as the app's ID.
    cases = {'unicode': '試験用 Mac', 'unicode-limit': 'あ' * 21 + '終'}
    packets['public_reference'] = {}
    for label, name in cases.items():
        reply.NAME = name
        payload, fields = reply.mac_reply(implicit_host=(label == 'unicode-limit'))
        row = reply.probe(reference, payload)
        found = row['found']
        if label == 'unicode-limit':
            explicit_payload, explicit_fields = reply.mac_reply()
            explicit = reply.probe(reference, explicit_payload)
            assert payload == explicit_payload and fields == explicit_fields
            assert found == explicit['found'] == explicit['listed']
        expected_name = name.encode('utf-8')[:63].decode('utf-8', errors='ignore')
        assert row['stored'] == 1 and row['report'] == row['serialize'] == 0
        assert found is not None and found == row['listed']
        assert found['name'] == fields['devicename'] == expected_name
        assert json.loads(found['deviceId']) == {'UDID': reply.ID}
        assert (found['deviceType'], found['mode'], found['businessType'], found['capabilities']) == (12, 10, 0, [256])
        assert found['reservedInfo']['wifiIpAddr'] == fields['wlanIp']
        assert found['reservedInfo']['extendServiceData'] == fields['extendServiceData']
        packets['public_reference'][label] = found
        if label == 'unicode':
            missing = {k: v for k, v in fields.items() if k != 'extendServiceData'}
            negative = reply.probe(reference, json.dumps(missing, ensure_ascii=False,
                                   separators=(',', ':')).encode() + b'\0')
            assert negative['stored'] == 1 and negative['report'] == negative['serialize'] == 0
            assert negative['found'] == negative['listed'] and negative['found'] is not None
            assert 'extendServiceData' not in negative['found']['reservedInfo']
            packets['public_reference']['missing-extension'] = negative['found']
print(json.dumps(packets, ensure_ascii=False))
