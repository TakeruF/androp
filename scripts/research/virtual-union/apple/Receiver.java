// SPDX-License-Identifier: GPL-3.0-only
package local.androp.apple;

import android.app.Activity;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.*;
import android.content.Intent;
import android.os.*;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;

/** Discovery and one optional synthetic GATT exchange in an isolated netsim guest. */
public final class Receiver extends Activity {
    private static final int VERIFY = 11;
    private final Handler main = new Handler(Looper.getMainLooper());
    private BluetoothLeScanner scanner;
    private List<ParcelUuid> services;
    private byte[] expected;
    private boolean honor, done;
    private BluetoothDevice peer;
    private HonorGatt channel;

    private void record(String value) {
        try (var out = openFileOutput("state", MODE_PRIVATE)) {
            out.write(value.getBytes(StandardCharsets.US_ASCII));
        } catch (IOException e) { finish(); }
    }

    private void stop() {
        if (scanner == null) return;
        try { scanner.stopScan(callback); } catch (RuntimeException ignored) {}
        scanner = null;
    }

    private void end(String state) {
        if (done) return;
        done = true;
        main.removeCallbacksAndMessages(null);
        stop();
        if (channel != null) channel.close();
        record(state);
        finish();
    }

    private void select(String sample) {
        ParcelUuid fc66 = ParcelUuid.fromString("0000fc66-0000-1000-8000-00805f9b34fb");
        switch (sample) {
            case "short":
                services = Arrays.asList(fc66, ParcelUuid.fromString("01020304-0506-0708-0900-000000000048"));
                expected = "Lab".getBytes(StandardCharsets.US_ASCII);
                break;
            case "split":
                services = Arrays.asList(fc66, ParcelUuid.fromString("01020304-0506-0708-090a-0b0c0d0e0f21"));
                expected = "EBES".getBytes(StandardCharsets.US_ASCII);
                break;
            case "honor":
            case "honorMobile":
            case "honorCo":
            case "honorCoReverse":
                honor = true;
                ParcelUuid fc = ParcelUuid.fromString("0000fcf8-0000-1000-8000-00805f9b34fb");
                ParcelUuid extra = ParcelUuid.fromString("00008881-0000-1000-8000-00805f9b34fb");
                services = sample.equals("honorCoReverse") ? Arrays.asList(extra, fc)
                         : sample.equals("honorCo") ? Arrays.asList(fc, extra) : Collections.singletonList(fc);
                expected = new byte[]{0x7f, 4, 0x17, 1, 0x41, 0x42, 'L', 'a', 'b'};
                if (!sample.equals("honor")) expected[2] = 0x12;
                break;
            default: throw new IllegalArgumentException();
        }
    }

    // Read AD 0x08 / 0x09 directly. Never use the device's cached name or address.
    private byte[] match(ScanRecord record) {
        if (record == null || record.getServiceUuids() == null
                || record.getServiceUuids().size() != services.size()
                || !(honor ? record.getServiceUuids().equals(services) : record.getServiceUuids().containsAll(services))
                || (record.getServiceData() != null && !record.getServiceData().isEmpty())
                || (record.getManufacturerSpecificData() != null
                    && record.getManufacturerSpecificData().size() != 0)) return null;
        byte[] data = record.getBytes();
        if (data == null) return null;
        byte[] name = null;
        int pos = 0;
        while (pos < data.length) {
            int len = data[pos++] & 255;
            if (len == 0) break;
            if (len > data.length - pos) return null;
            int kind = data[pos] & 255;
            if (kind == 0x08 || kind == 0x09) {
                if (name != null || len != expected.length + 1) return null;
                name = Arrays.copyOfRange(data, pos + 1, pos + len);
            }
            pos += len;
        }
        return Arrays.equals(name, expected) ? name : null;
    }

    private final ScanCallback callback = new ScanCallback() {
        @Override public void onScanFailed(int error) {
            if (scanner != null) end("failed_scan");
        }

        @Override public void onScanResult(int type, ScanResult result) {
            if (done || scanner == null) return;
            try {
                byte[] name = match(result.getScanRecord());
                if (name == null) return;
                stop();
                Intent verify = new Intent().setClassName("local.androp.codec",
                    "local.androp.codec.Probe").putExtra("appleName", name);
                if (honor) {
                    verify.putExtra("scan", result);
                    if (getIntent().getBooleanExtra("channel", false)) {
                        boolean negotiate = "honorCoReverse".equals(getIntent().getStringExtra("sample"));
                        boolean opening = "honorCo".equals(getIntent().getStringExtra("sample"));
                        String address = negotiate ? "F1:10:00:00:00:57"
                                : opening ? "F1:10:00:00:00:56" : "F1:10:00:00:00:55";
                        if ((!negotiate && !opening && !"honorMobile".equals(getIntent().getStringExtra("sample")))
                                || !address.equals(result.getDevice().getAddress())) {
                            end("failed_peer");
                            return;
                        }
                        peer = result.getDevice();
                        verify.putExtra("channel", true);
                        verify.putExtra("negotiate", negotiate);
                        verify.putExtra("opening", opening);
                    }
                } else {
                    verify.putExtra("raw", result.getScanRecord().getBytes());
                    for (ParcelUuid id : result.getScanRecord().getServiceUuids()) {
                        if (!id.equals(services.get(0))) verify.putExtra("appleUUID", id.toString());
                    }
                }
                startActivityForResult(verify, VERIFY);
            } catch (RuntimeException e) { end("failed_" + e.getClass().getSimpleName()); }
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (!"ranchu".equals(Build.HARDWARE)) { finish(); return; }
        try {
            select(getIntent().getStringExtra("sample"));
            scanner = getSystemService(BluetoothManager.class).getAdapter().getBluetoothLeScanner();
            ParcelUuid filterId = honor ? ParcelUuid.fromString("0000fcf8-0000-1000-8000-00805f9b34fb") : services.get(0);
            ScanFilter filter = new ScanFilter.Builder().setServiceUuid(filterId).build();
            ScanSettings settings = new ScanSettings.Builder()
                    .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build();
            scanner.startScan(Collections.singletonList(filter), settings, callback);
            record("ready");
            main.postDelayed(() -> end("failed_timeout"), 15000);
        } catch (RuntimeException e) { end("failed_" + e.getClass().getSimpleName()); }
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (done || code != VERIFY) return;
        if (result == RESULT_OK && data != null
                && (honor ? "honor_apple_name" : "mi_apple_record").equals(data.getStringExtra("verified"))) {
            if (peer == null) {
                end("complete");
            } else {
                record("connecting");
                channel = new HonorGatt(data.getByteArrayExtra("write"), data.getByteArrayExtra("expect"), this::end);
                channel.start(this, peer, main);
            }
            return;
        }
        String reason = data == null ? null : data.getStringExtra("failure");
        end("failed_" + (reason != null && reason.matches("[A-Za-z0-9_]{1,80}") ? reason : "codec"));
    }

    @Override protected void onDestroy() {
        done = true;
        if (channel != null) channel.close();
        main.removeCallbacksAndMessages(null);
        stop();
        super.onDestroy();
    }
}
