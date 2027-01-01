# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Normal picker handoff for nearby Union devices.

Advertisements identify a live radio selection, not a trusted device. The
only file route here is a separate compatible LAN service on that very
connection. A 9954 reply alone never authorizes a 9953 write.
"""
import asyncio
from collections import Counter
from dataclasses import dataclass
import secrets
import time
import zipfile

from peer_metadata import UNION_UUID, XIAOMI_BRANDS
from union_probe import _SUPPORTED, _label, _observation, _resolve, _status, _uuid


_OTHER_SERVICES = {_uuid(code) for code in ('3333', '8181', '8182', '6667', 'fe35')}
_LIMIT = 128


@dataclass(repr=False)
class _Candidate:
    device: object
    brand: str
    name: str
    token: bytes
    records: dict
    last: float
    selection: str = ''

    @property
    def label(self):
        return self.brand, _label(self.name)

    @property
    def session(self):
        family = 'Xiaomi' if self.brand in XIAOMI_BRANDS else 'HONOR' if self.brand == 'HONOR' else 'vivo'
        return family, self.token

    @property
    def kind(self):
        # Only called on a verified 6+27 pair. MiShare puts its model
        # low byte first. Its 0x04 flag is turbo mode, not a tablet bit.
        keys = {len(value): int(key[4:8], 16) for key, value in self.records.items()}
        if self.brand in XIAOMI_BRANDS:
            model = int.from_bytes(keys[27].to_bytes(2, 'big'), 'little')
            manufacturer = keys[6] & 0xff
            if ((manufacturer == 33 and 16384 <= model <= 16387)
                    or (manufacturer == 30 and 16388 <= model <= 16392)):
                return 'tablet'
        elif self.brand == 'HONOR':
            if keys[27] == 0x0500:  # MTAShareAdvertiser.a0. 0400 denotes TV.
                return 'tablet'
        elif self.brand in ('vivo', 'iQOO', 'JOVI') and keys[6] & 0x0400:
            return 'tablet'
        return 'unknown'


class UnionCandidates:
    """A bounded, picker-local table. Only random handles cross the UI boundary."""

    def __init__(self, ttl):
        self.ttl = ttl
        self.clear()

    def clear(self):
        self._active = {}
        self._blocked = {}
        self._overflow_until = 0

    def _prune(self, now):
        for address, row in list(self._active.items()):
            if now - row.last >= self.ttl or _address(row.device) != address:
                del self._active[address]
        for address, until in list(self._blocked.items()):
            if now >= until:
                del self._blocked[address]

    def observe(self, device, ad):
        address = _address(device)
        if not address:
            return
        now = time.monotonic()
        if now < self._overflow_until:
            return
        self._prune(now)
        if address in self._blocked:
            return
        services = getattr(ad, 'service_uuids', ()) or ()
        data = getattr(ad, 'service_data', {}) or {}
        uuids = {key.lower() for key in services if isinstance(key, str)}
        keys = {key.lower() for key in data if isinstance(key, str)}
        old = self._active.get(address)
        if UNION_UUID not in uuids:
            # Other advertisements need not repeat 3331. A second sharing
            # profile on this endpoint, however, supersedes the former row.
            if old and _OTHER_SERVICES.intersection(uuids | keys):
                self._block(address, now)
            return
        if not isinstance(data, dict) or len(data) > 2 or len(services) != 1:
            if old:
                self._block(address, now)
            return
        records = {key.lower(): value for key, value in data.items()
                   if isinstance(key, str) and isinstance(value, bytes)}
        if len(records) != len(data):
            if old:
                self._block(address, now)
            return
        if old and any(old.records.get(key) != value for key, value in records.items()):
            self._block(address, now)
            return
        if len(records) != 2:
            # Never join fragments or extend a deadline with a partial report.
            return
        candidate, _ = _observation(ad, sender=True)
        if not candidate:
            if old:
                self._block(address, now)
            return
        if old:
            old.device, old.last = device, now
            return
        if len(self._active) + len(self._blocked) >= _LIMIT:
            # No way to establish uniqueness if a radio had to be omitted.
            self.clear()
            self._overflow_until = now + self.ttl
            return
        row = _Candidate(device, *candidate, records, now)
        self._active[address] = row
        # Invalidate an already rendered row immediately, even if the
        # duplicate disappears before the UI next asks for the list.
        for other in self._active.values():
            if other.label == row.label or other.session == row.session:
                other.selection = ''

    def _block(self, address, now):
        del self._active[address]
        self._blocked[address] = now + self.ttl

    def _visible(self):
        self._prune(time.monotonic())
        rows = self._active.values()
        labels = Counter(row.label for row in rows)
        sessions = Counter(row.session for row in rows)
        return [row for row in rows if labels[row.label] == sessions[row.session] == 1]

    def rows(self):
        result = []
        for row in self._visible():
            if not row.selection:
                row.selection = 'union:' + secrets.token_hex(16)
            result.append(dict(id=row.selection, name=row.name, brand=row.brand, kind=row.kind))
        return result

    def _lookup(self, peer_id):
        if isinstance(peer_id, str) and peer_id.startswith('union:'):
            for row in self._visible():
                if row.selection == peer_id:
                    return row
        return None

    def select(self, peer_id):
        row = self._lookup(peer_id)
        return (row.device, row.brand, row.name) if row else None

    def kind(self, peer_id):
        row = self._lookup(peer_id)
        return row.kind if row else 'unknown'


def _address(device):
    address = getattr(device, 'address', None)
    return address.casefold() if isinstance(address, str) and address.strip() else None


def archive_offer(brand, archive):
    """Build optional vendor fields from the actual ZIP, never restat sources."""
    if brand == 'HONOR':
        from honor_mta_formats import offer_fields
    elif brand in ('vivo', 'iQOO', 'JOVI'):
        from vivo_pc_formats import offer_fields
    else:
        return {}
    with zipfile.ZipFile(archive) as snapshot:
        return offer_fields([(item.filename, item.file_size) for item in snapshot.infolist()])


async def require_lan(client, brand, trace):
    """Check services on the sender's current connection, never reconnect.

    A phone may advertise Union and expose a separate LAN receiver. Prefer
    that verified characteristic layout and leave 9954 alone in this case:
    reading 9954 can start the phone's short Wi-Fi Direct join timer.
    """
    from engine import TransferError, receiver_characteristics, t

    def incompatible():
        return TransferError(t('This device does not offer a compatible sharing service.',
                               '此设备未提供兼容的互传服务。'), failure_kind='protocol')

    if brand not in _SUPPORTED:
        trace('service_9955', 'unsupported')
        raise incompatible()
    services = list(client.services)
    details = {}
    result, characteristic = _resolve(services, True, details)
    if result == 'union_ambiguous':
        trace('service_9999' if details['service9999'] == 'multiple' else 'service_9955', 'ambiguous')
        raise incompatible()
    if result == 'lan':
        if not receiver_characteristics(services, trace):
            trace('service_9999', 'unsupported')
            raise incompatible()
        trace('service_9999', 'ok')
        return
    if result != 'union_reading':
        trace('service_9955', 'missing' if result == 'union_service_missing' else 'unsupported')
        raise incompatible()
    if brand not in ('vivo', 'iQOO', 'JOVI'):
        # Only the vivo family uses 9954 for additional sender diagnostics.
        # HONOR starts a five-second P2P wait on an idle read. Neither a
        # nearby HONOR reply nor a Lyra announcement identifies this radio.
        trace('service_9955', 'direct_only')
        raise TransferError(t('This Bluetooth device has no compatible LAN receiver. '
                              'anDrop kept the current Wi-Fi connection.',
                              '此蓝牙设备未提供兼容的局域网接收服务。anDrop 已保持当前 Wi-Fi 连接。'),
                            failure_kind='protocol')
    trace('service_9955', 'ok')
    trace('read_9954', 'start')
    # VivoShare 5 may wait five seconds for Wi-Fi Direct initialization
    # before constructing 9954. Leave room for GATT reads after that wait.
    try:
        raw = await asyncio.wait_for(client.read_gatt_char(characteristic), timeout=8)
    except TimeoutError:
        trace('read_9954', 'timeout')
        raise
    except Exception as error:
        trace('read_9954', 'failed', error=error)
        raise
    status = _status(raw, brand, details, sender=True)
    if status == 'union_busy':
        trace('read_9954', 'busy')
        raise TransferError(t('The other device is busy. Please try again shortly.',
                              '对方设备正忙，请稍后重试。'), failure_kind='busy')
    if status in ('union_ready', 'union_legacy'):
        trace('read_9954', 'missing' if status == 'union_legacy' else 'ok')
        trace('read_9954', 'direct_only')
        raise TransferError(t('The device responded to Bluetooth but offers no compatible LAN service. '
                              'anDrop cannot start this Wi-Fi Direct transfer.',
                              '设备已响应蓝牙连接，但未提供兼容的局域网服务。anDrop 暂时无法发起此 Wi-Fi 直连传输。'),
                            failure_kind='protocol')
    if 'catShare' in details.get('fields', ()):
        trace('read_9954', 'catshare')
    elif details.get('status') == 'key':
        trace('read_9954', 'bad_key')
    else:
        trace('read_9954', 'unsupported' if status == 'union_unsupported' else 'invalid')
    raise incompatible()
