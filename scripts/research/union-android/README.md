# Union BLE test fixture for Android

Run this local test on an Android 12+ phone with Bluetooth LE advertising support to check whether a nearby Mac receives a service UUID, two service-data records and a synthetic sharing name. The APK is independent of the system sharing service and CatShare. It asks for Bluetooth advertising and connection permissions only.

The fixture advertises the fixed name `anDropLab` and a per-launch random two-byte test value. The test is visible to nearby devices. In individual modes it responds to GATT reads of `9954` with a temporary public key, a placeholder address, state 0 and the CatShare protocol marker 7. It rejects writes, creates no Wi-Fi group, opens no network sockets and transfers no files. Stop it with **Stop**, by leaving the screen or by waiting 120 seconds.

## Compare on a single phone

In 0.5, tap **Compare · Xiaomi / vivo / HONOR** on the phone. Keep the app in front, then immediately select **Compare Lab · 40 s** on [BLE Check 0.4](../union-mac/README.md). This mode does not open a GATT server. It cycles the following three pairs for up to 120 seconds, using a fresh random value per run. In each pair only the response key changes. The alternative keys are experimental controls. They do not describe manufacturer firmware.

| Original fixture | Control | Keys in order |
| --- | --- | --- |
| mi-unknown | mi-zero | FFFF, 0000 |
| vivo | vivo-ffff | 0000, FFFF |
| honor | honor-ffff | 0000, FFFF |

Android shows how many times each advertising set started and how often startup failed. Check all six rows after the Mac scan, then tap Stop. A successful start is local to Android. Each phase lasts about 2.2 seconds plus Bluetooth startup and stop time. Slow callbacks can leave a scan incomplete. The screen stays on only for the foreground comparison.

## Build and run

Use JDK 17, Android SDK Platform 36, Build Tools 36.0.0 and the SDK platform tools. The build uses `ANDROID_HOME`, then `ANDROID_SDK_ROOT`, then the default macOS SDK path. Run from the repository root.

```sh
scripts/research/union-android/build.sh
adb devices -l
serial='YOUR_TEST_DEVICE'
adb -s "$serial" install build/catshare-lab/ble/anDrop-BLE-Lab-0.5-beta.apk
adb -s "$serial" shell am start -W -n com.takeruf.androp.catlab/.MainActivity --es format cat
```

Since 0.4, opening the app from the launcher presents a choice. Tap Xiaomi to run the original default fixture. No advertising starts until you choose. The command above selects CatShare instead. Allow Nearby devices when prompted. Keep the test screen visible. The build runs Java assertions for all twelve synthetic layouts, creates a local test signing key under ignored `build/catshare-lab/ble/` on first use and prints the signed APK's SHA-256 digest. Keep that test key local. If replacing an earlier fixture signed with the same key, use `adb -s "$serial" install -r` with the same path.

| `format` | 6-byte service-data key | 27-byte scan response key | Purpose |
| --- | --- | --- | --- |
| `cat` | `01ff` | `ffff` | CatShare layout |
| `mi-unknown` (Xiaomi button) | `011e` | `ffff` | Synthetic Xiaomi family, unknown model |
| `mi` (ADB only) | `011e` | `0120` | Synthetic alternate model field |
| `vivo` | `0314` | `0000` | vivo family |
| `iqoo` | `0315` | `0000` | iQOO overseas example |
| `honor` | `038c` | `0000` | HONOR MTA example |
| `meizu` | `0332` | `0100` | Meizu example |
| `nubia` | `0342` | `0034` | nubia example |
| `lenovo` | `0164` | `0703` | ZUI 15.0.0811 example |

The six additional presets use a synthetic ASCII sequence with different ends. Lenovo reuses the prefix in its second record. These exercise the parser and do not reproduce any vendor identity or GATT behavior. All modes answer with the same test status. On BLE Check 0.3 expect `sawRevisionOnePair` and `labAdvertisement` for these six presets, with `matchingPairInOneCallback` false. See the [evidence and limits](../lan-compatibility.md).

Close the screen before starting another mode. For example, run the following commands to test the unknown model and inspect only the fixture's status messages.

```sh
adb -s "$serial" shell am force-stop com.takeruf.androp.catlab
adb -s "$serial" shell am start -W -n com.takeruf.androp.catlab/.MainActivity --es format mi-unknown
adb -s "$serial" logcat -d --pid="$(adb -s "$serial" shell pidof com.takeruf.androp.catlab)" -s AnDropBleLab:I
```

A zero status for GATT and advertising confirms Android accepted both requests. Verify reception separately on the Mac. Look for `00003331-0000-1000-8000-008123456789` and record which service-data fields actually arrive. Check whether the synthetic name decodes and whether the candidate disappears after advertising stops. Perform any optional GATT read only on the intended test device. This fixture does not establish Xiaomi firmware compatibility or file transfer support.

After testing, remove only the fixture installed for this test.

```sh
adb -s "$serial" uninstall com.takeruf.androp.catlab
```

## Provenance

The packet layout and GATT shape follow CatShare 1.6 at commit `034a52b67fd1a5834c9cb3de2656dc244f3c3b3b`. See [advertising and GATT](https://github.com/kmod-midori/CatShare/blob/034a52b67fd1a5834c9cb3de2656dc244f3c3b3b/app/src/main/java/moe/reimu/catshare/services/GattServerService.kt), [Bluetooth UUIDs](https://github.com/kmod-midori/CatShare/blob/034a52b67fd1a5834c9cb3de2656dc244f3c3b3b/app/src/main/java/moe/reimu/catshare/utils/BleUtils.kt) and [brand codes](https://github.com/kmod-midori/CatShare/blob/034a52b67fd1a5834c9cb3de2656dc244f3c3b3b/app/src/main/java/moe/reimu/catshare/utils/DeviceUtils.kt). The APK includes the [upstream license](assets/CatShare-LICENSE.txt). Both Mi-style modes change only synthetic service-data keys. Neither uses a K90 capture, model identity, phone address or account data.
