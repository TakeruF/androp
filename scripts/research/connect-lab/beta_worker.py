# SPDX-License-Identifier: GPL-3.0-only
"""PyInstaller hook for the beta only. Ordinary engine invocations pass through."""
import sys

sys._androp_vendor_beta = True

if sys.argv[1:] == ['--vendor-diagnosis']:
    import listener
    result = listener.main()
    if result == 'checked':
        # Exercise the actual embedded image helper and all three packaged
        # offer builders in the inherited sandbox. No peer or network needed.
        from trial_samples import samples
        from photo_preview import jpeg_thumbnail, png_thumbnail
        from huawei_nearby_probe import advertised_name
        from huawei_ccmp import opening_frame
        if (advertised_name(bytes.fromhex('0f65') + b'Phone') != 'Phone' or
                opening_frame(b'001122334455') != bytes.fromhex(
                    '7f80808094 818104 838c303031313232333334343535 858102 ce3e')):
            result = 'failed'
        from engine import send_status_issue, peer_platform_hint, LAN_STEPS, LAN_OUTCOMES, LOG_MIME, bu
        from types import SimpleNamespace
        from union_sender import UnionCandidates
        from peer_metadata import UNION_UUID
        from vivo_native import _response
        from vivo_connbase import pc_connection_reply, pc_connection_request, parse_connection_frame
        from vivo_request import VivoRequester, WLAN_PORT
        manual = pc_connection_request('02aabbccddee')
        opening = parse_connection_frame(manual, expected_id='02aabbccddee')
        if (len(manual) != 195 or opening.service != 'suite' or opening.event != 'request'
                or opening.has_port_hint or WLAN_PORT != 10191 or not callable(VivoRequester.request)):
            result = 'failed'
        from vivo_receive import receive_share
        from vivo_apple import classify_vivo_apple_ble
        from native_discovery import NativeDiscovery
        import asyncio
        from lyra_transfer import frame, parse_frame, integer, number
        from lyra_discovery import lyra_wlan_candidate
        from lyra_channel import LyraChannel, bundle_id
        from lyra_receive import LyraReceiver
        from lyra_kcp import LyraKCP
        async def verify_lyra():
            # Exercise both roles in the packaged Python runtime. No sockets
            # or Bonjour registrations are created by this offline check.
            left, right = asyncio.Queue(), asyncio.Queue()
            sender, receiver = await asyncio.gather(
                LyraChannel.open(SimpleNamespace(send=left.put, receive=right.get)),
                LyraChannel.accept(SimpleNamespace(send=right.put, receive=left.get)))
            await sender.send(frame(5, integer(1, 17), integer(2, 1)))
            return parse_frame(await receiver.receive())

        branch, fields = asyncio.run(verify_lyra())
        if (branch != 5 or number(fields, 1) != 17 or lyra_wlan_candidate(b'') is not None or
                not callable(LyraKCP.connect) or not callable(LyraChannel.open) or
                not callable(LyraReceiver.sync) or bundle_id() != 'com.takeruf.anDrop.beta'):
            result = 'failed'
        from honor_native import DiscoveryOrigin, signals
        from honor_discovery import mac_advertisement, discovery_request, discovery_response
        from honor_contact import HonorContact, classify_opening
        from honor_ble import Frame, encode_field
        opening = Frame(0, encode_field(1, b'\x04') + encode_field(3, b'020000000042')
                        + encode_field(240, b'fixture') + encode_field(243, b'fixture')
                        + encode_field(5, b'\x02')).encode()
        record = b'\x10\x0e\x80\x01' + bytes(6) + b'\x06' + bytes.fromhex('020000000042')
        same = DiscoveryOrigin.from_record(record)
        changed = DiscoveryOrigin.from_record(record[:-1] + b'\x43')
        from vivo_discovery import pc_search_packet, classify_picker_reply
        request, token = discovery_request(mac_advertisement())
        reply = discovery_response(token)
        query = pc_search_packet('02aabbccddee')
        if (not callable(NativeDiscovery.sync) or not callable(NativeDiscovery.searching)
                or signals(b'') or signals(request, token) != ('lan_honor_apple_query',)
                or not callable(HonorContact.accept) or len(reply) != 80
                or classify_opening(opening) != 'hello_extended'
                or same is None or classify_opening(opening, advertised=same) != 'hello_extended'
                or classify_opening(opening, advertised=changed) != 'origin_changed'
                or classify_opening(opening[:-1]) != 'unrecognized'
                or signals(reply) != ('lan_honor_apple_response',)
                or not query.startswith(b'M-SEARCH * HTTP/1.1\r\n') or classify_picker_reply(query) is not None):
            result = 'failed'
        vivo_adv = b'\x85\x6012abCF\x10\x04\x06Device\x04' + bytes(5)
        if (classify_vivo_apple_ble({2103: vivo_adv + b'\x01'}) != 'ble_vivo_apple_on'
                or classify_vivo_apple_ble({2103: vivo_adv + b'\x19'}) != 'ble_vivo_apple_on'
                or classify_vivo_apple_ble({2103: vivo_adv + b'\x18'}) != 'ble_vivo_apple_off'
                or classify_vivo_apple_ble({2103: vivo_adv + b'\x11'}) is not None):
            result = 'failed'
        from vivo_pc import manifest
        if (not callable(receive_share) or not pc_connection_reply('02aabbccddee', 'Mac').startswith(b'PAY_LOAD_1')
                or manifest(dict(id='demo', fileCount=1, totalSize=13, file=[dict(name='demo.txt', size=13)]))
                != ('demo', (('demo.txt', 13),), 13)):
            result = 'failed'
        candidates = UnionCandidates(ttl=10)
        device = SimpleNamespace(address='fixture')
        candidates.observe(device, SimpleNamespace(service_uuids=[UNION_UUID], service_data={
            bu('011e'): b'\x12\xab' + bytes(4),
            bu('ffff'): bytes(8) + b'\x12\xab' + b'Phone'.ljust(16, b'\0') + b'\1'}))
        rows = candidates.rows()
        if (len(rows) != 1 or candidates.select(rows[0]['id'])[0] is not device
                or not {'read_9954', 'service_9955'} <= LAN_STEPS or 'direct_only' not in LAN_OUTCOMES
                or not _response('Mac', '02aabbccddee').startswith(b'RESPONSE * HTTP/1.1\r\n')):
            result = 'failed'
        if ('receipt' not in LAN_STEPS or 'application/pdf' not in LOG_MIME or
                peer_platform_hint(['Dalvik/2.1.0 (Linux; U; Android 17; REDMI K90 Build/TEST)']) !=
                {'android_major': 17, 'peer_model': 'REDMI K90'} or
                peer_platform_hint(['Dalvik/2.1.0 (Linux; U; Android 17; PrivateName Build/TEST)']) !=
                {'android_major': 17}):
            result = 'failed'
        import honor_mta_formats, vivo_pc_formats, xiaomi_mta_formats
        for value, written, expected in (
                (True, True, 'send_status_invalid_type'), (1.0, True, 'send_status_invalid_type'),
                (1, False, 'send_status_early'), (1, True, None)):
            if send_status_issue({'taskId':'fixture','type':value}, 'fixture', body_written=written) != expected:
                result = 'failed'
        mixed = [(name, len(data)) for name, data in samples('mixed')]
        photo = samples('photo')[0][1]
        jpeg = jpeg_thumbnail(photo, max_side=200)
        png = png_thumbnail(photo, max_side=200)
        for profile, mime, preview in (
                (honor_mta_formats, '*', jpeg), (vivo_pc_formats, 'application/octet-stream', jpeg),
                (xiaomi_mta_formats, '*/*', png)):
            if (profile.offer_fields(mixed)['mimeType'] != mime or
                    profile.thumbnail_fields('fixture', preview).get('thumbnail_width') != 200):
                result = 'failed'
    print(result, flush=True)
    raise SystemExit(0)
