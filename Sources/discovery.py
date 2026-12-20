# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""macOS live advertisement delivery for presence expiry (Bleak 3.0.2)."""
from collections import OrderedDict
import time

from CoreBluetooth import CBUUID, CBCentralManagerScanOptionAllowDuplicatesKey
from bleak.backends.corebluetooth.scanner import BleakScannerCoreBluetooth


def _nearby_signals(record):
    """One beta scan. Only fixed presence flags leave this callback.

    Collect timestamps per CoreBluetooth peripheral for at most eight seconds.
    Do not turn data from different radios into a single positive result.
    """
    from huawei_runtime import nearby_hash_shape, nearby_name, nearby_response, nearby_roles
    history = OrderedDict()

    def signals(peripheral, company, service, connectable):
        primary = response = hash20 = False
        for packet in (company, service):
            if roles := nearby_roles(packet):
                primary = True
                record('ble_nearby_adva')
                for role in roles:
                    record('ble_nearby_' + role)
                version = packet[1] >> 4
                record({4: 'ble_nearby_v4', 5: 'ble_nearby_v5', 9: 'ble_nearby_v9'}
                       .get(version, 'ble_nearby_other_version'))
                if packet[2] & 0x40:
                    record('ble_nearby_no_ble')
                if connectable is None:
                    record('ble_nearby_connect_unknown')
                else:
                    record('ble_nearby_connectable' if connectable else 'ble_nearby_nonconnectable')
            elif fields := nearby_response(packet):
                response = True
                record('ble_nearby_advb')
                if nearby_name(fields):
                    record('ble_nearby_name')
            elif nearby_hash_shape(packet):
                if packet[0] == 0x1e:
                    hash20 = True
                    record('ble_nearby_hash20')
                else:
                    record('ble_nearby_hash16')
        paired = primary and response
        if paired:
            record('ble_nearby_pair')
        if peripheral is None or not (primary or response or hash20):
            return
        now = time.monotonic()
        while history and now - next(iter(history.values()))[0] > 8:
            history.popitem(last=False)
        _, a, b, pair, extra = history.pop(peripheral, (float('-inf'),) * 5)
        if ((primary and not response and 0 <= now - b < 1)
                or (response and not primary and 0 <= now - a < 1)):
            record('ble_nearby_pair_split')
        if (paired and 0 <= now - extra <= 8) or (hash20 and 0 <= now - pair <= 8):
            record('ble_nearby_companion')
        # Repeated reports of just one fragment cannot refresh its counterpart.
        if paired:
            a = b = float('-inf')
        elif primary:
            a = now
        elif response:
            b = now
        history[peripheral] = (now, a, b, now if paired else pair, now if hash20 else extra)
        if len(history) > 64:
            history.popitem(last=False)
    return signals


def _nearby_layout(packet):
    """Describe a bounded Nearby packet without retaining or decoding field values.

    'complete' means the TLV boundaries are intact, not that this is a valid
    endpoint. Keep unfamiliar tags in wire order even when the normal parser
    rejects the packet. Never try to resynchronize inside an incomplete field.
    """
    from huawei_runtime import nearby_hash_shape
    if nearby_hash_shape(packet):
        return ('hash20' if len(packet) == 22 else 'hash16', len(packet), 'complete', (), None)
    if packet[0] == 0x0e:
        kind = 'adva'
        header = 11 if packet[9:11] == b'\0\1' else 9
    elif packet[0] == 0x0f:
        kind, header = 'advb', 1
    else:
        return ('other', len(packet), 'opaque', (), None)
    offset = header
    fields = []
    tags = set()
    layout = 'complete' if offset < len(packet) else 'truncated'
    while offset < len(packet):
        tag, size = divmod(packet[offset], 32)
        offset += 1
        if not size:
            layout = 'invalid'
            break
        if offset + size > len(packet):
            layout = 'truncated'
            break
        fields.append((tag, size))
        if (tag == 0 and size != 6) or (tag == 1 and size != 7):
            # Do not interpret the tail of a malformed fixed-width ID as
            # further field headers.
            layout = 'invalid'
            break
        if tag in tags:
            layout = 'invalid'
        tags.add(tag)
        offset += size
    return (kind, len(packet), layout, tuple(fields), header)


def _nearby_extended_v9(company, service):
    """Match one HwNearby 4.2 extended reply. Never report field values or promote a peer."""
    # FE35 carries a separate fixed-width record in the very same advertisement.
    # Bound NSData conversion by the two-byte company ID, 37 required bytes,
    # optional contact (8), two five-bit-length fields (32 each) and names (48).
    if (not service or len(service) != 12 or service[:4] != b'\x2f\x00\x00\x01'
            or company is None or not 39 <= len(company) <= 159
            or bytes(company[:3]) != b'\x7d\x02\x0e'):
        return False
    packet = bytes(company[2:])
    if (packet[1] >> 4 != 9 or not packet[2] & 2
            or not any(packet[i] & packet[i+2] & 1 for i in (3, 6))):
        return False
    _, _, layout, fields, header = _nearby_layout(packet)
    if layout != 'complete' or header != 9:
        return False
    sizes = dict(fields)
    return (sizes.get(0) == 6 and sizes.get(7) == 20
            and tuple(sizes) == tuple(tag for tag in (1, 0, 4, 5, 2, 3, 7) if tag in sizes)
            and sum(1 + size for tag, size in fields if tag in (2, 3)) <= 48)


def _nearby_shapes(record):
    """Report layouts only near a matching HwShare business header in this scan."""
    from huawei_runtime import nearby_roles
    history, recent = OrderedDict(), OrderedDict()

    def shapes(peripheral, company, service, has_service):
        packets = []
        primary = False
        for source, packet in (('027d', company), ('fe35', service)):
            if not packet or len(packet) > 31:
                continue
            if packet[0] == 0x0e:
                # Require both business bits in the same direction. With FE35,
                # keep malformed or unfamiliar TLVs for diagnosis. A company
                # code alone also covers unrelated Huawei products.
                if (len(packet) < 9 or not packet[1] >> 4
                        or not any(packet[i] & packet[i+2] & 1 for i in (3, 6))
                        or (not has_service and not nearby_roles(packet))):
                    continue
                primary = True
            layout = _nearby_layout(packet)
            if layout[0] != 'other' or has_service:
                packets.append((source, *layout))
        if not packets:
            return
        now = time.monotonic()
        while history and now - next(iter(history.values()))[0] > 8:
            history.popitem(last=False)
        _, anchor, pending = history.pop(peripheral, (now, float('-inf'), OrderedDict()))
        if primary:
            anchor = now
        # Match split notifications in either order. Never merge different
        # radios or let a fresh fragment extend an older fragment's deadline.
        while pending and now - next(iter(pending.values())) > 8:
            pending.popitem(last=False)
        if now - anchor <= 8:
            packets = list(pending) + packets
            pending.clear()
        else:
            for key in packets:
                pending[key] = now
                pending.move_to_end(key)
                if len(pending) > 4:
                    pending.popitem(last=False)
            packets = []
        if peripheral is not None:
            history[peripheral] = (now, anchor, pending)
            if len(history) > 64:
                history.popitem(last=False)

        # Deduplicate by layout across radios. At most 12 reports in any
        # minute, including on an indefinitely open picker.
        while recent and now - next(iter(recent.values())) >= 60:
            recent.popitem(last=False)
        for key in packets:
            if key in recent or len(recent) >= 12:
                continue
            recent[key] = now
            source, kind, length, layout, fields, header = key
            shape = dict(source=source, kind=kind, length=length, layout=layout,
                         fields=[dict(tag=tag, bytes=size) for tag, size in fields])
            if header is not None:
                shape['headerBytes'] = header
            record(shape)
    return shapes


def _nearby_callback(original, services, observe, record=None, shape=None):
    """Inspect only the two Nearby fields before Bleak applies its UUID filter."""
    from huawei_runtime import nearby_hash_shape, nearby_roles
    signals = _nearby_signals(record) if record is not None else None
    shapes = _nearby_shapes(shape) if shape is not None else None
    fe35 = CBUUID.UUIDWithString_('FE35')
    # Merge diagnostic evidence only by CBPeripheral. Never combine roles
    # across messages. Retain timestamps, not device IDs or hash values.
    pending = OrderedDict()

    def callback(peripheral, data, rssi):
        company = data.get('kCBAdvDataManufacturerData')
        has_company = company is not None and 2 <= len(company) <= 33 and bytes(company[:2]) == b'\x7d\x02'
        uuids = data.get('kCBAdvDataServiceUUIDs') or ()
        service = (data.get('kCBAdvDataServiceData') or {}).get(fe35)
        has_service = service is not None or fe35 in uuids
        listed = any(u in services for u in uuids)
        payload = bytes(company[2:]) if has_company else None
        if has_company or has_service:
            # Bound conversion of NSData for extended ads.
            value = None
            if service is not None:
                value = bytes(service) if len(service) <= 31 else b''
            if signals is not None:
                if _nearby_extended_v9(company, value):
                    record('ble_nearby_v9_extended')
                signals(peripheral, payload, value, data.get('kCBAdvDataIsConnectable'))
            if shapes is not None:
                shapes(peripheral, payload, value, has_service)
            if observe is None:
                return
            has_role = bool(nearby_roles(payload))
            adva = has_role or bool(nearby_roles(value))
            companion = nearby_hash_shape(payload) or nearby_hash_shape(value)
            split = False
            paired = adva and companion
            if peripheral is not None:
                now = time.monotonic()
                while pending and now - next(iter(pending.values()))[0] >= 1:
                    pending.popitem(last=False)
                # Each fact has its own timestamp, so repeating one
                # fragment cannot keep a previous match alive.
                _, company_at, service_at, adva_at, hash_at = pending.pop(
                    peripheral, (float('-inf'),) * 5)
                split = (has_role and not has_service and 0 <= now - service_at < 1
                         or has_service and not has_company and 0 <= now - company_at < 1)
                paired |= ((adva and 0 <= now - hash_at < 1)
                           or (companion and 0 <= now - adva_at < 1))
                if split or (has_company and has_service):
                    company_at = service_at = float('-inf')
                elif has_role:
                    company_at = now
                elif has_service:
                    service_at = now
                pending[peripheral] = (now, company_at, service_at,
                                       now if adva else adva_at, now if companion else hash_at)
                if len(pending) > 64:
                    pending.popitem(last=False)
            connectable = data.get('kCBAdvDataIsConnectable') if adva else None
            if not listed or split or paired or connectable is not None:
                observe(payload if not listed else None, service=value if not listed else None,
                        split=split, has_hash=paired, connectable=connectable)
        if listed and observe is not None:
            original(peripheral, data, rssi)
    return callback


def _vivo_callback(original, record):
    """Manufacturer-only frames do not pass Bleak's UUID filter. Picker only."""
    from vivo_apple import classify_vivo_apple_ble

    def callback(peripheral, data, rssi):
        company = data.get('kCBAdvDataManufacturerData')
        if company is not None and len(company) in (26, 40) and bytes(company[:2]) == b'\x37\x08':
            label = classify_vivo_apple_ble({2103: bytes(company[2:])})
            if label:
                record(label)
        original(peripheral, data, rssi)
    return callback


class LiveScannerCoreBluetooth(BleakScannerCoreBluetooth):
    def __init__(self, *args, nearby_callback=None, nearby_diagnostic=None, nearby_shape=None,
                 vivo_diagnostic=None, **kwargs):
        self._vivo_diagnostic = vivo_diagnostic
        self._nearby_callback = nearby_callback
        self._nearby_diagnostic = nearby_diagnostic
        self._nearby_shape = nearby_shape
        super().__init__(*args, **kwargs)

    async def start(self):
        await super().start()
        # Only the picker needs repeated advertisements for presence expiry.
        # Keep CoreBluetooth's coalescing in the passive receive observer.
        try:
            services = [CBUUID.UUIDWithString_(value) for value in self._service_uuids or ()] or None
            listen_only = self._nearby_callback is None and self._nearby_diagnostic is not None
            nearby = self._nearby_callback is not None or listen_only
            if nearby and services:
                callbacks = self._manager.callbacks
                callbacks[id(self)] = _nearby_callback(callbacks[id(self)], services, self._nearby_callback,
                                                       self._nearby_diagnostic, self._nearby_shape)
            vivo = self._vivo_diagnostic is not None and not listen_only
            if vivo:
                callbacks = self._manager.callbacks
                callbacks[id(self)] = _vivo_callback(callbacks[id(self)], self._vivo_diagnostic)
            self._manager.central_manager.scanForPeripheralsWithServices_options_(
                None if nearby or vivo else services,
                {CBCentralManagerScanOptionAllowDuplicatesKey: not listen_only})
        except BaseException:
            await super().stop()
            raise
