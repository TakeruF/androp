# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""OShare display metadata and passive Union advertisement classification.

Unknown formats remain unknown. These advertised fields are not authentication.
"""
import re


UNION_UUID = '00003331-0000-1000-8000-008123456789'
_SERVICE_UUID16 = re.compile(r'0000([0-9a-f]{4})-0000-1000-8000-00805f9b34fb', re.ASCII | re.IGNORECASE)


XIAOMI_BRANDS = frozenset(('Xiaomi', 'REDMI', 'POCO'))
_OSHARE_VENDOR_NAMES = {'oppo': 'OPPO', 'realme': 'realme', 'oneplus': 'OnePlus'}
_UNION_BRANDS = {10: 'OPPO', 11: 'realme', 42: 'OnePlus', 20: 'vivo', 21: 'iQOO',
                 22: 'JOVI', 140: 'HONOR'}
# MiShare 5.5.0 p068l1/a.i and .j. The first four phones have distinct
# domestic and international model codes despite sharing manufacturer 31.
# Match the pair, never a model range or an advertised display name.
_MI_PHONE_BRANDS = {
    (31, 4125): 'REDMI', (31, 3847): 'POCO',  # lmi
    (31, 4126): 'REDMI', (31, 3848): 'POCO',  # ares
    (31, 4128): 'REDMI', (31, 3849): 'POCO',  # chopin
    (31, 4130): 'REDMI', (31, 3850): 'POCO',  # alioth
    (30, 3841): 'POCO', (30, 3844): 'POCO',  # beryllium, gram
    (30, 3845): 'POCO', (30, 3846): 'POCO',  # shiva, surya
}


def oshare_vendor(value):
    """Canonicalize only a complete OEM spelling, never a display name or prefix."""
    if isinstance(value, str) and value.isascii():
        return _OSHARE_VENDOR_NAMES.get(value.lower())
    return None


def union_metadata(service_uuids, service_data):
    """Return (discovery category, optional display hint) for one observation."""
    if not any(isinstance(u, str) and u.lower() == UNION_UUID for u in service_uuids):
        return None, None
    primary = response = model = None
    roles = {int(m[1], 16) for s in service_uuids
             if isinstance(s, str) and (m := _SERVICE_UUID16.fullmatch(s))} & {0x3333, 0x8181, 0x8182}
    for key, data in service_data.items():
        match = _SERVICE_UUID16.fullmatch(key) if isinstance(key, str) else None
        if not match or not isinstance(data, bytes):
            continue
        short = int(match[1], 16)
        if short in roles or (roles and short == 0x3334):
            continue
        if len(data) == 6:
            if primary is not None:
                return 'partial', None
            primary = data
            manufacturer = short & 0xff
        elif len(data) == 27:
            if response is not None:
                return 'partial', None
            response = data
            # Mi Share encodes the model with reversed UUID bytes.
            model = int.from_bytes(short.to_bytes(2, 'big'), 'little')
    if primary is None or response is None or response[26] != 1:
        return 'partial', None
    # vivo, HONOR and others split one identifier across the two records.
    # Keep the stricter repeated-token check for Mi Share and CatShare.
    xiaomi = 30 <= manufacturer <= 39 and manufacturer != 32
    if (xiaomi or manufacturer == 255) and primary[:2] != response[8:10]:
        return 'partial', None
    if xiaomi:
        # 4132 (vermeer) and 65535 (unknown phone) span retail brands.
        brand = _MI_PHONE_BRANDS.get((manufacturer, model), 'Xiaomi')
        return 'xiaomi', brand
    return 'full', _UNION_BRANDS.get(manufacturer)


def classify_union_advertisement(service_uuids, service_data):
    return union_metadata(service_uuids, service_data)[0]


def oshare_brands(services, data):
    """Classify display hints independently of eligibility for transfer."""
    def uuid(short):
        return f'0000{short}-0000-1000-8000-00805f9b34fb'

    brands = set()
    if uuid('8181') in services:
        raw = data.get(uuid('8181'))
        if isinstance(raw, bytes) and 14 <= len(raw) <= 128 and raw.isascii():
            # The legacy 0x08 flag alone cannot separate OPPO and OnePlus.
            fields = parse_peer_metadata(raw.decode('ascii'))
            if fields.get('brand') == 'OPPO':
                brands.add('OnePlus')
    if uuid('6667') in services:
        radio, extra = data.get(uuid('6666')), data.get(uuid('6667'))
        if (isinstance(radio, bytes) and len(radio) == 24 and radio[0] == 17
                and isinstance(extra, bytes) and len(extra) == 20):
            # Only the flags byte matters. Do not read the name or account fields.
            flags = radio[23] & 0x1c
            if flags:
                # Multiple vendor bits invalidate any concurrent brand hint.
                brands.add({4: 'OPPO', 8: 'OnePlus', 16: 'realme'}.get(flags))
    return brands


def receiver_profile(identity, version, brand_bit):
    """Restrict new routes to the observed non-NFC receiver layouts."""
    if not isinstance(identity, str) or len(identity) > 128:
        return False
    match = re.fullmatch(r'([0-9a-fA-F]{12})-(?:r|sr)--[01]-([0-9]+)-([0-9]{1,3})', identity)
    if not match or match[1] == '0' * 12 or match[2] != version:
        return False
    flags = int(match[3])
    return flags & 0x19 == brand_bit | 1 and flags < 128 and flags & 0x60 != 0x60


def oneplus_receiver(raw, name):
    if not (isinstance(raw, bytes) and raw.isascii() and isinstance(name, bytes)
            and name.strip(b'\x00 ')):
        return None
    identity = raw.decode('ascii')
    if receiver_profile(identity, '11', 8):
        return identity
    return None


def parse_peer_metadata(identity):
    if not isinstance(identity, str) or len(identity) > 128:
        return {}
    fields = identity.split('-')
    if len(fields) != 6 or fields[1] not in ('r', 'sr'):
        return {}
    if fields[4] != '11' and not receiver_profile(identity, '8', 16):
        return {}
    if not fields[5].isascii() or not fields[5].isdecimal():
        return {}
    flags = int(fields[5])
    if not 0 <= flags <= 255:
        return {}
    # Bit meanings are specific to this format, not the other alliance formats.
    brand_bits = flags & 0x18
    brand = {0x08: 'OPPO', 0x10: 'realme'}.get(brand_bits)
    if brand is None:
        return {}
    return {'brand': brand, 'kind': 'tablet' if flags & 0x02 else 'phone'}


def peer_identifier(identity, fallback):
    """Keep one recipient when its Bluetooth address rotates within discovery.

    This is a self-reported identifier, not a trust or authorization decision.
    """
    if not isinstance(identity, str):
        return fallback
    if receiver_profile(identity, '8', 16):
        return 'mta8:' + identity[:12].lower()
    fields = identity.split('-')
    if len(fields) != 6 or fields[1] not in ('r', 'sr') or fields[4] != '11':
        return fallback
    identifier = fields[0].lower()
    if len(identifier) != 12 or any(c not in '0123456789abcdef' for c in identifier) or identifier == '0' * 12:
        return fallback
    return 'mta11:' + identifier
