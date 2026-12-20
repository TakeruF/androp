# SPDX-License-Identifier: GPL-3.0-only
"""Local test prerequisites, socketless asyncio and disposable Rust test build."""
import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
WORK = ROOT / "build/overnight-1219/job102"
NATIVE = ROOT / "build/native-13910"

if not __debug__ or not sys.dont_write_bytecode or not sys.flags.isolated:
    raise SystemExit("Use .venv/bin/python -B -I without -O")


def require(*paths):
    missing = [str(p.relative_to(ROOT)) for p in paths if not p.exists()]
    if missing:
        raise SystemExit("Missing local prerequisites (no download): " + ", ".join(missing))


def guard(peer=None):
    def audit(event, args):
        if event == "subprocess.Popen" and peer and args[0] == str(peer):
            return
        if event.startswith(("socket.", "subprocess.", "os.system", "os.exec",
                             "os.posix_spawn", "os.fork", "os.spawn")):
            raise RuntimeError("offline test blocked " + event)
        # Popen wraps the already-open pipe descriptors with io.open().
        if (event == "open" and not isinstance(args[0], int)
                and args[2] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC)):
            raise RuntimeError("unexpected write during test")

    sys.addaudithook(audit)


class MemoryLoop(asyncio.BaseEventLoop):
    """Provide only a virtual clock and one synthetic KCP descriptor."""
    def __init__(self):
        super().__init__()
        self.now = 0.0
        self._selector = self
        self.reader = None

    def time(self):
        return self.now

    def select(self, timeout):
        assert timeout is not None and 0 <= timeout <= 120, "unfinished memory peer"
        self.now += timeout
        return ()

    def _process_events(self, events):
        assert not events

    def add_reader(self, fd, callback):
        assert fd == 123456 and self.reader is None
        self.reader = callback

    def remove_reader(self, fd):
        assert fd == 123456 and self.reader is not None
        self.reader = None
        return True

    def run_in_executor(self, executor, fn, *args):
        # asyncio.to_thread in the picker and receiver may only see fixture links.
        assert executor is None and fn.args[0] is self.interfaces
        result = self.create_future()
        result.set_result(fn(*args))
        return result


class Datagrams:
    def __init__(self):
        self.packets = []
        self.fd = 123456

    def getpeername(self):
        return ("192.168.102.2", 18002)

    def getsockname(self):
        return ("192.168.102.1", 18001)

    def fileno(self):
        return self.fd

    def send(self, data):
        self.packets.append(data)
        return len(data)

    def close(self):
        self.fd = -1


# No persistent Cargo project, vendored sources or lockfile in the checkout.
MANIFEST = """
[package]
name = "lyra-interop"
version = "0.0.0"
edition = "2024"
publish = false

[[bin]]
name = "peer"
path = "peer.rs"

[dependencies]
aes-gcm = "=0.10.3"
anyhow = "=1.0.105"
base64 = "=0.22.1"
bytes = "=1.12.2"
# Error conversions expected by the upstream codec.
crypto-common = { version = "=0.1.6", features = ["std"] }
kcp = "=0.6.0"
prost = "=0.14.6"
rand = "=0.8.8"
tokio = { version = "=1.54.1", features = ["rt", "time", "io-util"] }

[build-dependencies]
cc = "=1.14.0"
prost-build = "=0.14.6"

[profile.dev]
debug = 0
incremental = false
strip = "none"
"""


@contextmanager
def build_peer():
    require(NATIVE)
    tools = NATIVE / "rust-kit/bin"
    reg = NATIVE / "cargo-cache/registry"
    hc = NATIVE / "HyperClix/crates"
    neko = NATIVE / "nekodrop"
    lyra = neko / "rust/crates/nekodrop-xiaomi/src/lyra"
    proto = neko / "app/client/Protocols/xiaomi"
    require(tools / "cargo", tools / "rustc", reg / "cache", reg / "index",
            *(hc / "hyperclix-core" / p for p in
              ("vendor/kcp/ikcp.c", "vendor/kcp/ikcp.h", "src/transport/kcp.rs")),
            *(hc / "hyperclix-proto/proto" / (p + ".proto") for p in ("lyra", "auth", "features", "mirror")),
            *(hc / "hyperclix-proto/src" / (p + ".rs") for p in
              ("wire", "messages/lyra/physical", "messages/lyra/logical", "messages/express", "messages/mishare")),
            proto / "features.proto", *(lyra / (f + ".rs") for f in
                                        ("express", "link", "transfer", "mod", "auth")))
    protoc = list(reg.glob("src/*/protoc-bin-vendored-macos-aarch_64-*/bin/protoc"))
    if len(protoc) != 1:
        raise SystemExit("Need exactly one cached macOS arm64 protoc in cargo-cache/registry/src")
    WORK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        root = Path(folder)
        cargo = root / "cargo"
        # Never let Cargo write usage metadata in the shared cache.
        for part in ("index", "cache"):
            shutil.copytree(reg / part, cargo / "registry" / part,
                            ignore=shutil.ignore_patterns("protoc-bin-vendored-*.crate"))
        for source in ("peer.rs", "build.rs"):
            shutil.copyfile(HERE / source, root / source)
        (root / "Cargo.toml").write_text(MANIFEST)
        env = dict(PATH=f"{tools}:/usr/bin:/bin", HOME=folder, TMPDIR=folder,
                   CARGO_HOME=str(cargo), CARGO_NET_OFFLINE="true", RUSTC=str(tools / "rustc"),
                   PROTOC=str(protoc[0]), CLANG_MODULE_CACHE_PATH=str(root / "modules"),
                   HC=str(hc), NEKO=str(lyra), NEKO_PROTO=str(proto))
        try:
            subprocess.run([str(tools / "cargo"), "build", "--offline", "--quiet", "-j2"],
                           cwd=root, env=env, check=True, timeout=180)
        except subprocess.CalledProcessError:
            raise SystemExit("Offline peer build failed. Check local crates, C compiler and sources.")
        yield root / "target/debug/peer"
