# SPDX-License-Identifier: GPL-3.0-only
"""Local BLE Lab 0.5 comparison using anDrop's existing macOS scanning backend.

Run with the project Python on a Mac already authorized for Bluetooth.
Print only scan-wide observations, never peripheral identifiers or raw bytes.
"""
import asyncio
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Sources"))
from peer_metadata import UNION_UUID, classify_union_advertisement

BASE = "0000{}-0000-1000-8000-00805f9b34fb"
PRIMARY = {"011e": "xiaomi", "0314": "vivo", "038c": "honor"}
RESPONSE = ("0000", "ffff")
LAB_NAME = b"anDropLab".ljust(16, b"\0")


class LabPass:
    def __init__(self):
        self.any_callback = self.union = self.response = False
        self.primary = set()
        self.pairs = {}
        self.without_uuid = set()

    def receive(self, _device, advertisement):
        self.observe(advertisement.service_uuids, advertisement.service_data)

    def observe(self, services, data):
        self.any_callback = True
        union = UNION_UUID in services
        self.union |= union
        short = [(key, data[BASE.format(key)]) for key in PRIMARY
                 if len(data.get(BASE.format(key), b"")) == 6]
        long = [(key, data[BASE.format(key)]) for key in RESPONSE
                if len(data.get(BASE.format(key), b"")) == 27
                and data[BASE.format(key)][10:] == LAB_NAME + b"\1"]
        self.response |= bool(long)
        self.primary.update(PRIMARY[k] for k, _ in short)
        if len(short) != 1 or len(long) != 1:
            return
        (key, a), (model, b) = short[0], long[0]
        if key == "011e":
            if a[2:] != bytes(4) or b[:10] != bytes(8) + a[:2]:
                return
        elif not re.fullmatch(b"AB[0-9A-F]{4}", a) or b[:10] != b"01234567CD":
            return
        name = PRIMARY[key] + "-" + model.upper()
        if union:
            self.pairs[name] = classify_union_advertisement(services, data)
        else:
            self.without_uuid.add(name)

    def summary(self):
        return dict(anyCallback=self.any_callback, unionUUID=self.union,
                    sixByteKeys=sorted(self.primary), sawLabResponse=self.response,
                    pairs=self.pairs, pairsWithoutUUID=sorted(self.without_uuid))


async def run():
    from CoreBluetooth import CBManager
    from bleak import BleakScanner
    from discovery import LiveScannerCoreBluetooth

    if CBManager.authorization() != 3:
        raise SystemExit("Bluetooth authorization unavailable for this host.")
    for label, filters in (("unfiltered", None), ("filtered", [BASE.format("3333"), UNION_UUID])):
        result = LabPass()

        async with BleakScanner(detection_callback=result.receive, service_uuids=filters,
                                backend=LiveScannerCoreBluetooth):
            print(label + " started", flush=True)
            await asyncio.sleep(20)
        print(json.dumps({label: result.summary()}, sort_keys=True), flush=True)


if __name__ == "__main__":
    asyncio.run(run())
