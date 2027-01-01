# anDrop

**Send files between your Mac and a phone or tablet using its built-in compatible sharing feature.**

[简体中文](README.md) · English

> [!IMPORTANT]
> **Xiaomi Share is available in 1.4.0.** Compatibility varies by model and network. Some devices may not appear or may fail to transfer files. See the [compatibility table](docs/compatibility.en.md).
>
> On **HarmonyOS 4.2 and earlier**, users have also reported that their phone and Mac cannot find each other through Huawei Share. [See device test results](docs/testing.en.md)

[<img src="https://raw.githubusercontent.com/machiav3lli/oandbackupx/main/badge_github.png" alt="Get it on GitHub" height="60">](https://github.com/TakeruF/androp/releases/latest)

anDrop is a macOS menu bar app for sharing files. No prior connection to a vendor desktop app, extra phone app, account or USB cable is needed. File transfers stay on the local network. **Both devices need Bluetooth enabled and must connect to the same Wi-Fi network (the same LAN).**

**[Download anDrop](https://github.com/TakeruF/androp/releases/latest)** · [Usage and troubleshooting](docs/usage.en.md) · [Compatibility](docs/compatibility.en.md) · [Compatibility survey](https://docs.qq.com/form/page/DR2VPakpsTG1uUXFa) · [Privacy policy](https://takeruf.com/en/projects/androp/privacy)

> [!NOTE]
> **Help improve anDrop's device compatibility**
>
> As an independent developer, I have limited access to physical test devices. Whether anDrop works on your device or not, your feedback is welcome.
>
> [Device compatibility survey (Chinese)](https://docs.qq.com/form/page/DR2VPakpsTG1uUXFa)

**1.4.0 adds Xiaomi Share.** Send one file or a batch in either direction over the same Wi-Fi. Thanks to [@niu541412](https://github.com/niu541412) for helping us analyze the protocol, implement Xiaomi Share, troubleshoot issues, and test transfers on real devices! [Release notes](docs/releases/1.4.0.en.md)

**1.3.7: Send original file batches from Finder.** Choose Services → Send Originals with anDrop to send original photos, videos and other files, preserving their embedded capture dates and location metadata. See the [1.3.7 release notes](docs/releases/1.3.7.en.md).

**1.2.2** added Live Photo conversion and improved photo sharing. Convert Apple, Android/OPPO and Huawei moving-photo formats; receive OPPO Live Photo ZIPs as `.pvt` files without automatic Photos import. Photo sharing adds alternative provider-loading methods. URL and text sharing are unsupported. See the [1.2.2 release notes](docs/releases/1.2.2.en.md) for scope and remaining device checks.

Version 1.4.0 is available for **Apple Silicon Macs running macOS 14 or later**. The bundled binaries passed minimum OS checks. Physical macOS 14 testing is still pending. See the [validation record](docs/testing.en.md) for device coverage. The screenshots use fictional examples.

**1.2.0** adds official Huawei Share support, concurrent sends to different devices, recipient renaming/hiding from the context menu, and automatic update installation with notifications. It also improves photo receipt and trusted-device management. See the [release notes](docs/releases/1.2.0.en.md) and [test record](docs/testing.en.md). When upgrading from 1.0.0, re-enroll old trusted-device entries after successfully receiving a file; see the [1.1.0 upgrade notes](docs/releases/1.1.0.en.md).

## Install and get started

1. Download the `.dmg`, open it and drag **anDrop** into **Applications**.
2. Open anDrop and allow Bluetooth, Local Network, notifications and destination-folder access as needed. A paper-plane icon appears in the menu bar.
3. Enable compatible sharing on the other device and connect both devices to the same local Wi-Fi. Guest networks or networks that isolate devices may prevent transfers.

**We recommend quitting 鸿蒙星河互联 before using anDrop.** anDrop handles Huawei Share file transfers on its own and can replace 鸿蒙星河互联's file-sharing function, so the two apps do not need to run together. Coexistence remains experimental and may affect discovery or transfers. Finish any transfers in 鸿蒙星河互联 before quitting it. If anDrop detects 鸿蒙星河互联 running when a send or receive fails, a popup recommends quitting 鸿蒙星河互联 and trying again.

Fresh installations default to **Simplified Chinese**. Choose English or System Default in Settings → General. An existing language choice is preserved. Receiving is enabled while anDrop is running; quit to stop receiving. No main window needs to stay open. The Dock icon normally stays hidden; it remains visible while 鸿蒙星河互联 runs to improve Bluetooth discovery.

To send original photos, select one or more files in Finder, then choose **Services → Send Originals with anDrop** from the contextual menu. This passes the original files directly, preserving their encoded photo metadata and keeping paired images and videos as separate files. Choose a recipient in anDrop to start sending.

<img src="docs/images/finder-send-originals.png" alt="Send Originals with anDrop in the Finder Services menu (English system screenshot)" width="600">

Finder's ordinary Share menu can convert HEIC files before anDrop receives them. When using Share, choose **Options → Format → Current** to retain the format. See [Apple's Share menu guide](https://support.apple.com/guide/mac-help/mh40614/mac).

## App Sandbox and file access

Release builds use **App Sandbox** starting with 1.3.0. File access by the app, Finder Share extension and bundled transfer/Live Photo tools is limited to the app container, Downloads, and files or folders you explicitly select or authorize. To change the receive folder, grant access through the folder chooser in Settings; the app restores that access after relaunch.

Sandbox validation covers 4 MiB round trips with matching SHA-256 hashes on OPPO Pad 4 Pro and Huawei Pura 70 running HarmonyOS 7, actual Finder Share, custom-folder access restoration, legacy-data migration, and Sparkle update installation and relaunch. Upgrades preserve settings, trusted devices and transfer history. When upgrading from an older non-sandboxed version, reselect a custom receive folder to authorize it; the default Downloads folder needs no additional grant.

See [App Sandbox](docs/sandbox.en.md) for permissions and process boundaries, and the [validation record](docs/testing.en.md) for the scope of each check.

## See how it works

These are production app views with fictional device names, filenames, Computer Name and progress. They contain no real accounts, device records or transferred content.

### Mac → phone or tablet

Enable sharing and nearby visibility on the receiving device. You may need to temporarily select Everyone; some systems automatically expire this mode after a few minutes.

Select files in Finder, then **Share → anDrop**, or choose **Send Files** in the menu bar. A badge beside the manufacturer logo distinguishes phones, tablets and computers. Click a device to start sending immediately, then approve receipt on it. Other devices remain clickable: click another to send the same files there too, including while the first transfer is running. Right-click the device icon to choose **Rename Device** or **Hide from Candidates**. Names stay on this Mac. Restore hidden devices in **Settings → Devices → Hidden Devices → Manage**.

<img src="docs/images/recipients-en.png" alt="Mock recipient chooser with fictional phone, tablet and computer names, Huawei/HONOR/Xiaomi and other manufacturer logos, and device type badges" width="600">

The progress ring and percentage show sending progress. Preparing, waiting and connecting have separate states. Sent appears only after the recipient confirms completion. Clicking another window moves anDrop into the background while sending continues.

<img src="docs/images/sending-en.png" alt="Mock sending view with separate 42 and 68 percent progress rings for OPPO and Huawei recipients" width="600">

Before sending, Cancel dismisses the picker. Each recipient has independent progress, cancellation and retry. **Cancel All** stops active sends and pending retries. After every recipient succeeds, clicking outside dismisses the popup.

### Phone or tablet → Mac

1. Select files on the device, open its built-in compatible sharing feature and choose the Mac.
2. Accept in anDrop’s notification or menu bar. **Trusted devices are accepted automatically by default; this can be turned off in Settings → Transfers.**
3. Files go directly into **Downloads** by default. Duplicate names receive a numeric suffix; existing files are never overwritten and received files are not opened automatically.

Sends to different devices can run concurrently. Receiving remains exclusive. Compress folders first. Send files with identical base names in separate transfers.

### Settings

Click the paper plane in the menu bar and choose **Settings**. Press **⌘F** to search in English or Chinese, then select a result to jump to that setting. Use the arrows next to the page title to go back or forward.

Select a pane below to see a screenshot with sample data.

| Pane | Settings |
| --- | --- |
| [General](docs/images/settings-en.png) | Update checks and installation, Finder Share menu, language, Open at Login and notifications |
| [Transfers](docs/images/settings-transfers-en.png) | Receive scope, automatic acceptance, save folder, Photos import and clearing history |
| [Devices](docs/images/settings-devices-en.png) | Sharing name, trusted devices and hidden devices |
| [Help](docs/images/settings-help-en.png) | [Device compatibility](docs/compatibility.en.md), [compatibility survey (Chinese)](https://docs.qq.com/form/page/DR2VPakpsTG1uUXFa), diagnostics, bug reports, version, privacy policy, license and GitHub repository |
| [Developer](docs/images/settings-developer-en.png) | Build, transfer engine status, discovery and transfer log, diagnostics. Off by default. |

To trace a problem, enable **Developer Mode**, optionally select **Show device names and Bluetooth UUIDs locally**, then click **Start Recording**. Open the recipient picker to observe discovery, or reproduce an incoming transfer. Click **Stop** and **Export Redacted Log** to save the timeline. The log covers events visible to anDrop. P, C and T identify peripherals, centrals and transfers within the session. Hex values show known markers and flags. They do not represent a full radio capture.

For a full report, select **Developer → Enable All Diagnostics** before reproducing the issue. This includes raw control data by default. You can turn it off. Detailed reports are ZIP files and may include IP addresses and file names. **Preview Report** shows the recorded stages, devices, environment and full JSON report. It includes nearby device names and Bluetooth UUIDs. Review the file before sending the draft. The separate **Export Redacted Log** action still removes names and device IDs.

See [Diagnostics](docs/diagnostics.en.md) for detailed recording and vivo and HONOR compatibility tests.

**Automatically import pictures and videos to Photos** is off by default. Once enabled and authorized, anDrop removes successfully imported pictures, videos and Live Photos from the save folder. They remain in Photos. Other files and unsuccessful imports stay in the save folder.

## Receive scope and trusted devices

When the sender provides them, the confirmation window can show file names, sizes and a thumbnail of the first image. When you send images via OPPO Share or a compatible service, the selected device can request a thumbnail of the first image before accepting the transfer (up to 256 pixels on the longest side and 32 KiB). Previewing it does not require downloading the original.

Choose **Trusted Devices Only** or **Everyone** in the menu bar or Settings → Transfers. **Automatically accept from trusted devices** is on by default in both modes. Turn it off in Settings to approve each transfer. Untrusted devices always require approval in Everyone mode.

**This differs from AirDrop Contacts Only: untrusted devices may still see this Mac. Trusted Devices Only rejects their transfer requests; it does not hide anDrop.** See [discovery limits and receive filtering](docs/trusted-discovery.en.md).

In **Settings → Devices → Trusted Devices → Manage**, add devices from successful incoming transfers even when they are offline. New devices must first send a file to this Mac in Everyone mode. Rows show manufacturer artwork, a phone/tablet badge and a device name. Local identifier suffixes distinguish identical names. Remove trust or forget a device at any time.

<img src="docs/images/trusted-en.png" alt="Mock trusted-device management with manufacturer artwork and add, remove and forget controls" width="600">

The filter stores a hash of the protocol sender ID, so rotating Bluetooth addresses do not remove trust. Names and accounts do not authorize receipt. This is a self-reported ID, not cryptographic pairing or authenticated identity. After the control connection supplies the ID, unlisted senders are rejected before approval and before downloading files. Listed senders are accepted automatically when the setting is on; otherwise they require approval. Removing trust does not interrupt an already accepted transfer. Old UUID-only entries require one incoming transfer in Everyone mode and enrollment of the new record; matching a display name is not a safe migration.

Huawei devices can also be added: after updating, receive a file in Everyone mode, then add the device here. Huawei records use a SHA-256 fingerprint of the transfer public key, with proof of possession during each receive handshake. Names, IP addresses and discovery advertisements do not authorize receipt. This is local enrollment, not Huawei account pairing. If the key changes, receive and enroll again. Older Huawei history has no key and cannot be migrated automatically.

## Automatic updates

**Automatic checks and automatic installation are enabled by default.** anDrop checks GitHub Releases at launch and periodically afterward. Once an update is downloaded and its signatures are verified, anDrop installs it and restarts automatically, and a notification tells you which version was installed. Checks and restarts wait until transfers finish. With automatic installation off, a notification tells you when a new version is available.

Disable automatic checks or installation in Settings → General, or check manually from the menu bar. Updating needs access to GitHub; file sharing does not use a cloud service.

## Common questions

| What happened? | What to try |
| --- | --- |
| anDrop is missing from Finder’s Share menu | Open anDrop, click the paper plane in the menu bar, choose **Add anDrop to Finder’s Share Menu** and turn on anDrop in System Settings. You can also right-click a file and choose **Share → Edit Extensions…**. |
| The Mac cannot find a device | Unlock it, reopen sharing, enable Everyone visibility and check the Wi-Fi. Visibility may have expired. |
| A device remains listed briefly after becoming undiscoverable | It normally disappears about 10–11 seconds after its last Bluetooth advertisement. The Mac cannot read the other system’s visibility countdown. |
| Two devices show the same person’s name | Sharing names can come from an account. Use the badge and right-click the device icon to rename or hide it locally. For identical entries, initially make only one discoverable. |
| No notification appears | Check macOS notification and Focus settings. Approval and progress are also available in the menu bar. |
| Discovery or transfers fail while 鸿蒙星河互联 runs | Finish any 鸿蒙星河互联 transfers, quit 鸿蒙星河互联 and retry. anDrop handles Huawei Share file transfers on its own. Coexistence remains experimental. |
| Finder’s Share menu still shows the old icon | macOS may retain the old extension icon in its cache. Restart the Mac later; this does not prevent file transfers. |

Names and privacy: local device aliases allow **40 characters** and do not rename the phone or account. The Mac uses its system Computer Name by default; change the sharing name with the pencil in Settings → Devices, or leave it blank to restore the default. Nearby names allow **15 UTF-8 bytes** (typically 15 ASCII characters, or about 5 Chinese characters); transfer confirmations use the full sharing name. Nearby devices can see the advertised name. History stays on this Mac and can be cleared in Settings → Transfers. While 鸿蒙星河互联 runs, the nearby name temporarily becomes `A`.

## Logs and bug reports

After a transfer fails, choose **Show Logs** in its notification, or open **Settings → Help → Diagnostics & Bug Report**. Preview the report, reveal it in Finder, or choose **Report a Bug** to compose an email to `support@takeruf.com` with the log attached. Add reproduction steps and the other device’s model and OS version, then review and send it yourself. anDrop does not send reports automatically. If composing mail fails, attach the log manually.

Standard reports contain transfer stages, error codes, file types and count, device manufacturer and type, Mac/anDrop versions, and names and identifiers of Mac apps running when the transfer started and failed. They exclude file names, contents, device names, network addresses and credentials. Logs stay on this Mac, retaining up to 300 recent events, 20 failure snapshots and 10 exported reports. Older failures may have no detailed log. See [diagnostic fields and limitations](docs/diagnostics.en.md) for developers.

## Which devices work?

Reports of both successful and unsuccessful transfers are welcome: [Device compatibility survey (Chinese)](https://docs.qq.com/form/page/DR2VPakpsTG1uUXFa).

The Mutual Transfer Alliance is a cross-brand ecosystem used by Xiaomi, HONOR, OPPO, vivo and other manufacturers. **It is separate from Google Quick Share and is not an Android-wide standard.** See [HONOR’s official overview](https://www.honor.com/cn/support/content/zh-cn15883773/). Compatibility depends on model, region and software version. Alliance membership or a displayed logo does not establish anDrop compatibility.

| Device or feature | Current status |
| --- | --- |
| OPPO Find X9 Pro | Physically tested across multiple scenarios, including same-Wi-Fi transfers in both directions, with file hashes checked. |
| OPPO Pad 4 Pro | Physically tested across multiple scenarios, including discovery, tablet identification and same-Wi-Fi transfers in both directions. |
| HONOR | Models supporting both Huawei Share and Android mutual transfer (安卓互传) are a priority for upcoming physical validation. We plan to test discovery and bidirectional file transfers separately through both sharing methods. Availability depends on model and OS version; physical testing remains outstanding. |
| Redmi K90 Pro Max (Xiaomi Share 5.5.2) | The contributor verified single-file transfers both ways. Version 1.4.0 also supports batches. Set the receiver to Everyone. |
| Other Xiaomi devices, vivo and other brands/models | Compatibility issues remain. We have yet to verify transfers in both directions on these devices. |
| Apple Silicon Mac, macOS 27.0.1 | Tested development environment. Release targets macOS 14+. Physical macOS 14 and Intel testing remain outstanding; no Intel installer is provided in 1.4.0. |
| 鸿蒙星河互联 coexistence | Experimental. We recommend finishing any 鸿蒙星河互联 transfers and quitting it, then using anDrop for file sharing to avoid discovery or transfer conflicts. |
| Huawei Share | **Officially supported by anDrop on the same LAN. Test device: Huawei Pura 70 running HarmonyOS 7 (鸿蒙 7).** Three-file app transfers in both directions, Downloads receipt, duplicate-name receipt, and content verification passed. The phone is found while its screen is on, without opening its share sheet. The first transfer needs “Everyone” on the phone; afterwards “Devices shared with” also works. Transfers can be retried right after a cancel or dropped connection. Earlier physical checks passed bidirectional transfers with empty files, Japanese names and 8 MiB, including Downloads receipt and duplicate-name handling. Phone identity authentication, screen-off discovery, and Wi-Fi loss recovery remain under validation. See the [research record](docs/huawei-share-research.en.md). |
| Wi-Fi Direct, Google Quick Share | Not implemented. |

**Xiaomi Share trust** — Public Lyra sessions encrypt transfers, but accepting a file gives anDrop no way to verify the same device on a later connection. Guest transfers require approval and are blocked by Trusted Devices Only. [Xiaomi](https://hyperos.mi.com/continuity/abilities/ab0001) supports automatic acceptance on eligible devices signed in to the same account. Signing in to another Xiaomi app does not establish trust in anDrop.

**Optional Xiaomi sign-in (1.4.1 build 14141).** Open Settings → Transfers → Xiaomi Account → Link Account and review the PC registration prompt. On your phone, go to Settings → Xiaomi Account → Scan. Scan the QR code and confirm sign-in. anDrop verifies the device certificate and stores the registration in Keychain. On this beta, a phone or tablet that proves it belongs to the same account during an incoming transfer follows the trusted-device auto-accept switch. From the Mac, anDrop first tries to verify the selected device on the same Xiaomi account. If setup fails before the invitation, anDrop switches to guest mode. The phone or tablet decides whether to ask for confirmation. A declined or already submitted invitation is never retried automatically. Physical Xiaomi testing is pending. Unlinking removes the local record. Xiaomi may retain the PC on your account. Keep the QR code and sign-in links private.

Physical transfer results come from development testing, not a fresh test after every UI or packaging change. See [compatibility](docs/compatibility.en.md) and [validation records](docs/testing.en.md). Brand/category recognition does not identify the exact model.

Version 1.3.2 removes the former Huawei product limits (16 files; sending: 4 GiB per file / 16 GiB total; receiving: 16 MiB total), uses disk-backed receipt and opens one source file at a time during send preparation. DFile wire-format limits, available disk space and peer-device limits still apply. Large-batch Huawei-device stability remains unverified. See [validation notes](docs/huawei-unlimited-test.md).

## Build from source

Most users should download the DMG. Developers need Xcode 26 or later, Swift 6.2+ and Python 3.14. **Use Python and dependencies built for older macOS versions**, such as the official python.org installer. A local Homebrew Python may require a newer OS. The build checks every bundled Mach-O binary against the declared minimum.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
.venv/bin/python build.py
```

Output: `build/anDrop.app`. Local builds are ad-hoc signed by default; release builds use Developer ID. The build fetches a pinned, checksum-verified Sparkle framework. See [building, signing and releases](docs/building.en.md). Disabling macOS security features is not required.

<details>
<summary>Developers: tests, architecture and documentation images</summary>

```sh
.venv/bin/python -m unittest discover -s tests -v
swift test
python3 scripts/render-docs.py
```

- [All documentation and language conventions](docs/README.en.md)
- [Huawei Share physical-device research](docs/huawei-share-research.en.md)
- [Android/OPPO notification types](docs/android-file-type-research.en.md)
- [OPPO contacts and own-device research](docs/oppo-own-device-research.en.md)
- [Architecture and protocol boundaries](docs/architecture.en.md)
- [Detailed usage and troubleshooting](docs/usage.en.md)
- [Device identification](docs/device-identification.en.md)
- [Documentation image generation](docs/images/README.en.md)
- [Archived receive-panel prototype](Prototypes/ReceivePanel/README.en.md): source and standalone preview of the removed Control Center panel, excluded from release builds.

The repository is named **androp**; the app is named **anDrop**.

</details>

## License and affiliation

Project-authored source, documentation and app icons use **GPL-3.0-only**. Transfers within one Xiaomi account use anDropMi, a separate component modified from [XiaomiInterconnect](https://github.com/YunZiA/xiaomi-interconnect) under **AGPL-3.0-only**. Only some builds include it; see [Xiaomi same-account transfers (Chinese)](docs/xiaomi-account.md). Both come without warranty. The corresponding source of each release is free to download from its download page, which you can also open from About anDrop → Source Code…. Dependencies retain their own licenses. [Official manufacturer artwork](Resources/BrandLogos/README.en.md) retains its owners’ copyright and trademark rights and is excluded from the GPL grant, including artwork visible in documentation images. See [LICENSE](LICENSE), [NOTICE.md](NOTICE.en.md) and [licensing details](docs/licensing.en.md).

The project is not affiliated with, certified by or endorsed by manufacturers or Apple. Documentation images contain fictional data only. Real device logs, private screenshots, vendor APKs, decompiled vendor source, credentials and private keys are excluded. Developer ID certificates are inspectable and identify their signer; anonymous source metadata does not hide that identity.

Version 1.3.2 (13200) includes incremental receipt and one-source-at-a-time preparation. See [receipt and disk I/O](docs/android-streaming.en.md).
