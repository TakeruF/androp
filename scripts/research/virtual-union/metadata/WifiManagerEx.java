// SPDX-License-Identifier: GPL-3.0-only
package com.hihonor.android.net.wifi;
// No Wi-Fi actions. The test fixture models an inactive access point.
public final class WifiManagerEx {
    public static boolean isWifiApEnabled(android.net.wifi.WifiManager unused) { return false; }
}
