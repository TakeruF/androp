# SPDX-License-Identifier: GPL-3.0-only
"""Replay a small, byte-pinned subset of the job89 synthetic cases against two source trees."""
import asyncio
from contextlib import contextmanager, redirect_stdout
import hashlib
import importlib.util
import io
import ipaddress
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline import HERE, ROOT, Datagrams, MemoryLoop, guard, require

BEFORE = ROOT / "build/xiaomi-beta2-audit/before/Sources"
CURRENT = ROOT / "Sources"
NAMES = ("lyra_channel lyra_receive lyra_transfer lyra_kcp lyra_discovery "
         "native_discovery vendor_lan engine network_routes").split()
BETA = "6089dfec981997e0f122f3f6337ef1d7a00e930105308c7959d348ea80c38309"
SAMPLES = "494bdb5b3925b10099211db6c1be1816e38eff15b7802b75261827679b89f906"


class Snapshot:
    """Load local modules directly from source, without reusing bytecode or the other tree."""
    def __init__(self, folder):
        self.folder = folder
        require(folder)
        require(*(folder / (name + ".py") for name in NAMES))
        self.files = {f.stem: f for f in folder.glob("*.py")}
        self.loaded = {}

    def find_spec(self, fullname, path=None, target=None):
        if fullname in self.files:
            return importlib.util.spec_from_loader(fullname, self)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        name = module.__name__
        path = self.files[name]
        module.__file__ = str(path)
        self.loaded[name] = path.read_bytes()
        exec(compile(self.loaded[name], str(path), "exec"), vars(module))

    @contextmanager
    def use(self):
        assert not self.files.keys() & sys.modules.keys()
        sys.meta_path.insert(0, self)
        try:
            with patch.object(sys, "_androp_xiaomi_beta", True, create=True):
                import engine, lyra_receive, lyra_kcp, vendor_lan, native_discovery, network_routes
                assert engine._xiaomi_beta() and set(vendor_lan.GROUPS) == {"lyra"}
                self.digest = hashlib.sha256(b"".join(self.loaded[n] for n in NAMES)).hexdigest()
                old = self.folder == BEFORE
                if old and self.digest != BETA:
                    raise SystemExit("Local before/Sources differs from the beta.1 reference")
                yield SimpleNamespace(engine=engine, rx=lyra_receive, kcp=lyra_kcp, lan=vendor_lan,
                                      native=native_discovery, routes=network_routes, old=old)
        finally:
            sys.meta_path.remove(self)
            for name in self.loaded:
                sys.modules.pop(name, None)


def fixtures():
    # Generate once. Pin length-delimited application messages and TXT packets
    # against the independent schema-check/job89 encodings, before either replay.
    with patch.object(sys, "path", [str(ROOT / "tests"), *sys.path]):
        import test_lyra_channel as t, test_lyra_wlan as w, test_lyra_kcp as k
    pb, apple = t.pb, t.APPLE_SERVICE
    phone = pb((2, b"11223344"), (5, 1), (6, b"Fixture"))
    request = pb((1, 1234), (2, phone), (3, 256), (5, 128))
    first = t.mesh(9, pb((2, pb((2, pb((1, 8), (2, 1), (3, request)))))))

    def sync(dest=apple, trust=48, local=1, maximum=False):
        body = pb((1, 15000), (2, trust), (4, dest), (5, b"" if maximum else None))
        inner = pb((1, 5), (6, body))
        if maximum:
            return t.logical(255, 0, 0xffffffff, inner)
        return t.logical(local, None, 9, inner, None)

    service = pb((2, apple), (4, 48), (5, 15000), (6, 128))
    frames = {
        "apple": sync(), "android": sync(t.SERVICE), "apple-maximum": sync(maximum=True),
        "apple-trust-16": sync(trust=16), "no-dest": sync(None), "slot-zero": sync(local=0),
        "early-service": t.logical(1, None, 9, pb((1, 1), (2, service)), None),
        "incomplete": sync()[:-1],
    }

    def pair(port=4660, medium=w.WLAN):
        extra = () if port is None else (w.CONNECT[:3] + port.to_bytes(2, "big"),)
        return (w.packet(answers=[w.response(w.CONNECT)]),
                w.packet(answers=[w.response(w.BITMAP, w.SERVICE, *extra, medium=(medium,))]))

    ads = {"128": pair(), "256": pair(medium=w.MEDIUM_256), "split": pair(None),
           "65534": pair(65534), "65535": pair(65535)}
    samples = [(first, msg) for msg in frames.values()] + list(ads.values())
    digest = hashlib.sha256(b"".join(len(b).to_bytes(4, "big") + b for pair in samples for b in pair))
    assert digest.hexdigest() == SAMPLES, "job89 synthetic input changed"
    ads["late-128"] = ads["128"]
    mac = pb((2, b"01020304"), (5, 14), (6, b"anDrop"))
    physical = pb((1, 1234), (2, mac), (3, 128))
    reply = t.mesh(9, pb((2, pb((2, pb((1, 8), (2, 2), (4, physical)))))))
    incoming = {}
    for name, msg in frames.items():
        replies = [reply]
        if name in ("apple", "android", "apple-maximum"):
            dest = t.SERVICE if name == "android" else apple
            slot, full = (255, 0xffffffff) if name == "apple-maximum" else (1, 9)
            body = pb((1, 10000), (2, 48), (4, dest), (5, b""))
            replies.append(t.logical(128, slot, full, pb((1, 5), (6, body)), None))
        incoming[name] = ((k.segment(0, first), k.segment(1, msg, una=1)), replies)
    return incoming, ads


def link(v):
    return v.routes.LANAddress("en102", "192.168.102.1", ipaddress.ip_network("192.168.102.0/24"))


class EndOfSample(BaseException):
    """Stop at the first read beyond the two frames, without providing any Auth input."""


async def receive(v, name, sample):
    packets, replies = sample
    loop, sock, local = asyncio.get_running_loop(), Datagrams(), link(v)
    loop.interfaces = lambda: [local]
    session = dict(id="01"*16, protocol="lyra", direction="receive")
    host = SimpleNamespace(session=session, destination=HERE, name="anDrop", scan_enabled=True,
                           trusted_only=False, _observer_sleep=False, reset=AsyncMock())
    host.update = v.engine.Engine.update.__get__(host)
    assert v.kcp.LyraListener(sock, local, {local.address})._opening(packets[0], sock.getpeername())
    kcp = v.kcp.LyraKCP(sock)
    queue = iter(packets)

    async def read():
        packet = next(queue, None)
        if packet is None:
            if name != "incomplete":
                raise EndOfSample
        else:
            kcp._input(packet)
        return await kcp.receive()

    capture = io.StringIO()
    stopped = False
    start = loop.time()
    with patch.object(v.rx, "interfaces", loop.interfaces), redirect_stdout(capture):
        try:
            await v.rx.receive(host, v.engine.emit, local, sock.getpeername()[0], "01020304",
                               SimpleNamespace(receive=read, send=kcp.send, close=kcp.close), session)
        except EndOfSample:
            stopped = True
    assert sock.fd == -1 and next(queue, None) is None
    host.reset.assert_awaited_once_with(session)
    events = [json.loads(line) for line in capture.getvalue().splitlines()]
    extra = [e["detail"][9:] for e in events if e.get("detail", "").startswith("lan_lyra_")]
    trace = [(e.get("state") if e["event"] == "transfer" else e.get("detail"),
              e.get("lan_step"), e.get("lan_outcome"), e.get("error_type"), e.get("failure_kind"))
             for e in events if not e.get("detail", "").startswith("lan_lyra_")]
    reached = name == "android" or (name in ("apple", "apple-maximum") and not v.old)
    assert stopped == reached
    assert [p[4] for p in sock.packets] == [82, 81, 82] + ([81] if reached else [])
    assert [p[24:] for p in sock.packets if p[4] == 81] == replies[:1 + reached]
    assert loop.time() - start == (15 if name == "incomplete" else 0)
    expected = [("verifying", None, None, None, None)] + [
        ("lan_trace", "lyra_" + stage, "start", None, None)
        for stage in ("kcp", "sync", "negotiate")]
    if reached:
        expected.append(("lan_trace", "lyra_key_agree", "start", None, None))
        result = "key_agree/start"
    else:
        timeout = name == "incomplete"
        error, kind = ("TimeoutError", "timeout") if timeout else ("OtherError", "other")
        end = ("timeout", None) if timeout else ("failed", error)
        expected += [("lan_trace", "lyra_negotiate", *end, kind),
                     ("receive_failed", None, None, error, kind), ("failed", None, None, None, None)]
        result = "negotiate/" + error
    assert trace == expected, (name, trace)
    detail = {"android": ["dest_android"], "apple-trust-16": ["dest_apple", "trust_mismatch"],
              "no-dest": ["dest_missing"], "slot-zero": ["slot_mismatch"], "incomplete": [],
              "early-service": ["before_logical_sync_service_request", "frame_mismatch"]}
    assert extra == ([] if v.old else detail.get(name, ["dest_apple"])), (name, extra)
    return result


async def picker(v, name, pair):
    loop = asyncio.get_running_loop()
    start = loop.time()
    when = 20 if name == "late-128" else 0
    local = link(v)
    loop.interfaces = lambda: [local]
    shown, codes, questions = [], set(), []
    host = SimpleNamespace(scan_diagnostic=codes.add)
    view = v.native.NativeDiscovery(host, v.engine.emit, lyra_only=True)

    def publish():
        for row in view.rows():
            target = view.select(row["id"])
            assert target and target.host == "192.168.102.2"
            shown.append((loop.time() - start, target.port))

    host.publish_peers = publish
    view._active["lyra"] = asyncio.current_task()

    def memory_socket(interface):
        assert interface == local
        sock = MagicMock()
        sock.__enter__.return_value = sock
        sock.incoming = iter(pair if loop.time() - start == when else ())
        return sock

    async def read(sock, size):
        raw = next(sock.incoming, None)
        if raw is None:
            await asyncio.Future()
        return raw, ("192.168.102.2", 5353)

    async def write(sock, data, target):
        assert data in v.lan.LYRA_PTR_QUERIES and target[1] == 5353
        questions.append(loop.time() - start)

    with (patch.object(v.lan, "interfaces", loop.interfaces),
          patch.object(v.lan, "_shared_udp", memory_socket), patch.object(loop, "sock_recvfrom", read),
          patch.object(loop, "sock_sendto", write),
          patch.object(v.native, "time", SimpleNamespace(monotonic=loop.time))):
        await view._listen("lyra")
    facts = {code.removeprefix("lan_lyra_") for code in codes}
    assert {"listening", "search"} <= facts and "unavailable" not in facts, (name, facts)
    assert questions and loop.time() - start == (20 if v.old else 120)
    expected = name in ({"128", "65534", "65535"} if v.old else {"128", "256", "65534", "late-128"})
    port = int(name) if name.startswith("655") else 4660
    assert shown == ([(when, port)] if expected else []), (name, shown)
    assert ("peer" in facts) == expected and ("no_peer" in facts) == (not expected or when > 0)
    if not (v.old and when):
        assert "connect_info" in facts and ("share_wlan" if expected else "share_service") in facts
    return "selectable" if shown else "empty"


async def main():
    old, current = Snapshot(BEFORE), Snapshot(CURRENT)
    for tree in (current, old):
        with tree.use() as version:
            if tree is current:
                incoming, ads = fixtures()
            tree.rows = {"receive/" + n: await receive(version, n, data) for n, data in incoming.items()}
            tree.rows.update({"picker/" + n: await picker(version, n, data) for n, data in ads.items()})
    for tree in (old, current):
        assert all(tree.files[n].read_bytes() == data for n, data in tree.loaded.items()), "source changed"
    print("case", "beta.1", "Sources", sep="\t")
    for name, result in old.rows.items():
        print(name, result, current.rows[name], sep="\t")
    print("PASS", len(incoming), "receive +", len(ads), "picker", old.digest[:12], current.digest[:12])


if __name__ == "__main__":
    if sys.argv[1:]:
        raise SystemExit("Expected no arguments")
    guard()
    asyncio.run(main(), loop_factory=MemoryLoop)
