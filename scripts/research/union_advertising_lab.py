# SPDX-License-Identifier: GPL-3.0-only
"""Simulate four packet layouts on netsim only. No physical radio or connection."""
import argparse
import asyncio

from bumble import hci
from bumble.core import AdvertisingData
from bumble.device import Device
from bumble.transport import open_transport

from union_netsim import UNION


async def run(seconds):
    # Advertising data order and packing on a physical Mac are unknown.
    flags = (1, b"\x06")
    service = (7, UNION.bytes[::-1])
    name = (9, b"anDrop")
    primary = (22, b"\x1e\x01\x11\x22" + bytes(4))
    response = (22, b"\xff\xff" + bytes(8) + b"\x11\x22" + b"anDrop".ljust(16, b"\0") + b"\x01")
    for index, (label, adv, scan) in enumerate([
        ("anDrop 8881", [flags, (3, b"\x81\x88"), (9, b"112233BanDrop")], []),
        ("UUID + short name", [flags, service, name], []),
        ("UUID + scan-response name", [flags, service], [name]),
        ("full synthetic", [flags, service, primary], [response]),
    ]):
        async with await open_transport(f"android-netsim:name=union-ad-{index}") as transport:
            device = Device.with_hci("Union Lab", hci.Address(f"F1:10:00:00:00:5{index}"),
                                     transport.source, transport.sink)
            await device.power_on()
            print(label, flush=True)
            await device.start_advertising(advertising_data=bytes(AdvertisingData(adv)),
                                           scan_response_data=bytes(AdvertisingData(scan)),
                                           advertising_interval_min=125, advertising_interval_max=125)
            await asyncio.sleep(seconds)
            await device.stop_advertising()
        await asyncio.sleep(0.5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, choices=range(3, 16), default=3)
    seconds = parser.parse_args().seconds
    asyncio.run(asyncio.wait_for(run(seconds), seconds * 4 + 20))
