# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic control and KCP interop. Each pipe is a separate, bounded unit test."""
import asyncio
from contextlib import contextmanager
import io
import ipaddress
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
from types import SimpleNamespace
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline import ROOT, Datagrams, MemoryLoop, build_peer, guard

WORD = struct.Struct(">I")
OFFSET = 0x1_0000_0001
raises = TestCase().assertRaises


def block(raw):
    return WORD.pack(len(raw)) + raw


def read(stream, limit=65535):
    size, = WORD.unpack(stream.read(4))
    assert size <= limit
    data = stream.read(size)
    assert len(data) == size
    return data


@contextmanager
def peer(*args):
    with subprocess.Popen([str(BIN), *args], cwd=BIN.parent, env={},
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def batch():
            packets = []
            while packet := read(proc.stdout):
                assert len(packets) < 128
                packets.append(packet)
            return packets

        sock = Datagrams()
        kcp = LyraKCP(sock)

        def exchange():
            proc.stdin.write(b"".join(map(block, sock.packets)) + block(b""))
            proc.stdin.flush()
            sock.packets.clear()
            return batch()

        signal.alarm(10)
        try:
            yield kcp, sock, batch(), exchange
            assert not sock.packets
            proc.stdin.close()
            assert proc.wait(timeout=3) == 0 and proc.stdout.read() == b""
        finally:
            signal.alarm(0)
            kcp.close()
            if proc.poll() is None:
                proc.kill()


class BeforeAgreement(Exception):
    pass


async def sync(case, expected):
    stages, details = [], []

    def stage(name):
        stages.append(name)
        if name == "lyra_key_agree":
            raise BeforeAgreement

    with peer("hyper", "sync-" + case) as (kcp, sock, packets, exchange):
        link = LANAddress("en102", sock.getsockname()[0], ipaddress.ip_network("192.168.102.0/24"))
        listener = LyraListener(sock, link, {link.address})
        assert listener._opening(packets[0], sock.getpeername())

        async def receive():
            nonlocal packets
            if not packets:
                packets = exchange()
            assert packets, "missing next sync"
            for packet in packets:
                kcp._input(packet)
            packets.clear()
            return await kcp.receive()

        accept = case in ("apple", "android", "max")
        with raises(BeforeAgreement if accept else channel.LyraChannelError) as caught:
            await channel.LyraChannel.accept(
                SimpleNamespace(send=kcp.send, receive=receive), name="Fixture",
                device_id="00000002", bundle_id="com.takeruf.anDrop.test",
                on_stage=stage, on_diagnostic=details.append)
        assert stages == ["lyra_sync", "lyra_negotiate"] + (["lyra_key_agree"] if accept else [])
        assert details == ["lan_lyra_" + code for code in expected], (case, details)
        if not accept:
            assert caught.exception.stage == "lyra_negotiate"
        for ack in exchange():
            kcp._input(ack)
        await kcp.drain()


def outgoing(n):
    files = [(5, channel.pb((1, f"資料{i}.txt".encode()), (2, 13),
                            (3, f"tag{i}".encode()), (5, b"text/plain"))) for i in range(1, n+1)]
    return tx.business(1, 1, (1, 1), (2, b"Lab"), (3, b"job"), *files,
                       (7, b"android.intent.action.SEND"), (10, b"com.takeruf.anDrop.test"))


async def control(mode, case, n=1, *, early=False):
    with peer(mode, case, str(n)) as (kcp, sock, packets, exchange):
        async with tx.control(kcp) as stream:
            if case == "out":
                assert not packets
                await stream.request(outgoing(n))
                if n > 1:
                    assert len(sock.packets) > 1
                    sock.packets.reverse()
                for packet in exchange():
                    kcp._input(packet)
                await kcp.drain()
                return
            assert packets and (n == 1 or len(packets) > 1)
            for packet in reversed(packets):
                kcp._input(packet)
            assert len(sock.packets) == len(packets) and all(p[4] == 82 for p in sock.packets)
            assert not exchange(), "only KCP ACKs expected"
            if case == "offer":
                offer = await stream.message(1)
                assert offer.version == 1 and offer[2] == b"Lab"
                assert len(offer[5]) == n
                if n > 256:
                    with raises(ValueError):
                        rx.manifest(offer)
                    return
                request, job, files, size = rx.manifest(offer)
                assert (request, job, len(files), size) == (1, b"job", n, 13*n)
                for i in range(1, n+1):
                    file = files[f"tag{i}".encode()]
                    assert (file.name, file.size, file.mime) == (f"資料{i}.txt", 13, "text/plain")
                return offer
            if case == "complete":
                return await stream.message(7)
            if case == "cancel":
                with raises(tx.Declined):
                    await stream.message(1)
            elif case == "stream" and early:
                with raises(ValueError):
                    await stream.message(1)
            elif case == "stream":
                data = await stream.receive(3)
                assert (tx.number(data, 1), tx.number(data, 2, 4)) == (1, 13)
                assert (tx.value(data, 4).decode(), tx.value(data, 5)) == ("資料1.txt", b"tag1")
            else:
                raise AssertionError(case)


def vector(op, key, data):
    result = subprocess.run([str(BIN), op], input=key + block(data), cwd=BIN.parent, env={},
                            stdout=subprocess.PIPE, check=True, timeout=10)
    buf = io.BytesIO(result.stdout)
    records = []
    while buf.tell() < len(result.stdout):
        records.append(read(buf, 300000))
    return records


async def chunks():
    for n in (0, 1, 13, 65536, 262144):
        key = os.urandom(16)
        data = (bytes(range(256)) * ((n + 255) // 256))[:n]
        incoming, = vector("encode", key, data)
        outgoing = tx.encode_chunk(AESGCM(key), 83, OFFSET, data)

        async def parse(wire):
            reader = asyncio.StreamReader()
            reader.feed_data(wire)
            reader.feed_eof()
            decoded = await tx.read_chunk(reader, AESGCM(key), 83, OFFSET)
            assert reader.at_eof()
            return decoded

        assert await parse(incoming) == data
        assert vector("decode", key, outgoing) == [b"ok", data]
        if n == 13:
            with raises(asyncio.IncompleteReadError):
                await parse(incoming[:-1])
            # A changed record must fail authentication in either direction.
            def changed(wire):
                return wire[:-1] + bytes([wire[-1] ^ 1])
            with raises(InvalidTag):
                await parse(changed(incoming))
            assert vector("decode", key, changed(outgoing)) == [b"invalid-tag"]


async def main():
    for case, detail in (("apple", ["dest_apple"]), ("android", ["dest_android"]),
                         ("max", ["dest_apple"]), ("networking", ["dest_networking"]),
                         ("trust", ["dest_apple", "trust_mismatch"])):
        await sync(case, detail)
    print("HyperClix KCP: 3 sync replies up to key agreement, 2 negotiation rejections")
    for mode, name in (("hyper", "HyperClix"), ("neko", "NekoDrop")):
        offer = await control(mode, "offer")
        for n in (256, 257):
            await control(mode, "offer", n)
        for n in (1, 256):
            await control(mode, "out", n)
        await control(mode, "stream")
        await control(mode, "stream", early=True)
        finish = await control(mode, "complete")
        assert not finish and rx._completion_id(offer, finish) == 1
        if mode == "hyper":
            await control(mode, "cancel")
        print(name, "KCP: offers both ways 1/256, reject 257 and early stream, match stream and tag 7"
              + (", cancellation" if mode == "hyper" else ""))
    await chunks()
    print("NekoDrop chunks: 5 lengths both ways, changed and incomplete records rejected")


def deadline(*_):
    raise TimeoutError("test peer stalled")


if __name__ == "__main__":
    if sys.argv[1:]:
        raise SystemExit("Expected no arguments")
    signal.signal(signal.SIGALRM, deadline)
    with build_peer() as BIN:
        guard(BIN)
        sys.path.insert(0, str(ROOT / "Sources"))
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        import lyra_channel as channel
        import lyra_receive as rx
        import lyra_transfer as tx
        from lyra_kcp import LyraKCP, LyraListener
        from network_routes import LANAddress
        asyncio.run(main(), loop_factory=MemoryLoop)
    print("PASS")
