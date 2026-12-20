# SPDX-License-Identifier: GPL-3.0-only
"""No radios, USB commands or real credentials."""
import base64
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts/research/link-lab'))
from receive import LabError, Phone, open_payload
from union_handoff import IncomingTrial, TrialGroup


class LinkLabTests(unittest.TestCase):
    def setUp(self):
        self.now = 2.
        self.session = IncomingTrial(clock=lambda: self.now)
        self.peer = object()
        self.secret = bytes(range(32))
        self.group = TrialGroup('123456789abcdef0','02:00:00:00:00:43',35462,2412,
                                'DIRECT-AB-0123456789','ab'*12)

    def envelope(self, offer):
        nonce = b'n'*12
        data = AESGCM(self.secret).encrypt(nonce,offer,self.session.key_hash.encode('ascii'))
        return json.dumps({'sealed':base64.b64encode(nonce+data).decode()}).encode()

    def test_staging_does_not_consume_read_deadline(self):
        status = self.session.prepared_status()
        self.now += 22
        self.assertEqual(self.session.status(self.peer), status)
        with self.assertRaises(ValueError):
            self.session.prepared_status()
        packet = self.group.encode('HONOR',status,self.session.key_hash)
        wire = self.envelope(packet)
        self.assertLessEqual(len(wire),512)
        self.assertNotIn(self.group.psk.encode(),wire)
        self.now += 4.99
        inner = open_payload(wire,self.secret,self.session.key_hash)
        self.assertEqual(self.session.accept(self.peer,inner,expected_digest=self.group.digest()),self.group)
        with self.assertRaises(ValueError):
            self.session.prepared_status()

    def test_staging_alone_cannot_authorize_a_write(self):
        packet = self.group.encode('HONOR',self.session.prepared_status(),self.session.key_hash)
        with self.assertRaises(ValueError):
            self.session.accept(self.peer,packet,expected_digest=self.group.digest())

    def test_unauthenticated_data_never_reaches_the_inner_codec(self):
        wire = self.envelope(b'dummy')
        wrong = json.loads(wire)
        data = bytearray(base64.b64decode(wrong['sealed']))
        data[-1] ^= 1
        forged = json.dumps(dict(sealed=base64.b64encode(data).decode())).encode()
        for value,secret,digest in [(forged,self.secret,self.session.key_hash),
                (wire,bytes(32),self.session.key_hash),(wire,self.secret,'0'*64)]:
            with self.assertRaises(InvalidTag):
                open_payload(value,secret,digest)
        for malformed in [b'',b'x'*513,b'{}',b'{"sealed":"a","sealed":"a"}',
                          wire[:-1]+b',"extra":0}', b'{"sealed":"???!"}']:
            with self.assertRaises((LabError,ValueError)):
                open_payload(malformed,self.secret,self.session.key_hash)

    def test_explicit_positive_cleanup_evidence_required(self):
        phone = object.__new__(Phone)
        for value in ['','state\npair','state\npair.tmp','challenge\nstate','state\nendpoint']:
            phone.run = Mock(return_value=value)
            with self.assertRaises(LabError):
                phone.check_cleanup()
        phone.run = Mock(return_value='link_stage\nstate')
        phone.check_cleanup()
