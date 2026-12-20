# SPDX-License-Identifier: GPL-3.0-only
"""Read-only Union diagnostic for a single isolated Android netsim instance.

Use Python 3.11+ with the app's Python dependencies and bumble[android].
By default only scan. --read vivo explicitly selects a unique vivo profile
for one 9954 read. This may start the receiver's Wi-Fi Direct timer.
No pairing, GATT writes, notifications, or transfer. A ready result concerns
the status format only. The advertised brand is not proof of identity.
"""
import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Sources"))
try:
    from union_probe import UNION_UUID, _SUPPORTED, _candidate, _resolve, _status, _uuid
except ImportError:
    if __name__ != "__main__":
        raise
    print(json.dumps(dict(scan="dependencies_missing", check="idle")))
    sys.exit(1)


# Advertising Data types for incomplete/complete service lists and service data.
_LIST_WIDTH = {2: 2, 3: 2, 4: 4, 5: 4, 6: 16, 7: 16}
_DATA_WIDTH = {0x16: 2, 0x20: 4, 0x21: 16}


def _canonical(raw):
    if len(raw) == 2:
        return _uuid(raw[::-1].hex())
    if len(raw) == 4:
        return raw[::-1].hex() + "-0000-1000-8000-00805f9b34fb"
    return str(UUID(bytes=raw[::-1]))


class Scan:
    """Keep addresses and full candidate tuples in memory for this scan only."""

    def __init__(self):
        # "paired" indicates the two data records in one advertisement callback.
        self.report = dict(transport="android-netsim", anyCallback=False,
                           unionUUID=False, paired=False, candidates=[], check="idle")
        self.seen = {}

    def observe(self, event):
        self.report["anyCallback"] = True
        if len(self.seen) > 128:
            return
        uuids, fields = [], {}
        malformed = False
        for kind, value in event.data.ad_structures:
            if kind in _LIST_WIDTH:
                width = _LIST_WIDTH[kind]
                if not value or len(value) % width:
                    malformed = True
                uuids.extend(_canonical(value[i:i+width])
                             for i in range(0, len(value) - width + 1, width))
            elif kind in _DATA_WIDTH:
                width = _DATA_WIDTH[kind]
                if len(value) < width:
                    malformed = True
                    continue
                key = _canonical(value[:width])
                if key in fields:
                    malformed = True
                fields[key] = value[width:]
        if UNION_UUID not in uuids:
            return
        self.report["unionUUID"] = True
        if len(fields) < 2 and not malformed:
            return  # Never join primary and response from separate callbacks.
        if sorted(map(len, fields.values())) == [6, 27]:
            self.report["paired"] = True
        candidate = None if malformed else _candidate(
            SimpleNamespace(service_uuids=uuids, service_data=fields))
        address = event.address
        if self.seen.setdefault(address, candidate) != candidate:
            self.seen[address] = None

    def select(self, brand):
        seen, self.seen = self.seen, {}
        self.report["scan"] = "completed"
        if len(seen) > 128:
            self.report.update(scan="overflow", check="union_ambiguous")
            return None
        self.report["candidates"] = sorted(row[0] for row in seen.values() if row)
        if brand is None:
            return None
        if len(seen) > 1:
            self.report["check"] = "union_ambiguous"
        elif self.report["candidates"] != [brand]:
            self.report["check"] = "no_match"
        else:
            return next(iter(seen))
        return None


async def _read(peer, brand):
    await peer.request_mtu(512)
    services = await peer.discover_service("9955")
    mapped = [SimpleNamespace(uuid=_canonical(bytes(s.uuid)), characteristics=[])
              for s in services]
    if len(services) == 1:
        chars = await peer.discover_characteristics(["9953", "9954"], services[0])
        for char in chars:
            # ATT read / write request. Write without response alone is insufficient.
            props = [name for bit, name in ((0x02, "read"), (0x08, "write"))
                     if char.properties & bit]
            mapped[0].characteristics.append(SimpleNamespace(
                uuid=_canonical(bytes(char.uuid)), properties=props, source=char))
    result, status = _resolve(mapped, allow_lan=False)
    if status is None:
        return result
    return _status(await status.source.read_value(), brand)


async def _run(seconds, brand):
    # Import Bumble only here. No Bleak scanner, physical HCI or user-selected URI.
    from bumble import hci
    from bumble.device import Device, Peer
    from bumble.transport.android_netsim import open_android_netsim_transport

    scan = Scan()
    async with await open_android_netsim_transport("127.0.0.1:0,name=androp-probe") as t:
        device = Device.with_hci("anDrop Lab", hci.Address("F1:10:00:00:00:42"),
                                 t.source, t.sink)
        await device.power_on()
        device.on("advertisement", scan.observe)
        await device.start_scanning(active=True, scanning_phys=[hci.Phy.LE_1M])
        try:
            await asyncio.sleep(seconds)
        finally:
            device.remove_listener("advertisement", scan.observe)
            await device.stop_scanning()
        address = scan.select(brand)
        if address is not None:
            failure = "union_connect_failed"
            try:
                async with asyncio.timeout(20):
                    connection = await device.connect(address, timeout=8)
                    try:
                        failure = "union_read_failed"
                        scan.report["check"] = await _read(Peer(connection), brand)
                    finally:
                        await connection.disconnect()
            except TimeoutError:
                scan.report["check"] = "union_timeout"
            except Exception:
                scan.report["check"] = failure
    return scan.report


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid options. See --help.\n")


def main():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--seconds", type=int, default=20, choices=range(1, 61),
                        metavar="1..60")
    parser.add_argument("--read", choices=sorted(_SUPPORTED), help="select one exact brand")
    args = parser.parse_args()
    # Keep exception text, HCI traces and arbitrary device strings off the console.
    logging.disable(logging.CRITICAL)
    os.environ.pop("GRPC_TRACE", None)
    os.environ["no_grpc_proxy"] = "127.0.0.1"
    try:
        result = asyncio.run(asyncio.wait_for(_run(args.seconds, args.read), args.seconds + 35))
    except ImportError:
        result = dict(scan="dependencies_missing", check="idle")
    except TimeoutError:
        result = dict(scan="timeout", check="idle")
    except Exception:
        result = dict(scan="netsim_failed", check="idle")
    print(json.dumps(result, sort_keys=True))
    return int(result["scan"] != "completed" or result["check"] not in ("idle", "union_ready"))


if __name__ == "__main__":
    sys.exit(main())
