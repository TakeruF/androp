# Emulator-only Union advertisement observer

Use a dedicated Android Emulator (Android 12+, `ranchu` or `goldfish`) with local netsim. This APK has a single `BLUETOOTH_SCAN` permission and no launcher icon. The activity exits on other hardware before any scan. It supplies Android with a single filter for service UUID `00003331-0000-1000-8000-008123456789` and checks each callback against that same filter. It does not open GATT, use the network or advertise.

Use the same SDK and JDK as the [advertising fixture](../README.md). From the repository root, substitute the serial of your isolated emulator.

```sh
scripts/research/union-android/scanner/build.sh
serial='YOUR_EMULATOR_SERIAL'
adb -s "$serial" shell getprop ro.hardware
adb -s "$serial" install -g build/catshare-lab/scanner/anDrop-Union-Scan.apk
adb -s "$serial" shell am start -S -W -n com.takeruf.androp.unionscan/.MainActivity
pid=$(adb -s "$serial" shell pidof com.takeruf.androp.unionscan)
adb -s "$serial" logcat -v raw --pid="$pid" -s AnDropUnionScan:I
```

Keep the activity visible. Run one synthetic advertiser at a time. Compare a positive control with six-byte and 27-byte service data against the same UUID with only a short local name. Restart the activity for each independent test. The scan ends after 60 seconds or on leaving the activity. Stop logcat separately.

The app logs a start marker, diagnostic failure code on error, and a JSON summary whenever the observed shape changes. It emits `match:false` after 60 seconds if there were no matching records. `length` is the length returned by Android's `ScanRecord.getBytes()`. A field such as `nz45_60` measures zero-based offsets 45 through 60 inclusive. A value of `true` means at least one byte is nonzero, `false` means all are zero, and `null` means the complete range is unavailable. `service6` and `service27` describe parsed service-data lengths. No name, address, bytes, service-data keys or signal strength are logged.

Nonzero bytes in the expected range can belong to another field, including a local name. These measurements show what Android delivered to this filtered scan. They do not establish how a specific phone parses a record or what a Mac transmits over a physical radio.

To remove this test package after the experiment, run

```sh
adb -s "$serial" uninstall com.takeruf.androp.unionscan
```
