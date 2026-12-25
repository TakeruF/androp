# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in BLE telemetry. Optional local identity fields are kept separate from exportable metrics."""
import json
import time
import uuid
from peer_metadata import parse_peer_metadata


from wire_trace import WireTrace


class BLETrace(WireTrace):
    def __init__(self, emit):
        self.emit = emit
        self.session = None
        self.devices = {}

    def start(self, session, local=False, raw=False):
        self.raw = bool(session and local and raw)
        self.local = local
        self.session = session
        self.devices.clear()
        self.deadline = time.monotonic() + 600

    def record(self, action, device=None, *, characteristic=None, data=None, ad=None):
        if not self.session:
            return
        try:
            now = time.monotonic()
            if now >= self.deadline:
                self.start(None)
                return
            fields = {}
            if device is not None:
                address = device.address
                if address not in self.devices:
                    if len(self.devices) >= 128:
                        return
                    self.devices[address] = (len(self.devices) + 1, -1)
                number, last = self.devices[address]
                fields['peer'] = number
                if self.local:
                    try:
                        fields['local_uuid'] = str(uuid.UUID(str(address)))
                    except ValueError:
                        pass
                    if getattr(device, 'name', None):
                        fields['local_name'] = device.name[:80]
            if ad is not None:
                if now - last < 1:
                    return
                self.devices[address] = (number, now)
                fields['size'] = len(ad.service_data[characteristic])
                if isinstance(getattr(ad, 'rssi', None), int):
                    fields['rssi'] = ad.rssi
                identity = ad.service_data[characteristic].decode(errors='replace')
                if self.local:
                    name = ad.service_data.get('00003334' + characteristic[8:], b'').decode(errors='replace').strip('\0')
                    fields['local_name'] = (name or getattr(ad, 'local_name', None) or '')[:80]
                fields.update(parse_peer_metadata(identity))
                if 'kind' in fields:
                    fields['flags'] = int(identity.rsplit('-', 1)[1])
                characteristic = '3333'
                if self.raw:
                    self.detail('ADV', peer=number, serviceData={k: bytes(v).hex() for k,v in ad.service_data.items()
                                if k.startswith(('00003333-', '00003334-'))})
            if characteristic:
                fields['uuid'] = characteristic
            if data is not None:
                self.packet('GATT', action, data, characteristic=characteristic, peer=fields.get('peer'))
                fields['size'] = len(data)
                if data in (b'3', b'cancel', b'ready'):
                    fields['control'] = data.decode('ascii')
                elif data.startswith(b'{') and len(data) <= 65536:
                    try:
                        obj = json.loads(data)
                    except (ValueError, RecursionError):
                        obj = {}
                    if isinstance(obj, dict):
                        fields['keys'] = sorted(obj.keys() & {
                            'pv', 'state', 'version', 'isFast', 'wlan', 'wlan_accept', 'type', 'number'
                        })
            self.emit('ble_trace', session=self.session, action=action, **fields)
        except Exception:
            # Observing a malformed advertisement must never interrupt discovery or a transfer.
            return
