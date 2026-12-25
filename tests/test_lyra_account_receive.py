# SPDX-License-Identifier: GPL-3.0-only
"""Offline synthetic phone and real AccountPair, UDP control, TCP file stream."""
import asyncio
import base64
import json
import secrets
import socket
from unittest.mock import patch
import unittest

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import test_lyra_account_auth as material
from engine import Engine
import lyra_account_session as ch
from lyra_account_binding import XiaomiBinding
from lyra_account_codec import fields, pb
from lyra_control import Control
from lyra_express import Express, choice, number, value
from lyra_lane import Lane
from lyra_listen import advertisement, allowed, open_service
from lyra_receiver import Inbox


class Phone(material.auth._Account):
    device_type = 1


def local(address='127.0.0.1', kind=socket.SOCK_DGRAM):
    sock = socket.socket(socket.AF_INET, kind)
    sock.bind((address, 0))
    sock.setblocking(False)
    return sock


class PhoneTransfer(Express):
    async def start(self):
        key = secrets.token_bytes(32)
        await self.session.write_sdk(2, pb((1, 41), (2, 1), (3, self.session.full), (4, key)))
        response = await self.session.read_sdk(3)
        assert response[1] == 41 and response[5] == 1
        self.lane.sock.connect(('127.0.0.1', response[3]))
        token = response[2]
        await self.lane.write(choice(0, number(0, token), number(1, 1), number(2, 0xff00)))
        expected = choice(4, number(0, token), number(1, 0xff00))
        while len(self.lane.buffer) < len(expected):
            await self.lane.input(await asyncio.get_running_loop().sock_recv(self.lane.sock, 65535))
        assert self.lane.buffer[:len(expected)] == expected
        del self.lane.buffer[:len(expected)]
        self.lane.cipher = AESGCM(key)
        hello = await self.lane.event(1)
        return AESGCM(value(hello, 4, 5)), value(hello, 5, 1)[0], value(hello, 3, 3)

    async def post(self, data):
        await self.lane.post(data)

    async def event(self, expected, timeout=8):
        return await self.lane.event(expected, timeout)


class AccountReceiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        e = self.engine = Engine()
        e.trusted_only = True
        e.xiaomi_name = 'Mac'
        self.binding = e.xiaomi_binding = XiaomiBinding(e, lambda *a, **k: None)
        self.ca = material.key()
        issuer = material.issue(material.subject('test issuer'), self.ca, self.ca, ca=True)
        record = material.registration(material.MAC_A, material.key(), issuer, self.ca)
        data = json.dumps(dict(command='bind', record=base64.b64encode(record).decode())).encode()
        await self.binding._feed(bytearray(), data + b'\n')
        self.assertTrue(allowed(e))
        self.mac = self.binding.account()
        a, b = self.enterContext(local()), self.enterContext(local())
        a.connect(b.getsockname())
        b.connect(a.getsockname())
        self.local, self.remote = Control(a), ch._Session(Control(b), False, lambda _: None)
        self.addCleanup(self.remote.release)
        self.requests = []
        e.update = self.update

    def update(self, session, state, **kwargs):
        self.requests.append(state)
        self.engine.decisions[session['id']].set_result(True)

    async def phone(self, uid):
        private = material.key()
        leaf = material.issue(material.subject(material.cn(material.PHONE, uid)), private, self.ca)
        phone = Phone(material.full(material.PHONE), self.mac.account_id, material.UID,
                      self.mac._issuer, leaf, private)
        remote = self.remote
        await remote.sync(phone, b'Phone', ch._APP)
        peer = await remote.pair(phone, ch._NETWORK, self.mac.full_id)
        await remote.service(ch._NETWORK, ch._APP)
        feature = pb((1, ch._ANDROID_FEATURE), (2, ch._ANDROID), (4, 1))
        group = pb((1, 1), (3, pb((1, 3), (4, phone.device_credential()))))
        info = pb((2, 1), (3, phone.full_id.encode()), (4, phone.account_id.encode()),
                  (14, feature), (15, group), (21, 128), (23, phone.short_id.encode()))
        await remote.write_data(4, b'\0' + pb((1, 1), (5, pb((1, 1), (2, info)))))
        reply = await remote.read_data(4)
        ch._check_device(fields(fields(reply[1:])[6])[3], phone, peer)
        remote.release()
        await remote.pair(phone, ch._OWN, self.mac.full_id, peer)
        user = pb((1, 1), (2, ch._ANDROID), (4, ch._LINK), (6, 1))
        await remote.write(1, pb((1, 1), (2, ch._OWN), (3, user), (4, 48), (5, 10000), (7, 1)))
        ch._check_user((await remote.read(2))[2], ch._APP, False)
        await remote.write(3, b'')

    async def connect(self, uid=material.UID):
        self.engine.lyra_listener = asyncio.current_task()
        task = asyncio.create_task(self.phone(uid))
        try:
            _, proof = await open_service(self.engine, self.local, bytes.fromhex(self.mac.short_id),
                                          b'Mac', lambda _: None, self.binding)
            await task
            self.addCleanup(proof.release)
            return proof
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def approve(self, proof, name, size):
        session = self.engine.session = dict(protocol='lyra', central='', id='test', count=1)
        return await self.engine.approve_receive(session, dict(fileName=name, totalSize=size),
                                                 account=proof, timeout=.3)

    async def test_verified_file_automatic(self):
        proof = await self.connect()
        self.assertTrue(proof.valid(self.engine))
        contents = b'loopback sample\n' * 22000
        saved = bytearray()

        async def save(name, block, digest):
            self.assertEqual(name, 'sample.txt')
            if block is not None:
                saved.extend(block)

        async def receive():
            self.engine.lyra_listener = asyncio.current_task()
            return await Inbox(proof).receive(lambda name,size: self.approve(proof, name, size),
                                              save, lambda _: None, lambda *_: None)

        sender = PhoneTransfer(self.remote)
        sender.lane = Lane(self.enterContext(local()))
        with patch('lyra_receiver.lan_socket', side_effect=lambda address, kind=socket.SOCK_STREAM: local(address, kind)):
            async with asyncio.timeout(8):
                result, _ = await asyncio.gather(receive(), sender.send(
                    b'sample.txt', contents, ch._ANDROID.decode(), lambda _: None))
        self.assertTrue(result)
        self.assertEqual(saved, contents)
        self.assertEqual(self.requests, [])

    async def test_account_advertisement_has_own_service(self):
        txt = advertisement(bytes.fromhex(self.mac.short_id), 5000, b'Mac', linked_pc=True)
        self.assertEqual(base64.b64decode(txt[9:1+txt[0]])[2], 21)
        self.assertIn(b'anDropSvc=' + ch._OWN, txt)
        self.assertNotIn(self.mac.account_id.encode(), txt)

    async def test_manual_and_revoked(self):
        proof = await self.connect()
        self.engine.auto_accept_trusted = False
        self.assertTrue(await self.approve(proof, 'sample', 1))
        self.assertEqual(self.requests, ['request'])
        self.engine.auto_accept_trusted = True
        await self.binding._change('off')
        with patch('engine.emit'):
            self.assertFalse(await self.approve(proof, 'sample', 1))
        self.assertFalse(allowed(self.engine))

    async def test_wrong_account_despite_matching_hints(self):
        self.engine.trusted_only = False
        self.engine.lyra_name = 'Mac'
        with self.assertRaises(material.auth.AuthError):
            await self.connect('123')
        self.assertEqual(self.requests, [])

    async def test_guest_without_proof(self):
        with patch('engine.emit'):
            self.assertFalse(await self.approve(None, 'sample', 1))
        self.engine.trusted_only = False
        self.engine.lyra_name = 'Mac'
        self.assertTrue(await self.approve(None, 'sample', 1))
        self.assertEqual(self.requests, ['request'])
