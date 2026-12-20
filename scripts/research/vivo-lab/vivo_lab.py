# SPDX-License-Identifier: GPL-3.0-only
"""One discovery reply. The optional beta check reads one opening without answering it."""
import base64
from datetime import datetime
import getpass
import ipaddress
import json
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

if not getattr(sys, 'frozen', False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'Sources'))
from network_routes import bind_interface, interfaces
from vivo_discovery import VIVO_DISCOVERY_GROUP, VIVO_DISCOVERY_PORT, classify_vivo_ssdp, share_query_sender
from vivo_connbase import SenderMismatch, read_opening

PRIVATE = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def route(phone, links):
    peer = ipaddress.IPv4Address(phone)
    if str(peer) != phone or any(phone == item.address for item in links):
        raise ValueError
    candidates = [item for item in links if item.interface.startswith('en')
                  and any(item.network.subnet_of(block) for block in PRIVATE)
                  and peer in item.network
                  and peer not in (item.network.network_address, item.network.broadcast_address)]
    if len(candidates) != 1:
        raise ValueError
    return candidates[0]


def pc_response(device_id, stamp):
    # Ephemeral test identity, never derived from the phone or the host.
    pc = dict(deviceType='pc', deviceId=device_id, deviceName='Lab',
              serviceRecord='com.vivo.share.CONNECT_PC', openId='', account='', port=10191)
    data = json.dumps(pc, separators=(',', ':')).encode('ascii')
    return (b'RESPONSE * HTTP/1.1\r\nDATE:' + stamp.encode('ascii') + b'\r\ncompatGsonStr:'
            + base64.b64encode(data) + b'\r\n')


def _same_route(phone, link):
    try:
        return route(phone, interfaces()) == link
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


def receive_opening(server, phone, link, sender, *, trace=None):
    """Check one same-interface connection after a reply. No TCP data is sent."""
    deadline = time.monotonic() + 30
    while (remaining := deadline - time.monotonic()) > 0:
        server.settimeout(remaining)
        try:
            peer, remote = server.accept()
        except TimeoutError:
            break
        with peer:
            if remote[0] != phone:
                continue
            if trace:
                trace('accepted')
            if peer.getsockname()[0] != link.address or not _same_route(phone, link):
                return 'link_changed'
            try:
                event = read_opening(peer, expected_id=sender, deadline=min(deadline, time.monotonic() + 10),
                                     trace=trace)
            except (EOFError, TimeoutError, ConnectionError) as error:
                if trace:
                    trace('eof' if isinstance(error, EOFError) else
                          'read_timeout' if isinstance(error, TimeoutError) else 'disconnected')
                return 'frame_incomplete'
            except SenderMismatch:
                return 'sender_mismatch'
            except ValueError:
                return 'frame_invalid'
            if not _same_route(phone, link):
                return 'link_changed'
            if event.service != 'share' or event.event != 'request':
                return 'other_frame'
            return 'request_port' if event.has_port_hint else 'request_no_port'
    return 'no_tcp'


def observe(sock, phone, link, *, server=None, trace=None):
    deadline = time.monotonic() + 45
    if trace:
        trace('wait_query')
    while (remaining := deadline - time.monotonic()) > 0:
        sock.settimeout(remaining)
        try:
            data, source = sock.recvfrom(4097)
        except socket.timeout:
            break
        if source != (phone, VIVO_DISCOVERY_PORT):
            continue
        if trace:
            trace('datagram')
        sender = share_query_sender(data, trace=trace)
        if sender is None:
            continue
        if trace:
            trace('query')
        if route(phone, interfaces()) != link:
            raise ValueError
        reply = pc_response('02' + secrets.token_hex(5), datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        if server is not None:
            if trace:
                trace('listen')
            server.listen(1)
        if trace:
            trace('send_reply')
        if sock.sendto(reply, (phone, VIVO_DISCOVERY_PORT)) != len(reply):
            raise OSError
        if trace:
            trace('reply_sent')
        if server is not None:
            return receive_opening(server, phone, link, sender, trace=trace)
        return 'query_received > reply_sent'
    return 'no_query'


def run(phone, *, opening=False, trace=None):
    if trace:
        trace('route')
    link = route(phone, interfaces())
    # Never share the port with a PC service. By default only reserve it.
    with socket.socket() as guard, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        if trace:
            trace('reserve_tcp')
        if opening:
            bind_interface(guard, link.interface)
        guard.bind((link.address, 10191))
        if trace:
            trace('bind_udp')
        bind_interface(sock, link.interface)
        sock.bind(('', VIVO_DISCOVERY_PORT))
        if trace:
            trace('join_udp')
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                        socket.inet_aton(VIVO_DISCOVERY_GROUP) + socket.inet_aton(link.address))
        if not opening:
            print('45秒以内にスマホの「vivo 互传」を開き、Lab が表示されるか確認してください。')
            print('请在 45 秒内打开手机的「vivo 互传」，查看是否出现 Lab。无需点击或发送文件。', flush=True)
        return observe(sock, phone, link, server=guard if opening else None, trace=trace)


def main():
    print('anDrop vivo Lab 0.1 β')
    if sys.platform != 'darwin' or not sys.stdin.isatty() or not sys.stdout.isatty():
        return 'cancelled'
    print('信頼できる同じ Wi-Fi 上で、自分のスマホが PC を探したときだけ Lab として一度応答します。')
    print('仅在可信的同一 Wi-Fi 下使用。只向指定手机的电脑互传请求回复一次，不传输文件。')
    print('スマホの Wi-Fi の IPv4 を入力してください。入力は非表示です。空欄で中止。')
    phone = getpass.getpass('请输入手机 Wi-Fi 的 IPv4 地址（不显示，留空取消） ')
    if not phone:
        return 'cancelled'
    try:
        return run(phone.strip())
    except ValueError:
        return 'check_phone_ipv4_and_wifi'
    except PermissionError:
        return 'local_network_permission_denied'
    except (OSError, subprocess.SubprocessError):
        return 'network_unavailable_or_port_in_use'


if __name__ == '__main__':
    try:
        result = main()
    except (KeyboardInterrupt, EOFError):
        result = 'cancelled'
    print('anDrop vivo Lab 0.1 β | ' + result)
