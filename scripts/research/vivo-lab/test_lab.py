# SPDX-License-Identifier: GPL-3.0-only
"""No sockets or interface enumeration. Only canned data and test doubles."""
import base64
import ipaddress
import json
import socket
import unittest
from unittest.mock import Mock, patch

import vivo_lab as lab
from network_routes import LANAddress

PHONE = '192.168.8.9'
LINK = LANAddress('en0', '192.168.8.1', ipaddress.IPv4Network('192.168.8.0/24'))
QUERY = (b'M-SEARCH * HTTP/1.1\r\nopenId:synthetic\r\ndeviceId:abc123\r\n'
         b'Service:com.vivo.share.CONNECT_PC\r\n\r\n')
SOURCE = (PHONE, 2200)


class VivoLabTests(unittest.TestCase):
    def test_one_link_only(self):
        self.assertEqual(lab.route(PHONE, [LINK]), LINK)
        for address in ('bad', '127.0.0.1', '192.168.8.0', '192.168.8.255', '192.168.8.1',
                        '192.168.9.1', '224.0.0.1', 'fe80::1', '8.8.8.8'):
            with self.assertRaises(ValueError):
                lab.route(address, [LINK])
        for links in ([], [LINK, LINK], [LANAddress('bridge0', LINK.address, LINK.network)]):
            with self.assertRaises(ValueError):
                lab.route(PHONE, links)

    def test_only_send_once_and_never_echo_phone_data(self):
        sock = Mock()
        sock.recvfrom.side_effect = [(QUERY, ('192.168.8.11', 2200)), (QUERY, (PHONE, 9999)),
                                     (QUERY + b'X', SOURCE), (QUERY, SOURCE), (QUERY, SOURCE)]
        sock.sendto.side_effect = lambda packet, target: len(packet)
        with patch.object(lab, 'interfaces', return_value=[LINK]):
            self.assertEqual(lab.observe(sock, PHONE, LINK), 'query_received > reply_sent')
        self.assertEqual(sock.recvfrom.call_count, 4)
        sock.sendto.assert_called_once()
        packet, target = sock.sendto.call_args.args
        self.assertEqual(target, SOURCE)
        self.assertEqual(len(packet), 259)
        self.assertEqual(lab.classify_vivo_ssdp(packet, detailed=True), 'pc_share')
        body = json.loads(base64.b64decode(packet.split(b'compatGsonStr:')[1]))
        self.assertRegex(body.pop('deviceId'), '^02[0-9a-f]{10}$')
        self.assertEqual(body, dict(deviceType='pc', deviceName='Lab', openId='', account='',
                                    serviceRecord='com.vivo.share.CONNECT_PC', port=10191))

    def test_stop_after_45_seconds_even_if_busy(self):
        sock = Mock()
        sock.recvfrom.return_value = (b'invalid', SOURCE)
        with patch.object(lab.time, 'monotonic', side_effect=[100, 102, 145]):
            self.assertEqual(lab.observe(sock, PHONE, LINK), 'no_query')
        sock.settimeout.assert_called_once_with(43)
        sock.sendto.assert_not_called()

    def test_timeout_and_changed_interface(self):
        sock = Mock()
        sock.recvfrom.side_effect = [socket.timeout(), (QUERY, SOURCE)]
        self.assertEqual(lab.observe(sock, PHONE, LINK), 'no_query')
        changed = LANAddress('en2', LINK.address, LINK.network)
        with patch.object(lab, 'interfaces', return_value=[changed]), self.assertRaises(ValueError):
            lab.observe(sock, PHONE, LINK)
        sock.sendto.assert_not_called()


if __name__ == '__main__':
    unittest.main()
