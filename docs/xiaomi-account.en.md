# Xiaomi same-account LAN transfers

[简体中文](xiaomi-account.md) · English

This feature uses a separate component, anDropMi, and is off by default. These versions include it:

| Version | anDropMi |
| --- | --- |
| 1.4.1 Beta, build 14153 and later | Included |
| anDrop Xiaomi Dev built locally with `build.py --xiaomi-dev` | Included |
| Stable versions up to 1.4.0, beta builds up to 14152 | Not included |

anDropMi is modified from parts of the community project [XiaomiInterconnect v0.1.0](https://github.com/YunZiA/xiaomi-interconnect/tree/652d13943ac0f30c24e37d1416797ce376a53195). That project is not an official Xiaomi SDK.

## Sign-in and discovery

1. In Settings, turn on Xiaomi account devices and click Sign in with Xiaomi. Scan the code with a phone signed in to your Xiaomi account and confirm. Signing in and registering the device need an internet connection.
2. Turn on Bluetooth on both devices and connect them to the same local network, where they can reach each other. The phone can stay visible to devices on the same account only. Bluetooth is used for discovery and to set up the connection. Files travel over the local network. This mode does not support Wi-Fi Direct.
3. After sign-in, anDrop pauses public Xiaomi discovery so that the same computer does not appear twice. When you turn the feature off or sign out, public discovery returns to your earlier receiving setting. Huawei Share and other channels are not affected.

## Sending and receiving

- **From the Mac** Choose a device marked Same account. You can send several non-empty local files at once. The originals are staged in the sandbox while sending and removed afterwards. This channel does not convert Live Photos.
- **From the phone** Choose the computer on the same account in Xiaomi Share. Every transfer needs confirmation on the Mac and is declined automatically after a timeout. Files are saved in Downloads. The automatic receiving, save folder and Photos import settings of other channels do not apply here.

## Device profile

The first sign-in uses tablet compatibility mode (type 4). To appear with an Apple computer icon, click Request MacBook certificate… and scan again with the same account. The component requests a separate type 14 certificate from Xiaomi. It verifies the account, certificate type, device profile and certificate chain before switching. The share sheet uses the fixed name “Mac mini”. Its appearance depends on the phone's system.

The two profiles are stored separately, and only one is active at a time. You can switch when no transfer is running. If the MacBook profile cannot start, the app tries to return to the tablet profile. Some system versions ask for a direct connection. Try tablet mode in that case.

## Privacy and signing out

The component contacts Xiaomi directly for QR sign-in. The sign-in code is used only while it is shown. Device profiles are stored in `Library/Application Support/anDrop/Mi` inside the app sandbox. Do not share this folder, the sign-in code or credentials.

Turning the feature off stops the component and keeps the profiles. Sign out on this Mac removes both local profiles and the component's records. Downloaded files and your online account are kept. You need to scan and register again afterwards.

## Building

You need macOS, Xcode 26 or later, Python 3.14, Git and stable Rust. An Apple Developer account or an existing anDrop app is not needed. Install the Python dependencies as described in [Building](building.en.md), then run:

```sh
.venv/bin/python build.py --xiaomi-dev
python3 scripts/check-sandbox.py 'build/anDrop Xiaomi Dev.app'
python3 tests/xiaomi/check.py
```

The first build downloads the SDK source at a pinned commit and the dependencies locked in Cargo.lock. To build the component offline, take `build/mi-upstream/` and `vendor/` from the complete anDropMi source archive on the release page and place them in the source folder.

Set `ANDROP_ENGINE_APP` to reuse the engine and icon of an existing anDrop app with the same build number and skip building the engine.

anDropMi is a separate child process that inherits the host sandbox and communicates with the main program through private pipes. No separate client is needed. Clipboard, screen casting, remote file management and cloud sync are not enabled in this integration.

## Licenses and source code

- **anDrop main program** GPL-3.0-only. The full text is `LICENSE` in the app.
- **anDropMi** AGPL-3.0-only. The full text is `Mi-AGPL.txt` in the app. The upstream authors are YunZiA and contributors. It was modified by marktiwnzhao and anDrop contributors on 2026-12-30. [NativeMi/CHANGES.md](../NativeMi/CHANGES.md) lists each change.
- **Rust dependencies** Licenses and copyright notices are in `ThirdPartyNotices/anDropMi` in the app.

Neither program comes with any warranty.

To get the source code of your version:

1. In the app, open About anDrop → Source Code…, or click Source Code… below the Xiaomi account settings, to go to the download page of that version. It offers the complete corresponding source of anDrop and anDropMi.
2. `Contents/Resources/Mi-source.zip` in the app contains the anDropMi code, the upstream SDK and build steps. It does not contain the source of the Rust dependencies.
3. `Contents/Resources/Source.json` records the commit and source digest of the build. Use it to check the downloaded source.

If you redistribute the app, include the license files and corresponding source.
