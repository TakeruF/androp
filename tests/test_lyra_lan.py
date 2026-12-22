# SPDX-License-Identifier: GPL-3.0-only
import base64
import ipaddress
from types import SimpleNamespace
import unittest

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from lyra_discovery import parse_txt


class LyraAdvertisementTests(unittest.TestCase):
    header = bytes.fromhex('0000011234abcd')
    fields = bytes.fromhex('010180 0a03011388')
    link = SimpleNamespace(address='192.168.1.2', network=ipaddress.ip_network('192.168.1.0/24'),
                           interface='en0')

    def parse(self, medium=b'256', *, instance=b'1234ABCD', header=None, fields=None,
              host='192.168.1.3', port=5353, ttl=120, extra=()):
        body = (self.header if header is None else header) + (self.fields if fields is None else fields)
        txt = [b'MediumType=' + medium, b'AppData=' + base64.b64encode(body), *extra]
        return parse_txt(instance, txt, ttl, (host, port), self.link, {'192.168.1.4'})

    def test_wlan_variants(self):
        for medium in (b'128', b'128\0', b'256', b'256\0'):
            c = self.parse(medium)
            self.assertEqual((c.port, c.medium, c.ttl, c.interface),
                             (5000, int(medium.rstrip(b'\0')), 120, 'en0'))
            self.assertNotIn(c.host, repr(c))

    def test_account_metadata_and_unrecognized_fields(self):
        header = bytes.fromhex('0007011234abcd') + bytes(7)
        self.assertEqual(self.parse(header=header, fields=b'\x23\x00' + self.fields).port, 5000)
        self.assertIsNone(self.parse(header=header[:8], fields=b''))

    def test_bad_advertisements(self):
        for medium in (b'', b'0', b'384', b'128\0\0', b'256x'):
            self.assertIsNone(self.parse(medium))
        for item in (b'appdata=AAAA', b'mediumTYPE=128'):
            self.assertIsNone(self.parse(extra=[item]))
        self.assertIsNone(self.parse(instance=b'11111111'))
        self.assertIsNone(self.parse(header=bytes.fromhex('0000051234abcd')))
        self.assertIsNone(self.parse(ttl=0))

    def test_requires_share_capability_and_valid_port(self):
        for fields in ('010120 0a03011388', '010180', '0a03011388', '010180 0a03000000',
                       '010180 0a03010050', '010180 0a030113', '010180 0a03011388 01',
                       '010180 010180 0a03011388', '010180 0a03011388 0a03011389'):
            self.assertIsNone(self.parse(fields=bytes.fromhex(fields)), fields)

    def test_rejects_self_offlink_or_wrong_source_port(self):
        for addr in ('192.168.1.0', '192.168.1.2', '192.168.1.4', '192.168.1.255',
                     '192.168.2.3', '127.0.0.1', 'invalid', '::1'):
            self.assertIsNone(self.parse(host=addr))
        self.assertIsNone(self.parse(port=1234))

    def test_dns_records_filter_service_and_header(self):
        import dns.message
        import dns.rrset
        from lyra_discovery import candidates
        data = base64.b64encode(self.header + self.fields).decode()
        def packet(service='_lyra-mdns', flags=dns.flags.QR, ttl=30):
            m = dns.message.Message(id=0)
            m.flags = flags
            m.additional.append(dns.rrset.from_text(
                '1234abcd.' + service + '._udp.local.', ttl, 'IN', 'TXT',
                f'"AppData={data}" "MediumType=256"'))
            return m.to_wire()
        def parse(raw):
            return list(candidates(raw, ('192.168.1.3', 5353), self.link, set()))
        self.assertEqual(parse(packet())[0].port, 5000)
        for bad in (packet('_other'), packet(flags=0), packet(ttl=0), packet()[:-1],
                    packet(flags=dns.flags.QR | dns.flags.TC), b'_lyra-mdns' * 950):
            self.assertEqual(parse(bad), [])

    def test_named_candidates_do_not_follow_same_name_to_another_host(self):
        label = 'Redmi\u202e'.encode()
        attrs = self.fields + bytes([2, len(label)]) + label
        a = self.parse(fields=attrs)
        b = self.parse(fields=attrs, host='192.168.1.5')
        self.assertEqual(a.name, 'Redmi')
        self.assertEqual(a.name, b.name)
        self.assertNotEqual(a.peer_id, b.peer_id)
        self.assertNotIn('Redmi', repr(a))
        self.assertEqual(self.parse(fields=attrs, header=bytes.fromhex('0008011234abcd')).name, '')
