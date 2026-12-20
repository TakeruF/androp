// SPDX-License-Identifier: GPL-3.0-only
package local.androp.dmsg42;

import android.app.Activity;
import android.os.Build;
import android.os.Bundle;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

public final class Probe extends Activity {
    private static native String runProbe();
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        new Thread(() -> {
            String result = "FAIL guard";
            try {
                if ("ranchu".equals(Build.HARDWARE) && new File(getFilesDir(), "armed").delete()) {
                    System.loadLibrary("probe");
                    result = runProbe();
                }
            } catch (Throwable ignored) {
                result = "FAIL loader";
            }
            try {
                Files.write(new File(getFilesDir(), "result").toPath(),
                    (result + "\n").getBytes(StandardCharsets.US_ASCII));
            } catch (Exception ignored) { }
            runOnUiThread(this::finish);
        }, "LoopbackProbe").start();
    }
}
