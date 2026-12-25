# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

import sys, unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from peer_metadata import UNION_UUID, classify_union_advertisement, union_metadata, parse_peer_metadata, peer_identifier
from engine import Engine, bu

class PeerMetadataTests(unittest.TestCase):
    def test_brand_hints_require_explicit_codes_and_paired_xiaomi_model(self):
        primary = b'AB1298'
        response = bytes(8) + b'AB' + b'POCO iQOO'.ljust(16, b'\0') + b'\x01'
        for code, key, expected in [
            (10, '0000', 'OPPO'), (11, '0000', 'realme'), (42, '0000', 'OnePlus'),
            (20, '0000', 'vivo'), (21, '0000', 'iQOO'), (22, '0000', 'JOVI'),
            (140, '0000', 'HONOR'), (23, '0000', None), (32, '2210', None),
            (31, '2210', 'REDMI'), (31, '0A0F', 'POCO'), (30, '2210', 'Xiaomi'),
            (31, '1022', 'Xiaomi'), (30, '2410', 'Xiaomi'), (30, 'FFFF', 'Xiaomi'),
        ]:
            data = {bu(f'03{code:02x}'):primary, bu(key):response}
            self.assertEqual(union_metadata([UNION_UUID], data)[1], expected, (code,key))
            self.assertIsNone(union_metadata([], data)[1])
        for other in [bytes(27), response[:-1] + b'\x02', response.replace(b'AB', b'ZZ')]:
            self.assertEqual(union_metadata([UNION_UUID], {bu('011f'):primary, bu('2210'):other}), ('partial',None))

    def test_union_brand_is_low_byte_and_never_inferred_from_name(self):
        self.assertEqual(UNION_UUID, '00003331-0000-1000-8000-008123456789')
        token = b'\x12\xab'
        response = bytes(8) + token + b'Xiaomi K90'.ljust(16,b'\0') + b'\x01'
        for code in [29, 30, 31, 32, 33, 39, 40, 255]:
            data = {bu(f'1b{code:02x}').upper():token+bytes(4), bu('ffff'):response}
            expected = 'xiaomi' if code in (30,31,33,39) else 'full'
            self.assertEqual(classify_union_advertisement([UNION_UUID.upper()],data),expected,code)
            self.assertIsNone(classify_union_advertisement([bu('3331')],data))

    def test_split_union_records_are_complete_without_a_repeated_token(self):
        primary = b'AB1298'
        response = b'01234567CD' + b'anDropLab'.ljust(16, b'\0') + b'\x01'
        for code, key in [('0314','0000'), ('0315','0000'), ('038c','0000'),
                          ('0332','0100'), ('0342','0034'), ('0164','0703')]:
            data = {bu(code):primary, bu(key):response}
            self.assertEqual(classify_union_advertisement([UNION_UUID],data),'full')
            self.assertIsNone(classify_union_advertisement([],data))
            data[bu(key)] = response[:-1] + b'\x02'
            self.assertEqual(classify_union_advertisement([UNION_UUID],data),'partial')
        for code in ['011e', '0127', '01ff']:
            data = {bu(code):primary, bu('ffff'):response}
            self.assertEqual(classify_union_advertisement([UNION_UUID],data),'partial')

    def test_union_requires_a_single_matching_pair_and_known_revision(self):
        primary = b'\x12\xab' + bytes(4)
        response = bytes(8) + primary[:2] + bytes(16) + b'\x01'
        complete = {bu('011e'):primary, bu('0120'):response}
        self.assertEqual(classify_union_advertisement([UNION_UUID],complete),'xiaomi')
        for data in [{}, {bu('011e'):primary}, {bu('0120'):response},
                     {'invalid':primary,bu('0120'):response},
                     {**complete,bu('011e'):primary[:-1]},
                     {**complete,bu('011e'):bytes(6)},
                     {**complete,bu('011e'):None},
                     {**complete,bu('0120'):response[:-1]+b'\x02'},
                     {**complete,bu('0120'):response+b'\x00'},
                     {**complete,bu('001e'):primary},
                     {**complete,bu('ffff'):response}]:
            self.assertEqual(classify_union_advertisement([UNION_UUID],data),'partial',data)

    def test_phone_and_tablet_same_account_stay_separate(self):
        engine = Engine(); engine.discovering = True
        for identifier, flags, advertised_id in [('phone-endpoint', 9, '112233445566'), ('tablet-endpoint', 11, '223344556677')]:
            ad = SimpleNamespace(service_data={bu('3333'): f'{advertised_id}-r--1-11-{flags}'.encode(), bu('3334'): b'Shared account'}, local_name=None)
            engine.discovered(SimpleNamespace(address=identifier), ad)
        self.assertEqual(len(engine.peers), 2)
        self.assertEqual(engine.peers['mta11:112233445566']['kind'], 'phone')
        self.assertEqual(engine.peers['mta11:223344556677']['kind'], 'tablet')
        self.assertEqual(engine.peers['mta11:112233445566']['brand'], 'OPPO')
        self.assertEqual(engine.peers['mta11:223344556677']['brand'], 'OPPO')

    def test_unknown_or_conflicting_metadata_is_not_guessed(self):
        for raw in [None, '', 'bad', 'id-r--1-12-9', 'id-r--1-11-0',
                    'id-r--1-11-25', 'id-r--1-11-999999', 'id-r--1-11--1',
                    'id-r--1-11-９', 'id-s--1-11-9', 'id-r--1-11-9-extra']:
            self.assertEqual(parse_peer_metadata(raw), {}, raw)

    def test_realme_and_receiver_roles(self):
        self.assertEqual(parse_peer_metadata('id-sr--1-11-17'), {'brand':'realme','kind':'phone'})
        self.assertEqual(parse_peer_metadata('id-r--1-11-19'), {'brand':'realme','kind':'tablet'})

    def test_rediscovery_refreshes_metadata_without_duplicate(self):
        engine = Engine(); engine.discovering = True
        device = SimpleNamespace(address='same-endpoint')
        for label in [b'Before', b'After']:
            engine.discovered(device, SimpleNamespace(service_data={bu('3333'): b'000000000000-r--1-11-9',bu('3334'):label},local_name=None))
        self.assertEqual(len(engine.peers), 1)
        self.assertEqual(engine.peers[device.address]['name'], 'After')

    def test_address_rotation_keeps_one_recipient_and_updates_route(self):
        engine = Engine(); engine.discovering = True
        ad = SimpleNamespace(service_data={bu('3333'): b'112233445566-r--1-11-9', bu('3334'): b'Shared account'}, local_name=None)
        first, second = SimpleNamespace(address='old-route'), SimpleNamespace(address='new-route')
        engine.discovered(first, ad)
        engine.discovered(second, ad)
        self.assertEqual(len(engine.peers), 1)
        self.assertIs(engine.devices['mta11:112233445566'], second)

    def test_invalid_or_unknown_identity_uses_endpoint(self):
        for identity in [None, '', '000000000000-r--1-11-9', '112233445566-r--1-12-9', 'not-an-id-r--1-11-9']:
            self.assertEqual(peer_identifier(identity, 'endpoint'), 'endpoint')

if __name__ == '__main__': unittest.main()
