# SPDX-License-Identifier: GPL-3.0-only
"""Generate three datagrams in memory using the shipping Python encoder."""
import json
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
print(json.dumps(packets, ensure_ascii=False))
