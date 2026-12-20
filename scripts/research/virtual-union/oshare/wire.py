# SPDX-License-Identifier: GPL-3.0-only
"""Cross-check fixed test frames with the anDrop and OShare codecs, without sockets."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "Sources"))
from engine import WSMsgType, control_message, wire


def fixtures():
    yield wire("ack", 0, "versionNegotiation", {"version": 1, "threadLimit": 1})
    yield wire("ack", 0, "sendRequest")
    yield wire("action", 100, "status", {"taskId": "test-42", "id": "test-42", "type": 1, "reason": "ok"})
    yield wire("action", 101, "status", {"taskId": "test-42", "type": 3, "reason": "declined"})


def verify(encoded):
    raw = json.loads(base64.b64decode(encoded, validate=True))
    expected = [
        ("action", 0, "versionNegotiation", {"versions": [1]}),
        ("action", 0, "sendRequest", {"id": "test-42", "senderId": "sender-42", "senderName": "Lab",
                "fileName": "資料?.txt", "mimeType": "text/plain", "fileCount": 1, "totalSize": 13,
                "thumbnail_height": 0, "thumbnail_width": 0}),
        ("action", 100, "status", {"taskId": "test-42", "type": 1, "reason": "ok"}),
        ("action", 101, "status", {"taskId": "test-42", "type": 3, "reason": "user refuse"}),
    ]
    if not isinstance(raw, list) or len(raw) != len(expected):
        raise ValueError("Incorrect OShare frame count")
    for message, target in zip(raw, expected):
        parsed = control_message(SimpleNamespace(type=WSMsgType.TEXT, data=message), lambda *a, **k: None)
        if parsed != target:
            raise ValueError("Unexpected OShare frame for " + target[2])


def run(api, samples):
    marker = "INSTRUMENTATION_RESULT: frames="
    env = dict(os.environ, OSHARE_WIRE="1", WIRE_PYTHON=sys.executable)
    command = ["bash", str(HERE.parent / "oem.sh"), api, str(Path(samples).resolve()), "oshare"]
    result = subprocess.run(command, env=env, text=True, stdout=subprocess.PIPE)
    frames = []
    for line in result.stdout.splitlines():
        if line.startswith(marker):
            frames.append(line[len(marker):])
        else:
            print(line, flush=True)
    result.check_returncode()
    if len(frames) != 1:
        raise ValueError("Missing or duplicate OShare report")
    verify(frames[0])
    print("OShare 17.25.5 ↔ anDrop: 4 + 4 synthetic frames, including refusal")


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixtures"]:
        print(*fixtures(), sep="\n")
    elif len(sys.argv) == 3 and sys.argv[1] in ("36", "37"):
        run(*sys.argv[1:])
    else:
        raise SystemExit("wire.py 36|37 /path/to/local-samples")
