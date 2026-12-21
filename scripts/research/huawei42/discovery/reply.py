# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the Mac's HBN query handler and send its exact payload to the reference."""
import base64
import ipaddress
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import Mock, patch

from huawei_runtime import HuaweiRuntime, legacy_advertisement
from network_routes import LANAddress


MAC = "192.168.53.2"
PEER = "192.168.53.3"
NAME = "試験用 Mac"
ID = "synthetic-mac"
SUMMARY = bytes(range(20))


def offline(event, _args):
    if event.startswith("socket."):
        raise RuntimeError(f"Unexpected socket operation {event}")


def split_payload(packet, destination):
    address = destination.encode("ascii")
    path = b"\x8d\x02device_discover\xff"
    options = bytes([0x30 + len(address)]) + address + path
    assert len(address) < 13 and packet[:2] == b"\x50\x02"
    assert packet[4:].startswith(options)
    header = packet[:4 + len(options)]
    payload = packet[len(header):]
    assert payload.endswith(b"\0") and b"\0" not in payload[:-1]
    return header, payload


def mac_reply(*, implicit_host=False):
    query = legacy_advertisement(PEER, 33651, "synthetic-query", "Local query", MAC,
                                 discovering=True, nearby_summary=SUMMARY)
    header, payload = split_payload(query, MAC)
    fields = json.loads(payload[:-1]) | {"type": 14, "serviceData": ""}
    if implicit_host:
        # Uri-Port 5684 (option 7), then Uri-Path (option 11); no Uri-Host.
        header = query[:4] + b"\x72\x16\x34\x4d\x02device_discover\xff"
    query = header + json.dumps(fields, separators=(",", ":")).encode() + b"\0"
    assert "seqNo" not in fields and fields["mode"] == 1

    engine = Mock(name="engine", huawei_enabled=True, scan_enabled=True, trusted_only=False,
                  _observer_sleep=False, busy=False, discovering=False, brand_hints={})
    engine.name = NAME
    share = HuaweiRuntime(engine, None)
    share.enabled = True
    share.local = LANAddress("test", MAC, ipaddress.ip_network(MAC + "/24", strict=False))
    share.identity, share.listener, share.port = ID, object(), 33651
    share.emit = Mock()
    share._nearby_summary = SUMMARY
    with patch.object(sys, "_androp_vendor_beta", True, create=True):
        datagram = {"host": PEER, "local": MAC, "port": 5684, "data": base64.b64encode(query).decode()}
        if implicit_host:
            datagram["destination"] = MAC  # Simulated native UDP destination.
        share.datagram(datagram)
        assert not share.visible_peers() and not share._incoming_candidates(PEER)
        assert PEER not in share.incoming_queries
        direct = share.legacy_packet(PEER, discovering=False, onehop_reply=True)

    (sent,) = [call.kwargs for call in share.emit.call_args_list if call.args == ("huawei_datagram",)]
    assert sent["host"] == PEER
    packet = base64.b64decode(sent["data"], validate=True)
    assert packet[:2] == direct[:2] and packet[4:] == direct[4:]
    _, payload = split_payload(packet, PEER)
    fields = json.loads(payload[:-1])
    assert {"seqNo", "coapUri"}.isdisjoint(fields)
    assert (fields["type"], fields["mode"], fields["bType"], fields["capabilityBitmap"]) == (12, 10, 0, [256])
    return payload, fields


def probe(executable, payload):
    output = subprocess.run([executable], input=payload, capture_output=True, check=True, timeout=5)
    return json.loads(output.stdout)


def mixed_discovery(executable, expect_reply):
    # First a port-bearing existing discovery, then the same device's HBN query.
    # The fixture clock makes the interval deterministic; no packets leave the process.
    from test_huawei_hbn_discovery import HbnDiscovery, HOST, announce, mobile

    case = HbnDiscovery()
    case.setUp()
    try:
        case.search()
        service = "port:2468,"
        classic = mobile(mode=10, serviceData=service)
        query = announce(serviceData=service)
        first_fields = json.loads(classic.split(b"device_discover\xff", 1)[1][:-1])
        query_fields = json.loads(query.split(b"device_discover\xff", 1)[1][:-1])
        assert first_fields["deviceId"] == query_fields["deviceId"]
        assert first_fields["wlanIp"] == query_fields["wlanIp"] == HOST
        assert "seqNo" not in query_fields
        first = case.deliver(classic)
        assert [packet[:2] for _, packet in first] == [b"\x60\x00", b"\x40\x02"]
        case.clock.monotonic.return_value += 0.1
        second = case.deliver(query)
        assert bool(second) == expect_reply, second
        if second:
            (destination, packet), = second
            assert destination == HOST
            _, payload = split_payload(packet, HOST)
            fields = json.loads(payload[:-1])
            assert {"seqNo", "coapUri"}.isdisjoint(fields)
            row = probe(executable, payload)
            assert row["stored"] == 1 and row["report"] == 0 and row["serialize"] == 0, row
            found = row["found"]
            assert found == row["listed"] and found is not None, row
            assert (found["deviceId"], found["name"], found["deviceType"], found["mode"],
                    found["businessType"], found["capabilities"]) == (
                        fields["deviceId"], fields["devicename"], 12, 10, 0, [256])
            assert found["reservedInfo"]["wifiIpAddr"] == fields["wlanIp"]
            assert found["reservedInfo"]["extendServiceData"] == fields["extendServiceData"]
            print("mixed: HBN reply emitted; public reference callback and list match")
        else:
            print("mixed: HBN reply suppressed; no payload to pass to public reference")
    finally:
        case.doCleanups()


def main(executable, expect_mixed_reply):
    sys.addaudithook(offline)
    payload, fields = mac_reply()
    assert fields["devicename"] == NAME and fields["wlanIp"] == MAC
    assert json.loads(fields["deviceId"]) == {"UDID": ID}
    assert fields["extendServiceData"] == f"summary:{SUMMARY.hex().upper()},osType:2,nbVer:9,abl:8"

    cases = {
        "reply": (payload, socket.AF_INET, True, True),
        "missing-ip": ({k: v for k, v in fields.items() if k != "wlanIp"}, 0, False, True),
        "missing-extension": ({k: v for k, v in fields.items() if k != "extendServiceData"},
                              socket.AF_INET, True, False),
        "without-share-capability": (fields | {"capabilityBitmap": [128]}, socket.AF_INET, False, True),
    }
    for name, (body, family, visible, extension) in cases.items():
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode() + b"\0"
        row = probe(executable, body)
        assert row["parsedIpFamily"] == family, row
        assert row["stored"] == 1, row
        assert row["report"] == 0, row
        assert (row["serialize"] == 0) == (name != "missing-ip"), row
        if visible:
            expected_reserved = {"wifiIpAddr": MAC, "mode": 10, "hwAccountHashVal": "",
                                 "serviceData": fields["serviceData"]}
            if extension:
                expected_reserved["extendServiceData"] = fields["extendServiceData"]
            expected = {"deviceId": fields["deviceId"], "name": NAME, "deviceType": 12, "mode": 10,
                        "businessType": 0, "capabilities": [256], "reservedInfo": expected_reserved}
            assert row["found"] == row["listed"] == expected, row
        else:
            assert row["found"] is None and row["listed"] is None, row
        print(f"{name}: stored=1 found={int(visible)} wifiIpAddr={int(visible)} "
              f"extension={int(visible and extension)}")

    mixed_discovery(executable, expect_mixed_reply)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] not in ("suppressed", "emitted"):
        raise SystemExit("usage: reply.py PUBLIC_REFERENCE suppressed|emitted")
    main(str(Path(sys.argv[1]).resolve(strict=True)), sys.argv[2] == "emitted")
