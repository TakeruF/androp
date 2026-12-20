# SPDX-License-Identifier: GPL-3.0-only
"""Shared synthetic transfer fixtures for isolated Union interoperability tests."""
import asyncio
import base64
import datetime
import hashlib
import ipaddress
import hmac
import secrets
import sys
import ssl
from pathlib import Path

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Sources"))
import engine


def fixture(large):
    if large:
        return "anDropBulk.bin", bytes(range(256)) * 16384 + b"end"
    return "anDropFixture.txt", b"anDropFixture"


class Session:
    """Union uses the raw ECDH result with CTR, unlike the 3333 LAN path."""
    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.public = base64.b64encode(self.private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()

    def shared(self, remote):
        public = serialization.load_der_public_key(base64.b64decode(remote, validate=True))
        if not isinstance(public, ec.EllipticCurvePublicKey) or public.curve.name != "secp256r1":
            raise ValueError("Unexpected curve")
        return self.private.exchange(ec.ECDH(), public)

    def crypt(self, remote, data):
        key = self.shared(remote)
        transform = Cipher(algorithms.AES(key), modes.CTR(b"0102030405060708")).encryptor()
        return transform.update(data) + transform.finalize()


def tls(root, address):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "anDrop Lab")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(address))]), critical=False)
            .not_valid_before(now-datetime.timedelta(minutes=1))
            .not_valid_after(now+datetime.timedelta(hours=1)).sign(key, hashes.SHA256()))
    (root/"cert").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (root/"key").write_bytes(key.private_bytes(serialization.Encoding.PEM,
                            serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(root/"cert", root/"key")
    return context, cert.fingerprint(hashes.SHA256())


async def serve(root, filename, contents, handover, *, host="127.0.0.1", bearer=None, alias=None):
    if host != "127.0.0.1" and (not engine.private_ipv4(host) or not bearer):
        raise ValueError("LAN test requires a private address and authentication")
    if (filename, contents) not in (fixture(False), fixture(True)):
        raise ValueError("synthetic fixtures only")
    path = root/filename
    path.write_bytes(contents)
    archive = root/"archive.zip"
    size = await engine.create_archive([path], archive)
    task = secrets.token_hex(12)
    done = asyncio.get_running_loop().create_future()
    offered = False
    downloaded = False

    connected = requested = False

    def authorize(request):
        if bearer and not hmac.compare_digest(request.headers.get("Authorization", "").encode(),
                                              ("Bearer " + bearer).encode()):
            raise web.HTTPForbidden()

    async def control(request):
        nonlocal offered, connected
        authorize(request)
        if connected:
            raise web.HTTPConflict()
        connected = True
        ws = web.WebSocketResponse(max_msg_size=4096)
        await ws.prepare(request)
        await ws.send_str(engine.wire("action", 0, "versionNegotiation", {"version": 1, "versions": [1]}))
        async for msg in ws:
            kind, index, action, payload = engine.parse_wire(msg.data)
            if (kind, index, action) == ("ack", 0, "versionNegotiation") and not offered:
                offered = True
                await ws.send_str(engine.wire("action", 1, "sendRequest", {
                    "taskId": task, "id": task, "senderId": "1122", "senderName": "anDropLab",
                    "fileName": path.name, "mimeType": "text/plain", "fileCount": 1,
                    "totalSize": size}))
                print("offer sent", flush=True)
            elif (kind, action) == ("action", "status") and payload.get("taskId") == task:
                await ws.send_str(engine.wire("ack", index, "status"))
                if not done.done():
                    done.set_result(payload.get("type"))
                break
        return ws

    async def download(request):
        nonlocal downloaded, requested
        authorize(request)
        if requested or not offered or request.query.get("taskId") != task:
            raise web.HTTPForbidden()
        requested = True
        response = web.StreamResponse(headers={"Content-Type": "application/zip",
                                      "Content-Length": str(archive.stat().st_size)})
        await response.prepare(request)
        await engine.stream_archive(response, archive, lambda *_: None)
        downloaded = True
        return response

    app = web.Application()
    app.router.add_get("/websocket", control)
    app.router.add_get("/download", download)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    try:
        context, pin = tls(root, alias or host)
        site = web.TCPSite(runner, host, 0, ssl_context=context)
        await site.start()
        port = runner.addresses[0][1]

        await handover(port, pin)
        result = await asyncio.wait_for(done, 60)
        if result == 3 and not requested:
            print("rejection confirmed, no download")
            return False
        if result == 1 and downloaded:
            print("download acknowledged", size, hashlib.sha256(contents).hexdigest())
            return True
        raise ValueError("unexpected status or incomplete download")
    finally:
        await runner.cleanup()
