# SPDX-License-Identifier: GPL-3.0-only
"""Resolve the HwNearby 10/11 GATT profile on one already selected connection.

Only inspect Bleak's local service snapshot. Never scan, connect, subscribe,
read a value or send a packet. A match does not authenticate the device,
establish its OS version or prove that Huawei Share accepts a transfer.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic


class HuaweiGattError(ValueError):
    """Fixed diagnostic code only. Backend messages can contain peer identifiers."""


@dataclass(frozen=True, slots=True, repr=False)
class HuaweiGatt:
    """Connection-local references. Discard on disconnect, never serialize."""

    profile: ClassVar[str] = 'fe35'
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    capacity: int


def _matches(uuid, short):
    return isinstance(uuid, str) and uuid.lower() in (
        short, '0000' + short, '0000' + short + '-0000-1000-8000-00805f9b34fb',
    )


def _one(items, short, role):
    matches = [item for item in items if _matches(item.uuid, short)]
    if not matches:
        raise HuaweiGattError('missing_' + role)
    if len(matches) != 1:
        raise HuaweiGattError('duplicate_' + role)
    return matches[0]


def _valid_handle(value):
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 0xffff


def _resolve(client):
    if client.is_connected is not True:
        raise HuaweiGattError('disconnected')
    services = list(client.services)
    # HwNearby 10/11 ble/api/c and d$a: 046A/046C is the separate MagicLink
    # path. The SIG FE35 path has priority when both services are present.
    if (not any(_matches(s.uuid, 'fe35') for s in services)
            and any(_matches(s.uuid, '046a') for s in services)):
        raise HuaweiGattError('legacy_046a')
    service = _one(services, 'fe35', 'fe35')
    # 2A00 and 2A01 also occur in Generic Access (1800). Never resolve by
    # UUID globally. Synergy 2A02/2A03 cannot replace either characteristic.
    chars = list(service.characteristics)
    write = _one(chars, '2a00', 'write')
    notify = _one(chars, '2a01', 'notify')
    # ble/api/d$1:2410–2474 registers 0x0a and 0x30 respectively. Do not
    # downgrade to write-without-response or rely on indication alone.
    if set(write.properties) != {'read', 'write'}:
        raise HuaweiGattError('write_properties')
    if set(notify.properties) != {'notify', 'indicate'}:
        raise HuaweiGattError('notify_properties')
    cccd = _one(notify.descriptors, '2902', 'cccd')
    handles = (service.handle, write.handle, notify.handle, cccd.handle)
    if (not all(map(_valid_handle, handles)) or len(set(handles)) != len(handles)
            or any(not _matches(c.service_uuid, 'fe35') or c.service_handle != service.handle
                   for c in (write, notify))
            or not _matches(cccd.characteristic_uuid, '2a01')
            or cccd.characteristic_handle != notify.handle):
        raise HuaweiGattError('gatt_ownership')
    # d$c requests MTU 503. d schedules raw, consecutive slices of the CCMP
    # frame with a 20-byte default and MTU-3 after negotiation. No secondary
    # fragment header (10: d:404–435,1503; 11: d:224–228,729–760).
    mtu = client.mtu_size
    if type(mtu) is not int or not 23 <= mtu <= 517:
        raise HuaweiGattError('invalid_mtu')
    if client.is_connected is not True:
        raise HuaweiGattError('disconnected')
    return HuaweiGatt(write, notify, min(mtu, 503) - 3)


def resolve_huawei_gatt(client: BleakClient) -> HuaweiGatt:
    """Inspect one connected client. Raise HuaweiGattError for unsupported profiles."""
    try:
        return _resolve(client)
    except HuaweiGattError:
        raise
    except Exception:
        # Includes BleakError if the service snapshot became unavailable.
        raise HuaweiGattError('services_unavailable') from None
