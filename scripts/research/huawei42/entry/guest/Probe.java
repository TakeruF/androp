// SPDX-License-Identifier: GPL-3.0-only
package local.androp.hbnentry;

import android.app.Activity;
import android.app.Instrumentation;
import android.os.Bundle;
import com.huawei.nearbysdk.EntryProbe;

/** Self-instrumentation only. No UI, service, network, grants or external input. */
public final class Probe extends Instrumentation {
    private static final String PASS = "PASS PublishListenerTransport / Parcel / DTCP 901 preview";

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        start();
    }

    @Override public void onStart() {
        boolean passed = false;
        try {
            passed = PASS.equals(EntryProbe.run());
        } catch (Throwable ignored) {
            // Neither a vendor exception nor any fixture bytes belong in the report.
        }
        Bundle result = new Bundle();
        result.putString("entry", passed ? PASS : "FAIL");
        finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, result);
    }
}
