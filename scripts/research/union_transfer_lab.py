# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic files only. Run with the isolated, loopback-only CatShare emulator build.

The virtual controller supplies BLE service data that CoreBluetooth cannot
publish directly. ADB forwarding and the emulator host alias replace Wi-Fi
Direct. Neither substitution is a production route.
"""
import argparse
import asyncio
import base64
import hashlib
import json
import secrets
import tempfile
from pathlib import Path

from bumble import gatt, hci
from bumble.core import AdvertisingData
from bumble.device import Device
from bumble.transport import open_transport
from union_netsim import UNION, probe
from union_fixture_server import Session, fixture, serve
import engine

PORT = 38627


async def send(root, filename, contents, reject):
    async def virtual(port, _pin):
        async def handover(status, characteristic):
            if status.get("state") != 0:
                raise ValueError("busy")
            session = Session()
            fields = {"ssid": "DIRECT-ab-Lab", "psk": "test-fixture", "mac": "02:00:00:00:00:00"}
            offer = {k: base64.b64encode(session.crypt(status["key"], v.encode())).decode()
                     for k, v in fields.items()}
            offer.update(id="1122", key=session.public, port=port)
            await characteristic.write_value(json.dumps(offer).encode(), with_response=True)
            print("9953 written to virtual receiver", flush=True)

        await probe(handover)
    if await serve(root, filename, contents, virtual) == reject:
        raise ValueError("unexpected decision")


async def receive(root, filename, contents):
    session = Session()
    ready = asyncio.get_running_loop().create_future()

    def handover(_, value):
        if not ready.done():
            ready.set_result(bytes(value))

    async with await open_transport("android-netsim:name=androp-lab") as transport:
        device = Device.with_hci("anDropLab", hci.Address("F1:10:00:00:00:43"),
                                 transport.source, transport.sink)
        char = gatt.Characteristic
        status = json.dumps({"state": 0, "key": session.public, "mac": "02:00:00:00:00:00"}).encode()
        device.add_service(gatt.Service("9955", [
            char("9954", char.Properties.READ, char.Permissions.READABLE, status),
            char("9953", char.Properties.WRITE, char.Permissions.WRITEABLE,
                 gatt.CharacteristicValue(write=handover))]))
        await device.power_on()
        token = secrets.token_bytes(2)
        adv = AdvertisingData([(1, b"\x06"), (7, UNION.bytes[::-1]),
                               (22, b"\xff\x01"+token+bytes(4))])
        response = AdvertisingData([(22, b"\xff\xff"+bytes(8)+token+b"anDropLab".ljust(16, b"\0")+b"\1")])
        await device.start_advertising(advertising_data=bytes(adv), scan_response_data=bytes(response))
        print("ready for virtual CatShare", flush=True)
        info = json.loads(await asyncio.wait_for(ready, 60))
        mac = session.crypt(info["key"], base64.b64decode(info["mac"], validate=True))
        if info["port"] != PORT or mac != b"02:00:00:00:00:00":
            raise ValueError("unexpected test session")
        print("9953 decoded", flush=True)
        receiver = engine.Engine()
        receiver.destination = str(root)
        state = {"central": "lab", "id": secrets.token_hex(16), "direction": "receive",
                 "count": 1, "local_address": "127.0.0.1"}
        receiver.session = state

        def emit(event, **values):
            if event == "transfer":
                print(values["state"], flush=True)
                if (values["state"] == "request" and values.get("name") == filename
                        and values.get("count") == 1 and values.get("total") == len(contents)):
                    receiver.decisions[state["id"]].set_result(True)
            elif event == "diagnostic" and values.get("detail") == "receive_failed":
                print("failed", values.get("phase"), values.get("error_type"))

        engine.emit = emit
        await receiver.receive(state, "127.0.0.1", PORT, None)
        if state.get("state") != "complete" or (root/filename).read_bytes() != contents:
            raise ValueError("fixture mismatch")
        print("received and verified", len(contents), hashlib.sha256(contents).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("send", "receive", "reject"))
    parser.add_argument("--large", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        params = (Path(tmp), *fixture(args.large))
        test = receive(*params) if args.operation == "receive" else send(*params, args.operation == "reject")
        asyncio.run(asyncio.wait_for(test, 100))
