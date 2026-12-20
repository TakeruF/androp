// SPDX-License-Identifier: GPL-3.0-only
package com.vivo.pcsuite.service;

import android.content.Context;
import android.content.Intent;

// Capture the original service request. No service is started.
public final class PcSuiteObserver {
    public static Intent request;
    private static int state = -1;
    public static int l() { return state; }
    public static void y(int value) { state = value; }
    public static PcSuiteObserver o() { return null; }
    public static void H(Context context, Intent intent) {
        if (request != null) throw new AssertionError("unexpected second service call");
        request = new Intent(intent);
    }
}
