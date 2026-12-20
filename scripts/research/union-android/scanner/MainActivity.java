// SPDX-License-Identifier: GPL-3.0-only
package com.takeruf.androp.unionscan;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanRecord;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelUuid;
import android.util.Log;
import android.widget.TextView;
import java.util.Collections;

public final class MainActivity extends Activity {
    private static final String TAG = "AnDropUnionScan";
    private static final ParcelUuid UNION = ParcelUuid.fromString("00003331-0000-1000-8000-008123456789");
    private static final ScanFilter FILTER = new ScanFilter.Builder().setServiceUuid(UNION).build();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private BluetoothLeScanner scanner;
    private TextView label;
    private String previous;
    private boolean active;

    private void show(String line) {
        Log.i(TAG, line);
        label.setText("Emulator BLE scan · 60 s\n\n" + line);
    }

    private final ScanCallback callback = new ScanCallback() {
        @Override public void onScanResult(int type, ScanResult result) {
            if (!active || !FILTER.matches(result)) return;
            ScanRecord record = result.getScanRecord();
            if (record == null || record.getBytes() == null) return;
            String line = Observation.summarize(record.getBytes(), record.getServiceData() == null
                ? Collections.emptyList() : record.getServiceData().values());
            if (!line.equals(previous)) show(line);
            previous = line;
        }

        @Override public void onScanFailed(int errorCode) {
            if (!active) return;
            show("{\"error\":\"scan_failed\"}");
            stop();
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (!"ranchu".equals(Build.HARDWARE) && !"goldfish".equals(Build.HARDWARE)) {
            finish();
            return;
        }
        label = new TextView(this);
        label.setTextSize(18);
        label.setPadding(48, 168, 48, 48);
        setContentView(label);
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED) {
            show("{\"error\":\"scan_permission\"}");
            return;
        }
        try {
            scanner = getSystemService(BluetoothManager.class).getAdapter().getBluetoothLeScanner();
            if (scanner == null) {
                show("{\"error\":\"scanner_unavailable\"}");
                return;
            }
            ScanSettings settings = new ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build();
            active = true;
            scanner.startScan(Collections.singletonList(FILTER), settings, callback);
            show("{\"scanning\":true}");
            ui.postDelayed(() -> {
                if (active && previous == null) show("{\"match\":false}");
                stop();
                finish();
            }, 60000);
        } catch (RuntimeException e) {
            show("{\"error\":\"start_failed\"}");
            stop();
        }
    }

    private void stop() {
        if (!active) return;
        active = false;
        ui.removeCallbacksAndMessages(null);
        try {
            scanner.stopScan(callback);
        } catch (RuntimeException ignored) {
            // Android may already have torn down the session.
        }
    }

    @Override protected void onStop() {
        stop();
        super.onStop();
        finish();
    }
}
