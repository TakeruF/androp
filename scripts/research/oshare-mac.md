# OPPO Mac channel interoperability

The experiment implements a single-file sender on loopback. It uses anDrop's
control-message codec and the locally installed O+Connect receiver as an
independent peer. It does not advertise, pair, or modify anDrop's normal
receiver. Do not expose this listener to a LAN. The random task ID is for
correlation only. A device-facing implementation needs an authorized agent
connection, endpoint binding and a user-confirmed transfer.

## Discovery boundary

On PLG110, OShare 17.25.5 maps the 8881 Apple scanner to 800. The common
62-byte scanner reads a single unsigned vendor byte at offset 23 and its
normalization table never maps it to 801. Changing the name or setting that
byte cannot select the Mac icon. See ble/impl/q.java and n9/b.java in the
local inspection of OShare.apk (SHA-256
cacb60d2bcb71c77598be766837ce6a3f923f5e2ac80af5fe84e2c744cd9fbc9).

MacTransferManager handles the connected agent's DisplayDevice, including
MACBOOK (11) and IMAC (12), and assigns Apple PC (801) locally. The Android
MacAgentManger.connect(ip) entry reports unsupported. Its MacProviderAgent
uses MacChannelService, app:oshare.mac.agent:1.0, channels 104 and 110.
The installed com.heytap.accessory 17.101.25 provides CoreService. Its
CONNECTIVITY permission is normal. That permission on Android does not
establish a Mac agent or a paired session.

O+Connect 17.100.10 has MacChannelService and app:oshare.mac.agent in
neon-bridge/index.node. Its daemon has oShareConsumer register, connect and
send callbacks. No registration from anDrop or 801 UI result was observed.
The concrete next check is a consented connection on the paired devices
correlating agent connection, DisplayDevice and the OShare UI before opening
the transfer channel. A local socket test cannot validate those steps.

## Reproduce on macOS

Run from the repository root. The first command needs no vendor binaries.
The second loads only the pinned local dylib, starts a one-shot receiver
with synthetic identifiers, and uses a random file and ephemeral TLS cert.
It does not send user files. The native client stages output in its own
macOS cache. The check removes only its byte-verified random output.

```sh
PYTHONPATH=Sources:tests .venv/bin/python -B -m unittest test_oshare_mac
PYTHONPATH=Sources .venv/bin/python -B scripts/research/check_oshare_mac.py
```

The installed client uses a base64 printable UUID in the upgrade request,
version 2 / protocolVersion 4, and an individual download per fileId.
The stored ZIP entry carries the fileId as raw JSON in its extra field.
The receiver acknowledges sendRequest, reports file status 101, then
task status 1. Only a matched task and completed body can succeed.
The test checks native TASK_SUCCESS and compares the 65,537 bytes before
explicitly disconnecting. The native client also emitted TRANSIT_FAILED
and TASK_FAILED during socket teardown after success. The check reports
these separately. Clean native teardown remains unresolved.

## Correlating model and registration evidence

On the arm64 O+Connect Service 17.100.10 inspected here,
`generate_device_type_task` calls `is_imac` at 0x1003c5ddc, selects 3
or 4 and stores the result at 0x1003c5ed0. `DeviceType::transform_to_model`
at 0x1003dc334 selects six-byte constants 93CA67 for 3 and 4D6B3B for 4.
The separate `get_macos_model` call feeds `set_model_id`. None of this
establishes which fields occur in a BLE advertisement. The diagnostic
limits model predictions to known MacBook and iMac family names. The
Android enum values 11 and 12 are expectations for comparison only.

Run the first command for the local profile, or the second with exactly
one authorized Android device and OShare already running. Open the share
picker on that device during the observation window. No pairing or
visibility settings are changed. Omitting --watch reads buffered entries
that may be stale. The diagnostic does not store raw log lines.

```sh
.venv/bin/python -B scripts/research/oshare_ptc.py
.venv/bin/python -B scripts/research/oshare_ptc.py --adb --watch 20
PYTHONPATH=tests:Sources .venv/bin/python -B -m unittest test_oshare_ptc
```

Compare a documented baseline and a run with an existing official session.
Record pairing state without removing credentials. Mac and Windows share
the agent-connected log. The Mac handler looks up a protocol ID first,
then falls back to a connected MacBook or iMac if the lookup misses.
A family match can be another nearby Mac. Verify device identity, the
actual icon, and data transfer separately. Missing logs are inconclusive.
