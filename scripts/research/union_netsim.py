# SPDX-License-Identifier: GPL-3.0-only
"""Exercise Union discovery against a single isolated Android emulator.

Uses only the local netsim controller. Standalone discovery is read-only.
The two transfer fixtures supply explicit callbacks for virtual GATT writes.
"""
import asyncio
import json
import sys
from pathlib import Path
from uuid import UUID

from bumble import hci
from bumble.core import AdvertisingData, UUID as BluetoothUUID
from bumble.device import Device, Peer
from bumble.transport import open_transport

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Sources"))
from peer_metadata import UNION_UUID, classify_union_advertisement

UNION = UUID(UNION_UUID)


async def probe(on_ready=None, *, transfer_match=None, mtu=512):
    async with await open_transport("android-netsim:name=androp-lab") as transport:
        device = Device.with_hci("anDrop Lab", hci.Address("F1:10:00:00:00:42"),
                                 transport.source, transport.sink)
        await device.power_on()
        found = asyncio.get_running_loop().create_future()

        def observe(event):
            if found.done():
                return
            values = event.data.get_all(AdvertisingData.SERVICE_DATA_16_BIT_UUID, raw=True)
            fields = [(int.from_bytes(v[:2], "little"), v[2:]) for v in values if len(v) >= 2]
            uuids = [v for kind in (6, 7) for v in event.data.get_all(kind, raw=True)]
            if not any(UNION.bytes[::-1] in v for v in uuids):
                return
            if sorted(len(v) for _, v in fields) == [6, 27]:
                found.set_result((event.address, sorted(fields, key=lambda item: len(item[1]))))

        device.on("advertisement", observe)
        await device.start_scanning(active=True, scanning_phys=[hci.Phy.LE_1M])
        try:
            address, ((code, primary), (model, response)) = await asyncio.wait_for(found, 12)
        finally:
            await device.stop_scanning()
        fields = {f"0000{k:04x}-0000-1000-8000-00805f9b34fb": v
                  for k, v in ((code, primary), (model, response))}
        classification = classify_union_advertisement([UNION_UUID], fields)
        result = {"anDrop": classification, "transport": "android-netsim", "union128": True,
                  "lengths": [len(primary), len(response)], "brandCode": code & 255,
                  "sameToken": primary[:2] == response[8:10],
                  "revision": response[26], "namePresent": bool(response[10:26].rstrip(b'\0'))}
        print(json.dumps(result), flush=True)
        connection = await device.connect(address, timeout=8)
        try:
            peer = Peer(connection)
            await peer.request_mtu(mtu)
            services = await peer.discover_service("9955")
            if len(services) != 1:
                raise ValueError("expected one Union service")
            chars = await peer.discover_characteristics(["9953", "9954"], services[0])
            status = [c for c in chars if c.uuid == BluetoothUUID("9954")]
            if len(chars) != 2 or len(status) != 1:
                raise ValueError("missing Union characteristics")
            data = json.loads(await status[0].read_value())
            print(json.dumps({"service9955": True, "handover9953": True, "status9954": True,
                              "idle": data.get("state") == 0, "hasKey": bool(data.get("key")),
                              "hasMacField": "mac" in data, "catShare": "catShare" in data}))
            if on_ready:
                if transfer_match is not None:
                    if not transfer_match([UNION_UUID], fields) or data.get("transferLab") != 1:
                        raise ValueError("expected dedicated Transfer Lab receiver")
                elif code != 0x01ff or response[10:26].rstrip(b"\0") != b"anDropLab" or not data.get("catShare"):
                    raise ValueError("unexpected test receiver")
                await on_ready(data, next(c for c in chars if c.uuid == BluetoothUUID("9953")))
        finally:
            await connection.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(probe(), 40))
    except Exception as error:
        sys.exit("Union lab failed: " + type(error).__name__)
