# anDrop BLE Check

Standalone, read-only Bluetooth diagnostic for macOS 14 and later. It uses a separate application identity and needs its own Bluetooth permission. It does not launch or modify anDrop. The build is for local experiments, ad hoc signed and unnotarized.

## Build and verify

Run `./scripts/research/union-mac/build.sh` from the repository root with Xcode 16 or newer. The script runs the offline Swift Testing suite, checks the intended Bluetooth API surface, builds both arm64 and x86_64, signs the sandboxed app with only Bluetooth access, and validates the bundle and ZIP. It never launches the app or scans nearby radios.

- `build/mi-union-mac-0.6/anDrop BLE Check.app`
- `build/mi-union-mac-0.6/anDrop-BLE-Check.zip`

## Brand hints in report format 6

Regular scans distinguish the legacy OShare format 11 receiver flags on 3333 and 8181 from the separate 6666/6667 layout. Only an advertised 6667 with both expected records qualifies for the latter. These services are scan-only. In Union, code 31 plus a matching revision-one pair with response key `2210` or `0A0F` suggests REDMI or POCO respectively. The raw model key is never exported. The Xiaomi family label covers shared or unrecognized models. Names have no effect. The diagnostic lists broader family ranges and partial records than the anDrop chooser, which requires complete advertisements.

## Compare Lab

Version 0.6 supports a single read-only comparison with [BLE Lab 0.5](../union-android/README.md). Start **Compare** on the Android phone first. Click **Compare Lab · 40 s** on the Mac immediately. The first 20 seconds use the earlier two-service filter (full Union UUID and 3333). The next 20 seconds use a fresh central manager with no service filters. Each pass waits for three consecutive active samples before scanning. If asked, click the window and keep the app in front. Time spent waiting is outside the 40 seconds. Cancel works while waiting. This mode never connects, lists names, or retains individual peripherals. Only scan-wide flags and fixed synthetic pattern labels are exported.

Read `comparison.filtered` and `comparison.unfiltered` in report format 5. The empty candidate array and idle check are expected here. `anyCallback` includes unrelated traffic. `unionUUID` and `sawSixByteKey` are independent observations and may refer to different devices. `sawLabResponse` indicates a response with the fixture name and revision. `pairs` requires one matching primary and response with the Union UUID in a single callback. `pairsWithoutUUID` uses the same strict fixture check without that UUID. Ambiguous callbacks never count as a pair. No token values are saved.

Version 0.5 records AppKit's app-active flag when each scan starts and whether it was ever active at the one-second sample points. The independent `sawScanning` and `sawStopped` flags sample the manager's `isScanning` before stopping. Both can be true if the state changed. Neither implies that any data arrived. The app-active flags are separate from any system Bluetooth scheduling state.

A result limited to FFFF across all three layouts suggests a response-key-dependent difference. A difference between passes suggests a filter or timing effect. Verify that Android started each advertisement, then repeat before drawing conclusions. If every list is empty, a delivery failure and a missing or partial callback still need to be distinguished.

## Local test

1. Use a device you own or have permission to test. Keep it unlocked with built-in nearby sharing or the [Android BLE fixture](../union-android/README.md) active. Avoid overlapping test sessions.
2. Choose **Scan for 20 seconds**. If asked, allow Bluetooth. Review access in **System Settings → Privacy & Security → Bluetooth**. The timer begins when Bluetooth becomes available.
3. After the scan, choose your own recognized 3331 candidate, then click **Connect and read once**. If the name is absent, ambiguous or unfamiliar, skip this step. No connection occurs just by scanning or selecting.
4. Use **Preview report** and **Copy report**. A scan with no matching devices is also useful. Share only the anonymous report, since screenshots can expose names. **Clear** discards the session, not copies already on the clipboard.

## 中文操作说明

1. 请仅检查您本人或经授权的设备。保持手机解锁，打开蓝牙和手机自带的互传功能并允许附近设备发现。
2. 点击「扫描 20 秒」。如已拒绝权限，请在「系统设置 → 隐私与安全性 → 蓝牙」中允许 anDrop BLE Check 后重试。
3. 扫描结束后，选中您确认属于自己的 3331 设备，再点击「连接并读取一次」。若名称不明确，请跳过连接步骤。扫描和选中设备时均不会自动连接。
4. 点击「预览报告」并确认内容后再「复制报告」。即使没搜到设备，也可以复制报告。请勿发送含个人设备名的截图。

## Distinguishing the test app and built-in sharing

Version 0.4 includes the observations introduced in 0.2. `labAdvertisement` recognizes the Xiaomi unknown-model pattern and the six new split-record fixtures from BLE Lab 0.4. `service9955Count` counts matching services returned by Core Bluetooth. The probe reads the first matching service only, once. `labResponse` compares the status with the fixture’s fixed test values locally. The record contains no raw values. These markers cannot authenticate a device or identify which Android app replied.

If the lab advertisement matches but its response does not, temporarily disable the phone’s built-in sharing feature, keep Bluetooth enabled, reopen BLE Lab and repeat the scan. Restore the previous setting when finished. A change in response suggests interference. A count of one does not rule out a cached or shared service.

## Interpreting results

- The regular scan filters for the full Union UUID `00003331-0000-1000-8000-008123456789`, vivo Share `98ea3c4b-8100-40a3-ada7-f19e7593e1ed`, and standard-base `3333`, `8181`, `8182` and `6667`. Only Union allows a status read. A short `3331` is a different service. The three `saw…Receiver` flags require an advertised service with its own matching role data (`r` or `sr`). They record a past observation. A role cannot establish a viable file transfer. Up to 64 endpoints are kept per scan. Address changes can produce duplicate rows.
- **FE35 only** is a separate 20-second test for service data without a listed service UUID. Core Bluetooth delivers nearby advertisements without a service filter. The app discards all names and endpoints in this mode, retaining only one scan-wide boolean `sawFE35ServiceData`. This field is absent on regular scans. Seeing FE35 cannot identify a phone, manufacturer, role or supported transport. No connection is possible in this mode.
- **仅测 FE35** 单独检查附近广播中的 FE35 服务数据，仅记录是否出现。此模式不保留设备信息、不连接设备，不能据此认定设备品牌或传输能力。
- For Union, the low byte of the 6-byte record’s service-data key suggests a [manufacturer family](../lan-compatibility.md). Codes 21 and 22 distinguish iQOO and JOVI when present. Code 20 can include iQOO. Unmapped codes including 255 give `other`, absent or conflicting codes give `unknown`. A claim cannot prove identity.
- The two lengths can arrive separately. `pairedLengthsInOneCallback` requires exactly one 6-byte and one 27-byte record in one Union observation. `sawRevisionOnePair` additionally requires revision 1. `matchingPairInOneCallback` also requires the two repeated bytes seen with Mi Share and CatShare. A split identifier, e.g. vivo or HONOR, can give true, true, false. Presence flags accumulate within the scan. Core Bluetooth can omit data.
- Each completed scan permits one 12-second attempt on one explicitly chosen 3331 endpoint. The app requests only service `9955` and characteristics `9954` and `9953`. It requests a single read of readable `9954`, then disconnects. It does not subscribe, advertise, write a characteristic, switch Wi-Fi, or attempt a file transfer. Core Bluetooth may use several radio packets for a single long read.
- The report contains a scan result, elapsed seconds, truncated-list flag, anonymous evidence rows, check outcome and interrupted stage where applicable. For valid status JSON, only the state category and presence of known fields are retained. Missing optional results mean that step was not measured. Neither full status values nor names, endpoint identifiers, addresses, keys, raw packets, error strings or timestamps are exported.
- With the local fixture expect both lengths, `xiaomi` in Mi mode or `other` in Cat mode, and after a successful read `has9955`, `has9954`, `has9953`, `hasKey`, `hasMac`, `hasCatShare` and state `zero`. This only checks Bluetooth discovery and a status read. It cannot establish K90 or file-transfer compatibility.

Protocol references include [CatShare advertisement generation](https://github.com/kmod-midori/CatShare/blob/034a52b67fd1a5834c9cb3de2656dc244f3c3b3b/app/src/main/java/moe/reimu/catshare/services/GattServerService.kt) and [anDrop acknowledgements](../../../NOTICE.en.md).
