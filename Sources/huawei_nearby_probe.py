# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in beta check of the native HwNearby entry point on one selected phone.

Only a fresh, unambiguous, named advertisement may be selected. The optional
opening uses an ephemeral local summary. No pairing, authentication attempts
after the greeting, file offers, system Wi-Fi changes, or raw packet logging.
"""
import asyncio
from collections import Counter
from dataclasses import dataclass
import secrets
import sys
import time
import unicodedata

from bleak import BleakClient, BleakScanner

from huawei_ccmp import FirstReply, CcmpError, opening_frame
from huawei_gatt import HuaweiGattError, resolve_huawei_gatt
from huawei_runtime import nearby_name, nearby_response, nearby_hash_shape, nearby_primary, nearby_roles
from union_probe import _fault

_FE35 = '0000fe35-0000-1000-8000-00805f9b34fb'
_OLD = '0000046a-0000-1000-8000-00805f9b34fb'
_LIMIT = 64
_CHOICE_LIFE = 30
_FRESH = 6
_SETTLE = 2
_REPLY_SECONDS = 5


def advertised_name(packet):
    # Nearby AdvB is not the GAP local name. Use BtName, never a contact
    # nickname, cached system name, address, account label or device ID.
    name = nearby_name(nearby_response(packet))
    return unicodedata.normalize('NFC', name) if name else None


@dataclass(repr=False)
class _Observation:
    device: object
    identity: tuple = ()
    name: str = ''
    primary_at: float = -float('inf')
    response_at: float = -float('inf')
    connectable: bool = False
    changed: bool = False
    roles: tuple = ()
    hash_at: float = -float('inf')
    pair_at: float = -float('inf')

    def has_companion(self, now):
        # AdvertiseParser joins the complete business/name report with
        # a hash report on the same peripheral in either order, within 8s.
        return (now - self.pair_at <= _FRESH and now - self.hash_at <= 8
                and abs(self.pair_at - self.hash_at) <= 8)

    def add(self, packet, connectable, now):
        if name := advertised_name(packet):
            if self.name and name != self.name:
                self.changed = True
            self.name, self.response_at = name, now
        if packet[0] == 0x1e and nearby_hash_shape(packet):
            self.hash_at = now
        if not (roles := nearby_roles(packet)):
            return
        # Compare summaries only within one scan of the same CoreBluetooth
        # peripheral. No ID is exported or reused to select another device.
        key = (packet[1], nearby_primary(packet)[0], packet[2] & 0x40, roles)
        if self.identity and key != self.identity:
            self.changed = True
        self.identity = key
        self.primary_at = now
        self.roles = roles
        # The phone may explicitly forbid a GATT connection even when
        # CoreBluetooth reports a connectable physical advertisement.
        self.connectable = connectable and not (packet[2] & 0x40)

    def reason(self, now):
        if self.changed:
            return 'nearby_changed'
        if not self.roles:
            return 'nearby_incomplete'
        if not self.name or abs(self.primary_at - self.response_at) >= 1:
            return 'nearby_no_name'
        if not self.connectable:
            return 'nearby_not_connectable'
        if now - min(self.primary_at, self.response_at) > _FRESH:
            return 'nearby_expired'
        return None


def _label(name):
    return unicodedata.normalize('NFKC', name).casefold()


async def _connect(client):
    # On CoreBluetooth, disconnect() is a no-op while a connection is pending.
    # Let Bleak's own 10s timer cancel the OS request, even if the sheet closes.
    # Bound service discovery as well. A late connection goes to disconnect,
    # never to discovery of a profile, a subscription or a write.
    async def connect():
        async with asyncio.timeout(13):
            await client.connect()

    task = asyncio.create_task(connect())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise


async def _cleanup(details, action, *args):
    try:
        async with asyncio.timeout(3):
            await action(*args)
    except Exception as exc:
        # A peripheral may have disconnected first. Preserve the original
        # reason and never propagate or serialize BLE backend error messages.
        details['cleanup'] = _fault(exc)


class NearbyProbe:
    def __init__(self):
        self.clear()

    def clear(self):
        self._session = object()
        self._choices = {}
        self._expiry = 0
        self.details = {}
        self.empty_reason = 'nearby_none'

    async def scan(self, seconds=20):
        self.clear()
        session = self._session
        seen = {}
        scanning = True
        complete_sender = asyncio.Event()
        details = self.details
        details.update(brand='Huawei', callbacks=0, adva=0, advb=0, paired=0, hashShape=0,
                       sender=0, receiver=0, connectable=0, candidates=0)
        def count(key):
            details[key] = min(65535, details[key] + 1)

        def observe(device, ad):
            if not scanning or session is not self._session or len(seen) > _LIMIT:
                return
            count('callbacks')
            packets = (ad.manufacturer_data.get(0x027d), ad.service_data.get(_FE35))
            parts = [p for p in packets if isinstance(p, bytes) and 0 < len(p) <= 31
                     and p[0] in (14, 15, 30, 31)]
            if not parts:
                return
            # Public CoreBluetooth flag delivered by Bleak in platform_data.
            platform = ad.platform_data
            can_connect = bool(len(platform) >= 2 and platform[1].get('kCBAdvDataIsConnectable'))
            key = device.address
            if not isinstance(key, str) or not key:
                return
            row = seen.setdefault(key, _Observation(device))
            now = time.monotonic()
            for packet in parts:
                row.add(packet, can_connect, now)
                if roles := nearby_roles(packet):
                    count('adva')
                    if row.connectable:
                        count('connectable')
                    for role in roles:
                        count(role)
                elif advertised_name(packet):
                    count('advb')
                elif nearby_hash_shape(packet):
                    count('hashShape')
            if any(nearby_roles(p) for p in parts) and any(advertised_name(p) for p in parts):
                count('paired')
                row.pair_at = now
            # Do not let a short burst expire while waiting out the entire
            # scan. A receiver alone must not end a search for the send panel.
            if ('sender' in row.roles and not row.reason(now) and row.has_companion(now)
                    and (row.identity[0] >> 4) in (4, 5)):
                complete_sender.set()

        options = {}
        if sys.platform == 'darwin':
            from discovery import LiveScannerCoreBluetooth
            options['backend'] = LiveScannerCoreBluetooth
        try:
            # FE35 service data and manufacturer-only reports may be absent
            # from the service UUID list. The opt-in window is bounded.
            async with BleakScanner(detection_callback=observe, service_uuids=None, **options):
                if seconds > 0:
                    try:
                        async with asyncio.timeout(seconds):
                            await complete_sender.wait()
                            # Collect near-simultaneous and conflicting reports
                            # before freezing the candidate list. Recheck below.
                            await asyncio.sleep(_SETTLE)
                    except TimeoutError:
                        pass
        except Exception as exc:
            details['fault'] = _fault(exc)
            self.empty_reason = {'off': 'union_bluetooth_off', 'denied': 'union_bluetooth_denied'}.get(
                details['fault'], 'nearby_scan_failed')
            return []
        finally:
            scanning = False
        if session is not self._session:
            return []
        if len(seen) > _LIMIT:
            self.empty_reason = 'nearby_overflow'
            return []
        now = time.monotonic()
        names = Counter(_label(row.name) for row in seen.values() if row.name and row.roles)
        reasons = set()
        choices = []
        for row in seen.values():
            if reason := row.reason(now):
                reasons.add(reason)
                continue
            if names[_label(row.name)] != 1:
                reasons.add('nearby_duplicate')
                continue
            token = secrets.token_hex(16)
            companion = row.has_companion(now)
            self._choices[token] = (row, companion, now - row.pair_at <= _FRESH)
            opening = companion and (row.identity[0] >> 4) in (4, 5)
            choices.append({'id': token, 'brand': 'Huawei', 'name': row.name,
                            'opening': 'yes' if opening else 'no'})
            if len(choices) == 20:
                break
        self._expiry = now + _CHOICE_LIFE
        details['candidates'] = len(choices)
        for code in ('nearby_duplicate', 'nearby_changed', 'nearby_expired', 'nearby_not_connectable',
                     'nearby_no_name', 'nearby_incomplete'):
            if code in reasons:
                self.empty_reason = code
                break
        return choices

    async def check(self, token, stage, *, opening=False):
        choice = self._choices.get(token) if type(token) is str else None
        self._choices.clear()
        session, details = self._session, self.details
        if not choice or time.monotonic() >= self._expiry or type(opening) is not bool:
            return 'nearby_expired'
        row, companion, together = choice
        version = row.identity[0] >> 4
        details.update(mode='opening' if opening else 'check',
                       advVersion=str(version) if version in (3, 4, 5) else 'other',
                       role='both' if len(row.roles) == 2 else row.roles[0],
                       pair='together' if together else 'split',
                       companion='seen' if companion else 'unseen')
        if opening and version not in (4, 5):
            return 'nearby_other_version'
        if opening and not companion:
            return 'nearby_incomplete'
        stage('nearby_connecting')
        outcome = 'nearby_connect_failed'
        try:
            client = BleakClient(row.device, services=[_FE35, _OLD], timeout=10)
            try:
                async with asyncio.timeout(21):
                    await _connect(client)
                    if session is not self._session:
                        return 'nearby_expired'
                    stage('nearby_profile')
                    profile = resolve_huawei_gatt(client)
                    details['gatt'] = profile.profile
                    details['capacity'] = profile.capacity
                    outcome = 'nearby_profile_ready'
                    if opening:
                        outcome = await self._opening(client, profile, stage, session)
            finally:
                await _cleanup(details, client.disconnect)
        except HuaweiGattError as exc:
            details['gatt'] = str(exc)
            return 'nearby_profile_mismatch'
        except Exception as exc:
            details['fault'] = _fault(exc)
            return 'nearby_timeout' if isinstance(exc, TimeoutError) else 'nearby_connect_failed'
        return outcome if self._session is session else 'nearby_expired'

    async def _opening(self, client, profile, stage, session):
        # Start no session and retain no peer materials. Only a valid mode 1
        # envelope after the last write can establish that a reply arrived.
        reply = asyncio.get_running_loop().create_future()
        details = self.details
        parser = FirstReply()
        sent_last = False
        notified = False
        received = False
        def on_reply(characteristic, chunk):
            nonlocal received
            if reply.done() or session is not self._session:
                return
            if not sent_last or characteristic.handle != profile.notify.handle:
                reply.set_result('nearby_unexpected')
                return
            received = True
            try:
                if parser.feed(chunk):
                    reply.set_result('nearby_mode_one')
            except CcmpError:
                reply.set_result('nearby_unexpected')
        try:
            stage('nearby_subscribing')
            await client.start_notify(profile.notify, on_reply)
            notified = True
            if session is not self._session:
                return 'nearby_expired'
            if reply.done():
                return reply.result()
            stage('nearby_opening')
            packet = opening_frame(secrets.token_hex(6).upper().encode('ascii'))
            for start in range(0, len(packet), profile.capacity):
                if session is not self._session or not client.is_connected:
                    return 'nearby_expired'
                if reply.done():
                    return reply.result()
                part = packet[start:start+profile.capacity]
                sent_last = start + len(part) == len(packet)
                await client.write_gatt_char(profile.write, part, response=True)
            stage('nearby_waiting')
            try:
                return await asyncio.wait_for(reply, _REPLY_SECONDS)
            except TimeoutError:
                if not client.is_connected:
                    return 'trial_disconnected'
                return 'nearby_partial' if received else 'nearby_no_reply'
        finally:
            reply.cancel()
            parser.finish()
            if notified and client.is_connected:
                await _cleanup(details, client.stop_notify, profile.notify)
