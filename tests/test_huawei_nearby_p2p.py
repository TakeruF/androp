# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic HwNearby 11.1.0.009 module bodies. No device, sockets or Wi-Fi."""
from io import BytesIO
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import huawei_dtcp
from huawei_nearby_p2p import (CONTROL_MODULE, RESOURCE_MODULE, GroupInfo, NearbyDTCPSockets,
                               NearbyP2P, NearbyP2PError, TCPBinding)


# Hand-encoded independently from the codec. In particular, role is NOT EA.
GC_OFFER = bytes.fromhex('83 83 92 8180 8281 8381 8480 8680 8780 8980 8b80 8a80')
PHONE_OFFER = bytes.fromhex('83 83 92 8181 8281 8381 8480 8680 8780 8980 8b80 8a80')
MEDIA_ON = bytes.fromhex('e5 6c 15 86')
MEDIA_OFF = bytes.fromhex('e5 6d 15 86')
RESPONSE = bytes.fromhex('82 89 8381 8385 01 0593 8381')
PHONE_GO = bytes.fromhex('8381 8385 02 0593 8380')
RESULT = bytes.fromhex('87 87 8381 8383 02 0593')
MAC_REQ = bytes.fromhex('81 80')
STATION = '02:01:02:03:04:05'
GROUP = b'192.168.49.5##DIRECT-xy-demo\n02:10:20:30:40:50\nsample##pass\n2437##version:3##45321'


def command(tag, body):
    size = len(body)
    length = bytes([128 + size]) if size < 128 else bytes([size % 128, 128 + size // 128])
    return bytes([128 + tag]) + length + body


def started():
    session = NearbyP2P(authenticated=True)
    session.request()
    return session


def negotiated():
    session = started()
    session.handle_response(RESPONSE)
    return session


def waiting():
    session = negotiated()
    session.handle_control(MAC_REQ, station_mac=STATION)
    return session


class NearbyP2PTests(unittest.TestCase):
    def test_client_initiates_and_validates_echo(self):
        self.assertEqual((RESOURCE_MODULE, CONTROL_MODULE), (4, 33))
        session = NearbyP2P(authenticated=True)
        self.assertEqual(session.request(), b'\x81\x95' + GC_OFFER)
        self.assertEqual(session.handle_response(b'\x82\x9e' + RESPONSE[2:] + GC_OFFER), RESULT)
        self.assertEqual(session.handle_control(MAC_REQ, station_mac=STATION),
                         b'\x82\x91' + STATION.encode())
        info = session.handle_control(command(3, GROUP), station_mac=STATION)
        self.assertIsInstance(info, GroupInfo)
        self.assertEqual((info.client_ip, info.owner_ip, info.port),
                         ('192.168.49.5', '192.168.49.1', 45321))
        self.assertEqual((info.ssid, info.passphrase), ('DIRECT-xy-demo', 'sample##pass'))
        self.assertEqual((info.owner_mac, info.frequency_mhz), ('02:10:20:30:40:50', 2437))
        for secret in (info.ssid, info.passphrase, info.client_ip, info.owner_mac, STATION):
            self.assertNotIn(secret, repr(info) + str(info) + repr(session) + repr(vars(session)))
        with self.assertRaisesRegex(NearbyP2PError, 'unexpected_state'):
            session.handle_control(command(3, GROUP), station_mac=STATION)

    def test_media_negotiation_and_plain_selection(self):
        session = NearbyP2P(authenticated=True)
        self.assertEqual(session.request(common_media=True), b'\x81\x99' + MEDIA_OFF + GC_OFFER)
        self.assertEqual(session.handle_response(b'\x82\xa2' + RESPONSE[2:] + GC_OFFER + MEDIA_OFF),
                         RESULT)
        self.assertEqual(started().handle_response(bytes.fromhex('8287 8381 8383 01 6c92')),
                         bytes.fromhex('8787 8381 8383 02 6c92'))  # 2412

    def test_phone_initiates_with_optional_channel_sets(self):
        for prefix in (b'', MEDIA_ON, MEDIA_OFF):
            for offer in (PHONE_OFFER, bytes.fromhex(
                    '83 83 98 8181 8281 8381 8481 8681 857f83 870593 888f 8980 8b80 8a80')):
                session = NearbyP2P(authenticated=True)
                reply = session.handle_request(command(1, prefix + offer))
                self.assertEqual(reply, command(2, PHONE_GO + offer + (MEDIA_OFF if prefix else b'')))
                self.assertEqual(session.handle_control(MAC_REQ, station_mac=STATION),
                                 b'\x82\x91' + STATION.encode())
                info = session.handle_control(command(3, GROUP), station_mac=STATION)
                self.assertEqual(info.port, 45321)

    def test_long_group_utf8_and_escaped_ssid(self):
        name = 'DIRECT-AB##試験' + '\\' + 'a' * 14
        data = GROUP.replace(b'DIRECT-xy-demo', name.replace('\\', '\\\\').encode())
        data = data.replace(b'sample##pass', b'Q' * 63)
        self.assertGreater(len(data), 127)
        result = waiting().handle_control(command(3, data), station_mac=STATION)
        self.assertEqual(result.ssid, name)
        self.assertEqual(len(result.passphrase), 63)

    def test_authentication_and_order(self):
        for value in (False, 1, None, 'true'):
            with self.assertRaisesRegex(NearbyP2PError, 'authentication_required'):
                NearbyP2P(authenticated=value)
        for session in (NearbyP2P(authenticated=True), started(), waiting()):
            with self.assertRaises(NearbyP2PError):
                session.handle_control(MAC_REQ, station_mac=STATION)
            with self.assertRaisesRegex(NearbyP2PError, 'unexpected_state'):
                session.request()
        with self.assertRaises(NearbyP2PError):
            negotiated().handle_control(command(3, GROUP), station_mac=STATION)
        with self.assertRaises(NearbyP2PError):
            waiting().handle_control(command(3, GROUP), station_mac='02:00:00:00:00:01')

    def test_invalid_station_or_mac_request(self):
        for station in (None, b'aa', '00:00:00:00:00:00', '02:00:00:00:00:00',
                        'ff:ff:ff:ff:ff:ff', '01:00:00:00:00:02', STATION + '\n'):
            with self.assertRaisesRegex(NearbyP2PError, 'invalid_mac'):
                negotiated().handle_control(MAC_REQ, station_mac=station)
        for raw in (b'', b'\x81', b'\x81\x81A', MAC_REQ + MAC_REQ, b'\x84\x80'):
            with self.assertRaises(NearbyP2PError):
                negotiated().handle_control(raw, station_mac=STATION)

    def test_unsupported_or_inconsistent_offer(self):
        for offer in (GC_OFFER, b'\x80' + PHONE_OFFER[1:], b'\x83\x83\x80',
                      MEDIA_ON[:-1] + b'\x85' + PHONE_OFFER, PHONE_OFFER + PHONE_OFFER,
                      PHONE_OFFER.replace(b'\x83\x81', b'\x83\x80'),
                      PHONE_OFFER.replace(b'\x89\x80', b'\x89\x81'),
                      PHONE_OFFER.replace(b'\x86\x80', b'\x81\x81'),
                      PHONE_OFFER.replace(b'\x87\x80', b'\x87\x81'),
                      PHONE_OFFER.replace(b'\x86\x80', b'\x88\x90'),
                      PHONE_OFFER.replace(b'\x86\x80', b'\x8c\x80')):
            with self.assertRaises(NearbyP2PError):
                NearbyP2P(authenticated=True).handle_request(command(1, offer))

    def test_bad_framing_selection_and_replay_after_error(self):
        for raw in (None, bytearray(RESPONSE), b'', b'\x00' * 513,
                    b'\x02\x80' + RESPONSE[1:], b'\x02\x00\x00\x82' + RESPONSE[1:],
                    b'\x00\x00\x01\x81' + RESPONSE[1:], RESPONSE[:-1], RESPONSE + b'\x80',
                    command(2, RESPONSE[2:] + PHONE_OFFER), command(2, RESPONSE[2:] + MEDIA_ON),
                    command(2, RESPONSE[2:] + GC_OFFER + MEDIA_OFF), RESULT,
                    RESPONSE.replace(b'\x83\x81', b'\x83\x82', 1),
                    RESPONSE.replace(b'\x83\x81', b'\x84\x81', 1),
                    RESPONSE.replace(b'\x83\x85', b'\x84\x85'),
                    RESPONSE.replace(b'\x01', b'\x02'), RESPONSE.replace(b'\x01', b'\x81'),
                    RESPONSE.replace(b'\x05\x93', b'\x3c\xa8'), RESPONSE[:-1] + b'\x82'):
            session = started()
            with self.assertRaises(NearbyP2PError):
                session.handle_response(raw)
            with self.assertRaisesRegex(NearbyP2PError, 'unexpected_state'):
                session.handle_response(RESPONSE)

    def test_bad_endpoint_rejected_without_leaks(self):
        for old, new in (
            (b'192.168.49.5', b'192.168.49.1'), (b'192.168.49.5', b'127.0.0.1'),
            (b'192.168.49.5', b'8.8.8.8'), (b'192.168.49.5', b'172.32.9.5'),
            (b'192.168.49.5', b'10.0.0.255'), (b'192.168.49.5', b'10.0.00.3'),
            (b'192.168.49.5', b'10.256.0.2'), (b'192.168.49.5', b'private.local'),
            (b'02:10:20:30:40:50', STATION.encode()), (b'02:10:20:30:40:50', b'not-a-mac'),
            (b'DIRECT-', b'LOCAL-'), (b'demo', b'\xff'), (b'demo', b'e\\a'),
            (b'demo', b'\x00'), (b'demo', '界'.encode() * 8),
            (b'sample##pass', b'short'), (b'sample##pass', b'x' * 64),
            (b'sample##pass', b'extratext\npass'), (b'sample##pass', b'extratext\rpass'),
            (b'2437', b'2412'), (b'version:3', b'version:4'), (b'45321', b'65536'),
            (b'45321', b'1023'), (b'45321', b'45321##10.0.0.1'), (b'45321', b'45321\n'),
        ):
            with self.assertRaises(NearbyP2PError) as raised:
                waiting().handle_control(command(3, GROUP.replace(old, new)), station_mac=STATION)
            self.assertRegex(str(raised.exception), r'^[a-z_]+$')
            self.assertIsNone(raised.exception.__context__)
            self.assertNotIn('sample', repr(raised.exception))


CMD = bytes.fromhex('83 8c 83 81 88') + b'DTCP:Cmd\x81'
DATA = bytes.fromhex('83 8d 83 81 89') + b'DTCP:Data\x81'
CMD_OK = bytes.fromhex('84 90 80 2c6082') + CMD[2:]  # TCP 45100
DATA_OK = bytes.fromhex('84 91 80 2d6082') + DATA[2:]  # TCP 45101
CLIENT = '192.168.49.5'
OWNER = '192.168.49.1'


def control():
    return TCPBinding(CLIENT, 45000, OWNER, 45321)


def sockets(*, sender):
    group = waiting().handle_control(command(3, GROUP), station_mac=STATION)
    channel = control()
    if sender:
        files = (huawei_dtcp.OfferedFile('fixture.txt', 13),)
        session = huawei_dtcp.Sender(files, authenticated=True, user_approved=True)
    else:
        session = huawei_dtcp.Receiver(authenticated=True)
    return NearbyDTCPSockets(group, authenticated=True, channel=channel, session=session), channel, session


def connected(pair, local_port, peer_port):
    machine, channel, _ = pair
    return machine.confirm_connection(channel, local_ip=CLIENT, local_port=local_port,
                                      peer_ip=OWNER, peer_port=peer_port)


class NearbyDTCPSocketTests(unittest.TestCase):
    def prepare_data(self):
        # Two independent Mac simulations, each seeing the phone as GO.
        outbound = sockets(sender=True)
        inbound = sockets(sender=False)
        tx, tx_channel, sender = outbound
        rx, rx_channel, receiver = inbound
        self.assertEqual(tx.request(tx_channel), CMD)
        self.assertEqual(rx.handle_request(rx_channel, CMD, listen_ip=CLIENT, listen_port=45100),
                         CMD_OK)
        cmd = tx.handle_response(tx_channel, CMD_OK)
        self.assertEqual((cmd.tag, cmd.local_ip, cmd.peer_ip, cmd.peer_port),
                         ('DTCP:Cmd', CLIENT, OWNER, 45100))
        self.assertNotIn(OWNER, repr(cmd) + repr(tx_channel))
        self.assertEqual(connected(outbound, 46000, 45100), 'DTCP:Cmd')
        self.assertEqual(connected(inbound, 45100, 46000), 'DTCP:Cmd')
        greeting = receiver.start()
        self.assertEqual(greeting, b'Huawei.DTCP.Version:700\n')
        session_id = receiver.command(sender.command(greeting))
        self.assertEqual(sender.command(session_id), b'')
        self.assertEqual(tx.request(tx_channel), DATA)
        self.assertEqual(rx.handle_request(rx_channel, DATA, listen_ip=CLIENT, listen_port=45101),
                         DATA_OK)
        data = tx.handle_response(tx_channel, DATA_OK)
        self.assertEqual((data.tag, data.peer_port), ('DTCP:Data', 45101))
        self.assertEqual(connected(outbound, 46001, 45101), 'DTCP:Data')
        self.assertEqual(connected(inbound, 45101, 46001), 'DTCP:Data')
        return outbound, inbound

    def test_existing_dtcp_sessions_reach_approval(self):
        (tx, tx_channel, sender), (rx, rx_channel, receiver) = self.prepare_data()
        binding = tx.bind_data(tx_channel)
        profile = rx.bind_data(rx_channel, binding)
        offer = sender.send_preview(BytesIO(profile))
        self.assertEqual(sender.command(receiver.receive_preview(BytesIO(offer))), b'')
        self.assertEqual((sender.state, receiver.state), ('decision', 'decision'))
        self.assertEqual(receiver.preview.total_size, 13)

    def test_mismatched_or_replayed_data_binding(self):
        for mode in ('other_id', 'trailing', 'truncated'):
            (tx, tx_channel, _), (rx, rx_channel, receiver) = self.prepare_data()
            binding = tx.bind_data(tx_channel)
            if mode == 'other_id':
                wrong = b'\x00\x011' if binding != b'\x00\x011' else b'\x00\x012'
            elif mode == 'trailing':
                wrong = binding + b'!'
            else:
                wrong = binding[:-1]
            with self.assertRaises((huawei_dtcp.DTCPError, NearbyP2PError)):
                rx.bind_data(rx_channel, wrong)
            self.assertEqual(receiver.state, 'failed')
            with self.assertRaises(NearbyP2PError):
                rx.bind_data(rx_channel, binding)

    def test_control_must_match_group_and_channel_identity(self):
        group = waiting().handle_control(command(3, GROUP), station_mac=STATION)
        for channel, auth in ((control(), False), (control(), 1), (None, True),
                              (TCPBinding(CLIENT, 45000, OWNER, 45100), True),
                              (TCPBinding(CLIENT, 45000, '192.168.49.2', 45321), True),
                              (TCPBinding('0.0.0.0', 45000, OWNER, 45321), True)):
            with self.assertRaises(NearbyP2PError):
                NearbyDTCPSockets(group, authenticated=auth, channel=channel,
                                  session=huawei_dtcp.Receiver(authenticated=True))
        tx, channel, sender = sockets(sender=True)
        tx.request(channel)
        with self.assertRaisesRegex(NearbyP2PError, 'wrong_channel'):
            tx.handle_response(control(), CMD_OK)  # Same addresses, different control connection.
        self.assertEqual(sender.state, 'failed')
        with self.assertRaises(NearbyP2PError):
            tx.handle_response(channel, CMD_OK)

    def test_out_of_order_and_wrong_direction(self):
        rx, channel, _ = sockets(sender=False)
        with self.assertRaises(NearbyP2PError):
            rx.request(channel)
        tx, channel, _ = sockets(sender=True)
        with self.assertRaises(NearbyP2PError):
            tx.handle_response(channel, CMD_OK)
        for msg in (DATA, CMD_OK, CMD + DATA, CMD[:-1] + b'\x82',
                    CMD[:3] + b'\x82' + CMD[4:], CMD[:2] + b'\x84' + CMD[3:]):
            rx, channel, _ = sockets(sender=False)
            with self.assertRaises(NearbyP2PError):
                rx.handle_request(channel, msg, listen_ip=CLIENT, listen_port=45100)
        pair = sockets(sender=True)
        tx, channel, _ = pair
        tx.request(channel)
        tx.handle_response(channel, CMD_OK)
        connected(pair, 46000, 45100)
        with self.assertRaisesRegex(NearbyP2PError, 'unexpected_dtcp_state'):
            tx.request(channel)  # Cmd is open, but greeting/session ID are still missing.

    def test_data_cannot_reuse_cmd_endpoint_or_start_from_another_session(self):
        pair = sockets(sender=True)
        tx, channel, sender = pair
        tx.request(channel)
        tx.handle_response(channel, CMD_OK)
        connected(pair, 46000, 45100)
        sender.command(b'Huawei.DTCP.Version:700\n')
        sender.command(b'42\n')
        group = waiting().handle_control(command(3, GROUP), station_mac=STATION)
        with self.assertRaisesRegex(NearbyP2PError, 'invalid_dtcp_session'):
            NearbyDTCPSockets(group, authenticated=True, channel=control(), session=sender)
        self.assertEqual(tx.request(channel), DATA)
        with self.assertRaisesRegex(NearbyP2PError, 'invalid_peer_port'):
            tx.handle_response(channel, DATA_OK[:3] + CMD_OK[3:6] + DATA_OK[6:])
        self.assertEqual(sender.state, 'failed')

    def test_invalid_target_status_or_echo(self):
        for raw in (DATA_OK, CMD_OK[:-1], CMD_OK + b'\x80', CMD_OK[:-1] + b'\x82',
                    CMD_OK[:2] + b'\x81' + CMD_OK[3:], CMD_OK[:2] + b'\x82' + CMD_OK[3:],
                    command(4, b'\x80\x80' + CMD[2:]), command(4, b'\x80\x96' + CMD[2:]),
                    command(4, b'\x80\x00\x00\x84' + CMD[2:]),  # 65536
                    command(4, b'\x80\x09\x62\x82' + CMD[2:]),  # existing control port
                    command(4, CMD_OK[2:] + b'192.168.49.2')):
            tx, channel, _ = sockets(sender=True)
            tx.request(channel)
            with self.assertRaises(NearbyP2PError):
                tx.handle_response(channel, raw)

    def test_listener_and_actual_endpoints_must_match(self):
        for ip, port in (('0.0.0.0', 45100), (OWNER, 45100), (CLIENT, 45000), (CLIENT, 22),
                         (CLIENT, 65536), (CLIENT, True), (CLIENT, huawei_dtcp.DEFAULT_HMTP_PORT)):
            rx, channel, _ = sockets(sender=False)
            with self.assertRaisesRegex(NearbyP2PError, 'invalid_listener'):
                rx.handle_request(channel, CMD, listen_ip=ip, listen_port=port)
        for sender in (False, True):
            for change in ({'peer_ip': '192.168.49.42'}, {'local_ip': '192.168.49.42'},
                           {'peer_port': 45321}, {'local_port': 45000},
                           {'peer_port' if sender else 'local_port': 45101}):
                machine, channel, session = sockets(sender=sender)
                if sender:
                    machine.request(channel)
                    machine.handle_response(channel, CMD_OK)
                else:
                    machine.handle_request(channel, CMD, listen_ip=CLIENT, listen_port=45100)
                args = dict(local_ip=CLIENT, peer_ip=OWNER, local_port=46000 if sender else 45100,
                            peer_port=45100 if sender else 46000)
                with self.assertRaisesRegex(NearbyP2PError, 'wrong_socket_endpoint'):
                    machine.confirm_connection(channel, **{**args, **change})
                self.assertEqual(session.state, 'failed')


if __name__ == '__main__':
    unittest.main()
