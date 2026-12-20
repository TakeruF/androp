# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Passive VivoShare iOS service diagnostics for one BLE observation.

See scripts/research/vivo-apple-vdfs.md. This is a switch on an Android
advertisement. It gives no identity, reachable endpoint or permission to send.
"""

from collections.abc import Mapping


def classify_vivo_apple_ble(manufacturer):
    """Return a fixed label or None. Never combine separate scan callbacks."""
    if not isinstance(manufacturer, Mapping):
        return None
    data = manufacturer.get(2103)
    # ConnBase 3.0.8.0 and 3.1.1.1 use a 24-byte primary plus a 14-byte response
    # under the same company ID. Some stacks concatenate the two records.
    if not isinstance(data, (bytes, bytearray)) or len(data) not in (24, 38):
        return None
    if data[0] != 0x85 or data[1] & 0x0e or data[10] > 16:
        return None
    # X300 Pro ConnBase 3111 adds a shake flag (bit 3). Its transmitter
    # sets the transfer-scene flag (bit 4) only inside that branch.
    # Neither flag indicates the share switch or permission to send.
    if data[17] & 0xf8 or (data[23] & 0xf8) not in (0, 0x08, 0x18):
        return None
    # Service bitmap begins at byte 8. The IOS share service is bit 10.
    # Its session can remain advertised even when the switch is off.
    if not data[9] & 0x04:
        return None
    if any(data[i] not in b'0123456789abcdefABCDEF' for i in range(2, 8)):
        return None
    return 'ble_vivo_apple_on' if data[23] & 1 else 'ble_vivo_apple_off'
