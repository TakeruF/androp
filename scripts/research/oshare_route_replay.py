# SPDX-License-Identifier: GPL-3.0-only
"""Replay synthetic OShare advertisements through the local discovery code.

Does not open a scanner, connect to a device, or read external identifiers.
The formats model specific APK branches, not a capture or a compatibility list.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Sources"))
from engine import Engine, bu


def replay(service, version, flags, role):
    # Same neutral name and synthetic token for all branches. Rediscover the
    # same identity on a second endpoint to exercise peer_identifier as well.
    payload = f"112233445566-{role}--1-{version}-{flags}".encode("ascii")
    ad = SimpleNamespace(service_uuids=[bu(service), bu("3334")],
                         service_data={bu(service): payload, bu("3334"): b"Test device"},
                         local_name=None)
    with patch("engine.emit"):
        engine = Engine()
        engine.discovering = True
        for endpoint in ("endpoint-a", "endpoint-b"):
            engine.discovered(SimpleNamespace(address=endpoint), ad)
    first = next(iter(engine.peers.values()), {})
    return dict(service=service, version=version, flags=flags, role=role,
                candidate=bool(engine.devices), brand=first.get("brand"),
                kind=first.get("kind"), hints=sorted(engine.brand_hints),
                peersAfterTwoAddresses=len(engine.peers))


if __name__ == "__main__":
    # Minimum flag sets for a phone. 8182 is the separate NFC path.
    for profile, service, version, flags in (
        ("OPPO 17.2.36", "3333", 11, 9),
        ("OnePlus 16.8.46", "8181", 11, 9),
        ("realme 16.4.81", "3333", 8, 17),
        ("realme v11 control", "3333", 11, 17),
        ("NFC control", "8182", 8, 17),
    ):
        # The same APK can add 0x20 or 0x40 depending on its configuration.
        for extra in (0, 0x20, 0x40):
            for role in ("r", "sr", "s"):
                row = replay(service, version, flags | extra, role)
                print(json.dumps(dict(profile=profile, **row)))
