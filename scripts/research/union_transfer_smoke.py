# SPDX-License-Identifier: GPL-3.0-only
"""Run on the dedicated anDropNext AVD with a fresh Transfer Lab install only."""
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PACKAGE = "com.takeruf.androp.transferlab"


def adb(*args):
    return subprocess.check_output(["adb", *args], text=True, timeout=15)


def screen():
    xml = adb("exec-out", "uiautomator", "dump", "/dev/tty")
    doc = ET.fromstring(xml.partition("</hierarchy>")[0] + "</hierarchy>")
    return {n.get("text"): n.get("bounds") for n in doc.iter("node")
            if n.get("package") == PACKAGE and n.get("text")}


def click(label):
    for _ in range(3):
        bounds = screen().get(label)
        if bounds:
            x, y, right, bottom = map(int, re.findall(r"\d+", bounds))
            adb("shell", "input", "tap", str((x + right) // 2), str((y + bottom) // 2))
            return
    raise RuntimeError(f"Missing {label}")


def check(mode, action):
    print(mode, action, flush=True)
    adb("shell", "am", "start", "-S", "-W", "-n", PACKAGE + "/.MainActivity")
    click(mode)
    for _ in range(3):
        match = re.search(r"\d{4} \d{4} \d{4}", " ".join(screen()))
        if match:
            break
    if not match:
        raise RuntimeError("Transfer Lab did not begin advertising")
    code = match[0].replace(" ", "")
    if action == "Invalid":
        code = code[:-1] + str((int(code[-1]) + 1) % 10)
    command = [sys.executable, str(Path(__file__).with_name("union_lan_lab.py")), "--virtual"]
    with subprocess.Popen(command, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            proc.stdin.write(code + "\n")
            proc.stdin.close()
            for line in proc.stdout:
                print(line.rstrip(), flush=True)
                if "offer sent" in line:
                    if action == "Invalid":
                        raise RuntimeError("Invalid code reached WebSocket offer")
                    click(action)
            success = proc.wait(timeout=15) == 0
        finally:
            if proc.poll() is None:
                proc.terminate()
    expected = {"Accept": "Saved · SHA-256 OK", "Reject": "Rejected · no download",
                "Invalid": "Invalid handoff · reopen to retry"}[action]
    if success != (action != "Invalid") or expected not in screen():
        raise RuntimeError("Unexpected sender result or missing final screen")
    if action == "Accept":
        if adb("exec-out", "run-as", PACKAGE, "cat", "files/anDropFixture.txt") != "anDropFixture":
            raise RuntimeError("Saved file mismatch")
    elif "anDropFixture.txt" in adb("exec-out", "run-as", PACKAGE, "ls", "files"):
        raise RuntimeError("Unexpected file in app storage")
    print(expected, flush=True)


if __name__ == "__main__":
    if not (re.fullmatch(r"emulator-\d+", os.environ.get("ANDROID_SERIAL", "")) and
            adb("emu", "avd", "name").splitlines()[0] == "anDropNext" and
            adb("shell", "getprop", "ro.hardware").strip() == "ranchu"):
        sys.exit("Only the dedicated anDropNext emulator may run this test")
    if "anDropFixture.txt" in adb("exec-out", "run-as", PACKAGE, "ls", "files"):
        sys.exit("Use a fresh test install for the absence check")
    check("Xiaomi", "Reject")
    check("vivo", "Invalid")
    for layout in ("HONOR", "vivo", "Xiaomi"):
        check(layout, "Accept")
