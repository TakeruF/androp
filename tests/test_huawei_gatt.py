# SPDX-License-Identifier: GPL-3.0-only
"""In-memory service snapshots only. No Bluetooth manager or radio I/O."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.descriptor import BleakGATTDescriptor
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from bleak.uuids import normalize_uuid_str

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from honor_ble import Frame, encode_field
from huawei_gatt import HuaweiGattError, resolve_huawei_gatt


def profile():
    write = SimpleNamespace(uuid='2A00', properties=['read', 'write'], handle=12,
                            service_uuid='fe35', service_handle=10, descriptors=[])
    cccd = SimpleNamespace(uuid='2902', handle=15, characteristic_uuid='2A01',
                           characteristic_handle=14)
    notify = SimpleNamespace(uuid='2A01', properties=['notify', 'indicate'], handle=14,
                             service_uuid='FE35', service_handle=10, descriptors=[cccd])
    return SimpleNamespace(uuid='FE35', handle=10, characteristics=[write, notify])


def connected(*services):
    return SimpleNamespace(is_connected=True, services=services, mtu_size=23)


class HuaweiGattTests(unittest.TestCase):
    def reject(self, client, code):
        with self.assertRaises(HuaweiGattError) as caught:
            resolve_huawei_gatt(client)
        self.assertEqual(str(caught.exception), code)

    def test_real_bleak_collection_scoped_to_selected_service(self):
        db = BleakGATTServiceCollection()

        def service(handle, uuid):
            svc = BleakGATTService(None, handle, normalize_uuid_str(uuid))
            db.add_service(svc)
            return svc

        def char(svc, handle, uuid, *properties):
            c = BleakGATTCharacteristic(None, handle, normalize_uuid_str(uuid),
                                         list(properties), lambda: 20, svc)
            db.add_characteristic(c)
            return c

        gap = service(1, '1800')
        char(gap, 3, '2a00', 'read')
        char(gap, 5, '2a01', 'read')
        char(service(6, '046a'), 8, '046c', 'read', 'write')
        fe35 = service(10, 'fe35')
        write = char(fe35, 12, '2a00', 'read', 'write')
        notify = char(fe35, 14, '2a01', 'notify', 'indicate')
        db.add_descriptor(BleakGATTDescriptor(None, 15, normalize_uuid_str('2902'), notify))
        char(fe35, 17, '2a02', 'read', 'write')
        char(fe35, 19, '2a03', 'notify', 'indicate')
        client = SimpleNamespace(is_connected=True, services=db, mtu_size=185)
        result = resolve_huawei_gatt(client)
        self.assertEqual(result.profile, 'fe35')
        self.assertIs(result.write, write)
        self.assertIs(result.notify, notify)
        self.assertEqual(result.capacity, 182)

    def test_no_io_and_no_peer_metadata_in_representation(self):
        svc = profile()
        svc.characteristics[0].name = 'private-device'
        client = connected(svc)
        client.read_gatt_char = client.write_gatt_char = client.start_notify = Mock()
        result = resolve_huawei_gatt(client)
        client.start_notify.assert_not_called()
        self.assertNotIn('private-device', repr(result))

    def test_magiclink_only_or_missing_service(self):
        old = SimpleNamespace(uuid='046A', characteristics=[SimpleNamespace(uuid='046C')])
        self.reject(connected(old), 'legacy_046a')
        self.reject(connected(), 'missing_fe35')
        self.reject(connected(SimpleNamespace(uuid='0000fe35-dead-beef-8000-00805f9b34fb')),
                    'missing_fe35')
        self.reject(connected(profile(), profile()), 'duplicate_fe35')

    def test_do_not_combine_services_or_use_synergy(self):
        other = profile()
        other.uuid = '1800'
        for index, role, synergy in ((0, 'write', '2a02'), (1, 'notify', '2a03')):
            svc = profile()
            svc.characteristics[index].uuid = synergy
            self.reject(connected(svc, other), 'missing_' + role)
            svc = profile()
            svc.characteristics.append(svc.characteristics[index])
            self.reject(connected(svc), 'duplicate_' + role)

    def test_no_property_fallbacks(self):
        for index, props in ((0, ['read']), (0, ['write']), (0, ['read', 'write-without-response']),
                             (1, ['notify']), (1, ['indicate']), (1, ['read', 'write'])):
            svc = profile()
            svc.characteristics[index].properties = props
            self.reject(connected(svc), 'notify_properties' if index else 'write_properties')

    def test_descriptor_must_belong_to_notification(self):
        svc = profile()
        write, notify = svc.characteristics
        write.descriptors = notify.descriptors
        notify.descriptors = []
        self.reject(connected(svc), 'missing_cccd')
        notify.descriptors = write.descriptors * 2
        self.reject(connected(svc), 'duplicate_cccd')
        svc = profile()
        svc.characteristics[1].descriptors[0].characteristic_handle = 12
        self.reject(connected(svc), 'gatt_ownership')

    def test_handles_and_ownership(self):
        for field, value in (('handle', 14), ('handle', False), ('handle', 0),
                             ('service_handle', 9), ('service_uuid', '1800')):
            svc = profile()
            setattr(svc.characteristics[0], field, value)
            self.reject(connected(svc), 'gatt_ownership')

    def test_only_connected_snapshots_and_sanitized_errors(self):
        self.reject(SimpleNamespace(is_connected=False), 'disconnected')

        class Disappeared:
            is_connected = True

            @property
            def services(self):
                raise RuntimeError('private-peer-address')

        class Stale:
            is_connected = True
            services = [profile()]

            @property
            def mtu_size(self):
                self.is_connected = False
                return 23

        self.reject(Disappeared(), 'services_unavailable')
        self.reject(Stale(), 'disconnected')

    def test_mtu_and_raw_ccmp_slices(self):
        client = connected(profile())
        # channel/d/h: tags 1, 3, 5. Neither the initial 27-byte frame nor
        # a continuation slice acquires an extra transport header.
        frame = Frame(0, encode_field(1, b'\x04') + encode_field(3, b'001122334455')
                      + encode_field(5, b'\x02'))
        self.assertEqual(len(frame.encode()), 27)
        for mtu, capacity in ((23, 20), (30, 27), (185, 182), (503, 500), (517, 500)):
            client.mtu_size = mtu
            resolved = resolve_huawei_gatt(client)
            self.assertEqual(resolved.capacity, capacity)
            chunks = list(frame.fragments(resolved.capacity))
            self.assertEqual([len(chunk) for chunk in chunks], [20, 7] if mtu == 23 else [27])
            self.assertEqual(b''.join(chunks), frame.encode())
        for bad in (None, 0, 22, 518, 23.0, True, '503'):
            client.mtu_size = bad
            self.reject(client, 'invalid_mtu')
