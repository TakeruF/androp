# anDrop Transfer Lab 0.2

## Pair Wi-Fi with anDrop 13907

For Android 12+ and an Apple Silicon Mac, use the same trusted private Wi-Fi. Exit the previous anDrop build. Open **Settings → Transfer tests → Start round trip** on the Mac. On Android tap **Pair Wi-Fi**, enter the displayed IP:port and 12 digits, and tap **Connect**. Compare the six digits on both devices before approving on Mac. Tap **Accept**, then **Send back**, then approve receipt on Mac. The final Android label is **Round trip · SHA-256 OK**. Keep the phone app open. To reject, choose **Reject**. A new attempt requires a new session. [中文步骤](../../vendor-beta.zh-CN.md)

Pair Wi-Fi uses a new TLS certificate with an IP subject alternative name. The 12 digits are the certificate digest prefix modulo 10^12. The phone pins the complete digest for subsequent requests. The first control connection consumes the session. The Mac accepts confirmation only for the active prompt. A one-use download ID over HTTPS delivers a ZIP containing the fixed 13-byte fixture. After the Mac approves the return, a bounded binary WebSocket frame carries the ZIP back. Mac validates the approved file list, CRC, SHA-256 and stored bytes, then removes the temporary copy. The phone retains the app-private fixture. No user file selection or vendor protocol handoff occurs. A successful test cannot establish manufacturer compatibility.

## Legacy BLE fixture mode

The remaining instructions refer only to the original three BLE layout buttons. Local Mac → Android experiment. This separate debug package is `com.takeruf.androp.transferlab`. Keep BLE Lab 0.5 and the stock share apps separate. The three buttons change the synthetic discovery layout. All three use the same receiver. No user files, real group credentials, Wi-Fi configuration changes, account access or uploads are needed.

## Run

1. Build with JDK 17, Gradle 9.4.1 on PATH, Android SDK 36 with Build Tools 36.0.0 and the dependencies cached locally. From the repository root run `scripts/research/union-android/transfer/build.sh`. Install `build/union-next/anDrop-Transfer-Lab-0.2-beta.apk` on your own test phone. No ADB connection is required for a physical test.
2. Connect the phone and Mac to the same trusted private LAN and enable Bluetooth. Select Xiaomi, vivo or HONOR and allow Nearby devices. Leave the screen open. The app stops on exit or after three minutes. Reopen for a fresh code.
3. From this repository on a Bluetooth-authorized Mac host run `.venv/bin/python scripts/research/union_lab_prompt.py vivo` with the selected label. The label is a reminder. Discovery checks the actual packet layout. Alternatively use `scripts/research/Transfer-Lab.command` from an authorized Terminal. The two launch contexts can have different Bluetooth permissions. A permission failure precedes the scan. Enter the 12 digits locally, never as a command argument.
4. When the phone shows the 13-byte offer, tap Accept or Reject within 60 seconds. Accept checks the ZIP entry, its size and exact contents, saves only `anDropFixture.txt` in app-private storage, reads it back and compares SHA-256. The success screen is `Saved · SHA-256 OK`. Repeating the test replaces that one synthetic file. Rejection leaves any previous file alone. Stop exits the app.

## Boundaries

The first four digits are a public tag computed from a fresh P-256 key. The final eight are a random single-session secret. The code, keys and endpoints are not printed. The scanner requires the synthetic advertisement, an unambiguous receiver, the dedicated status marker, and a matching public tag before writing. The marker is specific to the lab. On Android several services can share UUID 9955. The sender pairs the read-only 9954 and write-only 9953 in the same service instance, refusing ambiguous matches. A bad proof consumes the attempt.

The fixed dummy fields exercise the Union AES-CTR format. Never put real credentials in them. The authenticated host, port, TLS certificate hash and HMAC are lab extensions. The local listener authorizes one control channel and one task-specific download using a token derived from the shared secret. No Wi-Fi Direct group is created. This is a controlled transport test, with no production trust or compatibility claims.

## Repeat the virtual test

Use only a dedicated Android 16 or 17 ranchu emulator named anDropNext with an English UI, Bluetooth enabled, and no other virtual advertisers. Install a fresh APK with `adb -s emulator-5576 install -g build/union-next/anDrop-Transfer-Lab-0.2-beta.apk` after confirming the emulator name. Use a Python environment with the anDrop dependencies, Bumble 0.0.236, grpcio and protobuf.

```sh
ANDROID_SERIAL=emulator-5576 python scripts/research/union_transfer_smoke.py
```

The script checks rejection and an incorrect code before checking acceptance in all three layouts. Each successful case must reach the final Android screen and match the private file using run-as. The virtual transport uses Android netsim with an ATT MTU request of 185, Android's 10.0.2.2 alias and a host listener bound to loopback. The hardware test uses CoreBluetooth and the first active private LAN address selected by anDrop.
