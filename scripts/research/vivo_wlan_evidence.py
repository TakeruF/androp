# SPDX-License-Identifier: GPL-3.0-only
"""Recheck the X300 Pro manual PC consent path in the two original APKs.

Run with the directory containing the pinned PcSuite.apk and ConnBase.apk.
Only dexdump is executed. The assertions describe one branch in these builds,
not reachability from a Mac or the transport of a later file upload.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


EVIDENCE = json.loads(Path(__file__).with_name("rom-share-evidence.json").read_text())["vivo"]
PC = "com.vivo.pcsuite."
MODEL = PC + "connect.ConnectControlModel"
CB = "com.vivo.connbase."
CORE = "com.vivo.handoff.core."
LAN = CORE + "n5.u2"

# Offset within method in 16-bit DEX code units, not a decompiler line number.
# Check registers and branch targets as well as method calls. Merely finding
# "WLAN" in a build that supports several connection types is inconclusive.
PHONE = {
    PC + "PcSuiteApplication$f.onFoundService": {0xdc: "ConnectControlModel;.startConnect:"},
    MODEL + ".startConnect": {
        0x02: "util/k;.a:", 0x08: "return-void", 0xa2: ".rejectBusyConnect:",
        0xb7: ".rejectCloudBusyConnect:", 0xcd: "const/4 v4, #int 3",
        0xce: "{v1, v4}, Lcom/vivo/pcsuite/PcSuiteApplication;.B0:",
        0x173: ".isSameOpenId:", 0x1b8: "show wlan request dialog",
        0x1c3: "ConnectControlModel$10;.<init>:"},
    MODEL + "$10.run": {0x1b: "$10$2;.<init>:", 0x1e: "Li2/h;.z:", 0x23: "$10$1;.<init>:",
                        0x26: "Li2/h;.y:", 0x29: "Li2/h;.B:"},
    MODEL + "$10$1.onStatus": {0x02: "click reject button", 0x25: ".rejectConnect:"},
    MODEL + "$10$2.onStatus": {0x02: "click accept button", 0x1f: "ConnectControlModel;.b:"},
    MODEL + ".b": {0x01: "ConnectControlModel;.n:"},
    MODEL + ".n": {
        0x59: "const/4 v7, #int 3", 0x82: 'v3, "connect_type"',
        0x84: "{v2, v3, v7}, Landroid/content/Intent;.putExtra:", 0x9b: "PcSuiteObserver;.H:",
        0xa0: "util/v;.g:", 0xab: "if-nez v6, 00ba", 0xb6: "Handler;.postDelayed:",
        0xba: "ScanInfo;.getDeviceId:", 0xbe: "ConnectControlModel;.a:"},
    PC + "util.v.g": {0x0a: "ConnectivityManager;.getActiveNetworkInfo:", 0x10: "NetworkInfo;.isAvailable:"},
    MODEL + ".a": {0x1d: '"com.vivo.pcsuite.SERVICE"', 0x1f: "ConnectClient;.acceptConnection:"},
    PC + "PcSuiteApplication.B0": {0: "PcSuiteApplication;.m:I"},
    PC + "PcSuiteApplication.l": {0: "PcSuiteApplication;.m:I"},
    PC + "service.PcSuiteObserver.onEventMainThread": {
        0x2a: "const/4 v5, #int 3", 0x8c: "PcSuiteApplication;.l:", 0x8f: "move-result v2",
        0x98: 'v10, "WLAN"', 0x9a: "if-eq v2, v5, 00b7",
        0xb9: "{v2, v10}, Lcom/vivo/pcsuite/common/gson/ConnDetail;.setConnectType:"},
    # The service separately starts a TCP listener when needed. Controller
    # registration is not proof that the listener bound or accepted a file.
    PC + "service.PcSuiteObserver.onStartCommand": {
        0x08: '"connect_type"', 0x223: "LN1/g;.f:", 0x227: "if-nez v13, 0234",
        0x22b: "if-nez v13, 0234", 0x231: "LN1/g;.m:"},
    "N1.g.m": {0x9d: "HttpServerConnectInitializer;.<init>:", 0xa0: "ServerBootstrap;.childHandler:",
               0x124: "AbstractBootstrap;.bind:(I)"},
    PC + "common.netty.HttpServerConnectInitializer.<init>": {
        0xa4: "controller/DropUploadInfoController;", 0xa6: ".POST:",
        0xae: "controller/DropUploadController;", 0xb0: ".POST:"},
}

TRANSPORT = {
    # The incoming request retains the TCP socket and chooses channel 1.
    # There is also a failure return before the device service notification.
    LAN + ".u0": {
        0x02: "move-object/from16 v2, v21", 0x31: "const/4 v14, #int 1", 0x94: "move v0, v14",
        0xa3: "{v5, v0}, Lcom/vivo/connbase/connect/a;.J0:", 0xa6: "{v21}, Ljava/net/Socket;.getInetAddress:",
        0xb1: "{v5, v2}, Lcom/vivo/connbase/connect/a;.v1:", 0x116: "n5/u2;.h0:",
        0x11a: "if-nez v8, 0127", 0x126: "return-void", 0x1cb: "w4/t;.b:"},
    CB + "connect.a.J0": {0: "iput v1, v0, Lcom/vivo/connbase/connect/a;.r:I"},
    CB + "connect.a.r": {0: "iget v0, v1, Lcom/vivo/connbase/connect/a;.r:I"},
    CB + "connect.a.v1": {0: "iput-object v1, v0, Lcom/vivo/connbase/connect/a;.T:Ljava/net/Socket;"},
    CB + "connect.a.U": {0: "iget-object v0, v1, Lcom/vivo/connbase/connect/a;.T:Ljava/net/Socket;"},
    CB + "VivoConnectService.doSetAcceptConnection": {
        0x2d: "x4/f;.N:", 0x3e: "Connection session is null.", 0xb5: "VivoConnectService$19;.<init>:"},
    CB + "VivoConnectService$19.run": {0x29: "l5/c;.e:"},
    CORE + "l5.c.e": {0: "l5/c;.K:", 6: "m5/n;.e:"},
    CORE + "l5.c.K": {0x25: "connect/a;.r:", 0x2b: "const/4 v0, #int 1",
                      0x2c: "if-eq v2, v0, 0037", 0x37: "l5/c;.Q:"},
    CORE + "l5.c.Q": {4: "l5/e;.k:"},
    CORE + "l5.e.k": {0: "l5/e;.c:Lcom/vivo/handoff/core/n5/u2;"},
    # The PC service returns directly after scheduling the reply. It does not
    # fall through into the generic link negotiation in this method.
    CB + "PCDiscoveryManager.isPcSuiteConnect": {
        0: '"com.vivo.pcsuite.SERVICE"', 6: "if-nez v0, 001b", 0x1b: "const/4 v2, #int 1"},
    LAN + ".e": {
        0x60: ".isPcSuiteConnect:", 0x64: "if-eqz v1, 006f", 0x66: "connect/a;.U:()Ljava/net/Socket;",
        0x69: "move-result-object v8", 0x6a: "{v5, v3, v6, v7, v8}, Lcom/vivo/handoff/core/n5/u2;.f1:",
        0x6d: "goto/16 0143", 0x143: "return-void"},
    LAN + ".f1": {0x5e: "if-eqz v7, 0066", 0x62: "{v0, v6, v5, v4, v7}, Lcom/vivo/handoff/core/s6/g;.z:",
                  0x65: "goto 0070"},
    LAN + ".<init>": {0x77: "t6/b;.<init>:", 0x7a: "n5/u2;.i:Lcom/vivo/handoff/core/s6/g;"},
    CORE + "t6.b.z": {0x28: "{v3, v6}, Lcom/vivo/handoff/core/u6/c;.<init>:(Ljava/net/Socket;)",
                      0x4a: "ExecutorService;.execute:"},
    CORE + "u6.c.<init>": {0x41: "Socket;.getOutputStream:", 0x45: "u6/c;.a:Ljava/io/OutputStream;"},
    CORE + "u6.c.run": {0x125: "u6/c;.a:Ljava/io/OutputStream;", 0x147: "Ljava/io/OutputStream;.write:"},
}


def check_methods(lines, checks):
    """Each required set of instructions must be in one method, never across overloads."""
    missing = set(checks)
    remaining = None
    for line in lines:
        body = line.partition(b"|")[2]
        if body.startswith(b"["):
            method = body.partition(b"] ")[2].partition(b":")[0].decode(errors="replace")
            remaining = dict(checks[method]) if method in missing else None
        elif remaining:
            pos, _, text = body.partition(b": ")
            if not re.fullmatch(rb"[0-9a-f]{4}", pos):
                continue
            offset = int(pos, 16)
            if offset in remaining and remaining[offset].encode() in text:
                del remaining[offset]
                if not remaining:
                    missing.remove(method)
    if missing:
        raise ValueError("Missing DEX evidence for " + ", ".join(sorted(missing)))
    return sum(map(len, checks.values()))


def check_apk(path, tool, checks):
    expected = EVIDENCE["apks"][path.name]
    if path.stat().st_size != expected["bytes"] or hashlib.sha256(path.read_bytes()).hexdigest() != expected["sha256"]:
        raise ValueError("Unrecognized APK: " + path.name)
    with subprocess.Popen([tool, "-n", "-d", path], stdout=subprocess.PIPE) as proc:
        count = check_methods(proc.stdout, checks)
        if proc.wait():
            raise ValueError("Could not disassemble " + path.name)
    return count


def dexdump_path():
    tool = shutil.which("dexdump")
    if tool:
        return tool
    sdk = Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or Path.home() / "Library/Android/sdk")
    return max((sdk / "build-tools").glob("*/dexdump"), default=None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--dexdump", default=dexdump_path())
    args = parser.parse_args()
    if not args.dexdump:
        parser.error("Pass --dexdump from Android SDK build-tools")
    for apk, checks in (("PcSuite.apk", PHONE), ("ConnBase.apk", TRANSPORT)):
        count = check_apk(args.folder / apk, args.dexdump, checks)
        print(f"{apk}: {count} instructions matched in {len(checks)} methods")
    print("X300 Pro static evidence: manual WLAN approval, response on the incoming socket when present.")
    print("Separate TCP upload handlers registered in code. No device, pairing or transfer was tested.")
