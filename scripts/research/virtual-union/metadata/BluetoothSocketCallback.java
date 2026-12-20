// SPDX-License-Identifier: GPL-3.0-only
package com.hihonor.android.bluetooth.socket;

// Type required by wb's class initializer. No sockets are created.
public interface BluetoothSocketCallback {
    void onConnectionStateChanged(android.bluetooth.BluetoothSocket socket, int event, int reason);
}
