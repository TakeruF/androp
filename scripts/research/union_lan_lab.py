# SPDX-License-Identifier: GPL-3.0-only
"""One synthetic send to a foreground anDrop Transfer Lab instance only."""
import argparse
import asyncio
import base64
import getpass
import hashlib
import hmac
import ipaddress
import json
import re
import sys
import tempfile
from pathlib import Path

if __package__:
    from .union_fixture_server import Session, fixture, serve
else:
    from union_fixture_server import Session, fixture, serve
from peer_metadata import UNION_UUID, classify_union_advertisement
from network_routes import lan_addresses


def uuid(short):
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


def matches(code, services, fields):
    tag = code[:4]
    raw = int(tag).to_bytes(2, "big")
    tail = b"anDropXfer".ljust(16, b"\0") + b"\1"
    kind = classify_union_advertisement(services, fields)
    if kind == "xiaomi":
        return (fields.get(uuid("011e")) == raw + bytes(4) and
                fields.get(uuid("ffff")) == bytes(8) + raw + tail)
    return (kind == "full" and fields.get(uuid("0000")) == b"01234567CD" + tail and
            any(fields.get(uuid(short)) == b"AB" + tag.encode() for short in ("0314", "038c")))


def encode(value):
    return base64.b64encode(value).decode()


class Pair:
    def __init__(self, code, status):
        if not re.fullmatch("[0-9]{12}", code) or status.get("transferLab") != 1 or (
            status.get("state") != 0 or status.get("mac") != "02:00:00:00:00:00"
        ):
            raise ValueError("unexpected test receiver")
        remote = status["key"]
        tag = hashlib.sha256(base64.b64decode(remote, validate=True)).digest()[:2]
        if int.from_bytes(tag, "big") % 10000 != int(code[:4]):
            raise ValueError("receiver changed")
        self.session = Session()
        shared = self.session.shared(remote)
        self.auth = hmac.digest(shared, b"transfer-lab-v1/" + code.encode(), "sha256")
        self.bearer = encode(hmac.digest(self.auth, b"channel", "sha256"))
        dummy = {"ssid": "DIRECT-ab-Lab", "psk": "test-fixture", "mac": "02:00:00:00:00:00"}
        self.fields = {k: encode(self.session.crypt(remote, v.encode())) for k, v in dummy.items()}

    def offer(self, host, port, pin):
        fields = dict(self.fields, host=host, port=port, pin=encode(pin))
        message = "|".join(str(v) for v in fields.values()).encode()
        fields.update(key=self.session.public, id="1122",
                      proof=encode(hmac.digest(self.auth, message, "sha256")))
        raw = json.dumps(fields, separators=(",", ":")).encode()
        if len(raw) > 512:
            raise ValueError("GATT offer too large")
        return raw


async def lab_service(client):
    # Android can publish several instances of 9955 on the same peripheral.
    # Never mix a read from one service with a write to another.
    services = [s for s in client.services if s.uuid == uuid("9955")]
    found = []
    for service in services:
        reads = [c for c in service.characteristics if c.uuid == uuid("9954")
                 and set(c.properties) == {"read"}]
        writes = [c for c in service.characteristics if c.uuid == uuid("9953")
                  and set(c.properties) == {"write"}]
        if len(reads) != 1 or len(writes) != 1:
            continue
        try:
            status = json.loads(await asyncio.wait_for(client.read_gatt_char(reads[0]), 6))
        except (TimeoutError, ValueError):
            continue
        if isinstance(status, dict) and status.get("transferLab") == 1:
            found.append((status, writes[0]))
    print(f"9955 services={len(services)} Transfer Lab={len(found)}", flush=True)
    if len(found) != 1:
        raise ValueError("expected one Transfer Lab service")
    return found[0]


async def run(code, virtual):
    if not re.fullmatch("[0-9]{12}", code):
        raise ValueError("12 digits required")
    host = "127.0.0.1" if virtual else next(
        (ip for ip in lan_addresses() if ipaddress.ip_address(ip).is_private
         and not ipaddress.ip_address(ip).is_link_local), None)
    if not host:
        raise RuntimeError("no local interface")
    target = "10.0.2.2" if virtual else host

    async def send(status, write):
        pair = Pair(code, status)

        async def handover(port, pin):
            await write(pair.offer(target, port, pin))
            print("9953 accepted", flush=True)

        with tempfile.TemporaryDirectory() as tmp:
            await serve(Path(tmp), *fixture(False), handover, host=host,
                        alias=target, bearer=pair.bearer)

    if virtual:
        from union_netsim import probe

        async def ready(status, characteristic):
            await send(status, lambda raw: characteristic.write_value(raw, with_response=True))

        # Force a long 9954 read and prepared/execute writes on 9953.
        await probe(ready, transfer_match=lambda services, fields: matches(code, services, fields),
                    mtu=185)
        return

    from bleak import BleakClient, BleakScanner
    from CoreBluetooth import CBManager
    from discovery import LiveScannerCoreBluetooth
    if CBManager.authorization() != 3:
        raise PermissionError("Bluetooth unavailable")
    found = {}

    def observe(device, adv):
        if matches(code, adv.service_uuids, adv.service_data):
            layout = next(name for key, name in (("011e", "Xiaomi"), ("0314", "vivo"), ("038c", "HONOR"))
                          if len(adv.service_data.get(uuid(key), b"")) == 6)
            found[device.address] = (device, layout)

    async with BleakScanner(detection_callback=observe, service_uuids=[UNION_UUID],
                            backend=LiveScannerCoreBluetooth):
        await asyncio.sleep(10)
    if len(found) != 1:
        raise RuntimeError("expected one matching receiver")
    device, layout = next(iter(found.values()))
    print(f"Transfer Lab detected · {layout}", flush=True)
    async with BleakClient(device, timeout=12) as client:
        status, write = await lab_service(client)
        await send(status, lambda raw: client.write_gatt_char(write, raw, response=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--virtual", action="store_true", help="Android emulator and loopback only")
    args = parser.parse_args()
    if not args.virtual:
        from CoreBluetooth import CBManager
        if CBManager.authorization() != 3:
            sys.exit("この実行元では Bluetooth が許可されていません。許可済みの環境で起動してください。")
    code = getpass.getpass("Transfer Lab code: ") if sys.stdin.isatty() else sys.stdin.readline()
    try:
        asyncio.run(asyncio.wait_for(run(code.strip().replace(" ", ""), args.virtual), 110))
    except Exception as exc:
        sys.exit("Transfer Lab failed: " + type(exc).__name__)
