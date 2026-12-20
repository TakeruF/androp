// SPDX-License-Identifier: GPL-3.0-only
package local.androp.group;

import android.bluetooth.*;
import android.bluetooth.le.*;
import android.content.Context;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelUuid;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Base64;
import java.util.Collections;
import java.util.UUID;
import java.util.function.Consumer;
import org.json.JSONObject;

/** Single-use central for the pinned virtual peer on an isolated ranchu controller. */
final class Central implements AutoCloseable {
    private static final ParcelUuid UNION =
            ParcelUuid.fromString("00003331-0000-1000-8000-008123456789");
    private static final ParcelUuid PRIMARY = new ParcelUuid(uuid("02fe"));
    private static final ParcelUuid RESPONSE = new ParcelUuid(uuid("0000"));
    private static final UUID SERVICE = uuid("9955"), READ = uuid("9954"), WRITE = uuid("9953");

    private static UUID uuid(String shortId) {
        return UUID.fromString("0000" + shortId + "-0000-1000-8000-00805f9b34fb");
    }

    private boolean matches(ScanResult result) {
        ScanRecord record = result.getScanRecord();
        if (!result.isConnectable() || record == null
                || !Collections.singletonList(UNION).equals(record.getServiceUuids())
                || record.getServiceData() == null || record.getServiceData().size() != 2)
            return false;
        if (nativeAd) {
            // Same fixed vector as the Swift offline check. Do not accept
            // arbitrary third-party ads even in this disposable emulator.
            byte[] label = Arrays.copyOf("7890abcd12anDrop-ABCD".getBytes(StandardCharsets.US_ASCII), 27);
            label[26] = 1;
            return Arrays.equals(record.getServiceData(new ParcelUuid(uuid("02ff"))),
                                 "123456".getBytes(StandardCharsets.US_ASCII))
                    && Arrays.equals(record.getServiceData(new ParcelUuid(uuid("ffff"))), label);
        }
        byte[] expected = Arrays.copyOf("23456789VTVirtual Fixture".getBytes(StandardCharsets.US_ASCII), 27);
        expected[26] = 1;
        return Arrays.equals(record.getServiceData(PRIMARY), "VTLAB1".getBytes(StandardCharsets.US_ASCII))
                && Arrays.equals(record.getServiceData(RESPONSE), expected);
    }

    private final Context ctx;
    private final String expectedHash;
    private final boolean nativeAd;
    private final Consumer<String> gotStatus, state;
    private final Handler main = new Handler(Looper.getMainLooper());
    private String phase = "idle";
    private final Runnable timeout = () -> finish("failed_" + phase + "_timeout");
    private BluetoothLeScanner scanner;
    private ScanResult fixtureScan;
    private BluetoothGatt gatt;
    private BluetoothGattCharacteristic read, write;
    private volatile boolean closed;
    private int mtu;

    Central(Context ctx, String expectedHash, boolean nativeAd, Consumer<String> gotStatus, Consumer<String> state) {
        this.ctx = ctx;
        this.expectedHash = expectedHash;
        this.nativeAd = nativeAd;
        this.gotStatus = gotStatus;
        this.state = state;
    }

    // Scan and GATT callbacks use the main looper. Owner can call from a worker.
    void start() {
        main.post(() -> {
            if (closed || !"idle".equals(phase)) return;
            if (!"ranchu".equals(Build.HARDWARE) || expectedHash == null
                    || !expectedHash.matches("[0-9a-f]{64}")) {
                finish("failed_fixture");
                return;
            }
            step("scan", 20000);
            try {
                BluetoothManager manager = ctx.getSystemService(BluetoothManager.class);
                scanner = manager.getAdapter().getBluetoothLeScanner();
                ScanFilter filter = new ScanFilter.Builder().setServiceUuid(UNION).build();
                ScanSettings settings = new ScanSettings.Builder()
                        .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build();
                scanner.startScan(Collections.singletonList(filter), settings, scan);
            } catch (RuntimeException e) { finish("failed_scan"); }
        });
    }

    private void step(String next, int milliseconds) {
        phase = next;
        main.removeCallbacks(timeout);
        main.postDelayed(timeout, milliseconds);
    }

    private void cleanup() {
        main.removeCallbacks(timeout);
        fixtureScan = null;
        if (scanner != null) {
            try { scanner.stopScan(scan); } catch (RuntimeException ignored) { }
            scanner = null;
        }
        if (gatt != null) {
            try { gatt.disconnect(); } catch (RuntimeException ignored) { }
            try { gatt.close(); } catch (RuntimeException ignored) { }
            gatt = null;
        }
        read = write = null;
    }

    private void finish(String result) {
        if (closed) return;
        closed = true;
        cleanup();
        state.accept(result);
    }

    @Override public void close() {
        closed = true;
        if (Looper.myLooper() == main.getLooper()) cleanup();
        else main.post(this::cleanup);
    }

    // Called on the main looper only after verifying the trial receiver's key.
    ScanResult takeFixtureScan() {
        if (closed || !"offer".equals(phase)) return null;
        ScanResult result = fixtureScan;
        fixtureScan = null;
        return result;
    }

    private final ScanCallback scan = new ScanCallback() {
        @Override public void onScanFailed(int code) {
            if ("scan".equals(phase)) finish("failed_scan");
        }

        @Override public void onScanResult(int type, ScanResult result) {
            if (closed || !"scan".equals(phase) || !matches(result)) return;
            fixtureScan = result;
            step("connect", 10000);
            try {
                scanner.stopScan(this);
                scanner = null;
                gatt = result.getDevice().connectGatt(ctx, false, callbacks, BluetoothDevice.TRANSPORT_LE,
                        BluetoothDevice.PHY_LE_1M_MASK, main);
                if (gatt == null) finish("failed_connect");
            } catch (RuntimeException e) { finish("failed_connect"); }
        }
    };

    private boolean select(BluetoothGatt connection) {
        BluetoothGattService selected = null;
        for (BluetoothGattService s : connection.getServices()) {
            if (!SERVICE.equals(s.getUuid())) continue;
            if (selected != null || s.getType() != BluetoothGattService.SERVICE_TYPE_PRIMARY) return false;
            selected = s;
        }
        if (selected == null) return false;
        for (BluetoothGattCharacteristic c : selected.getCharacteristics()) {
            if (READ.equals(c.getUuid())) {
                if (read != null || (c.getProperties() & BluetoothGattCharacteristic.PROPERTY_READ) == 0)
                    return false;
                read = c;
            } else if (WRITE.equals(c.getUuid())) {
                if (write != null || (c.getProperties() & BluetoothGattCharacteristic.PROPERTY_WRITE) == 0)
                    return false;
                write = c;
            }
        }
        return read != null && write != null;
    }

    private String verifiedKey(byte[] value) throws Exception {
        if (value == null || value.length == 0 || value.length > 512) return null;
        JSONObject obj = new JSONObject(StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(value)).toString());
        if (!Integer.valueOf(0).equals(obj.opt("state")) || !"02:00:00:00:00:42".equals(obj.opt("mac"))
                || !(obj.opt("key") instanceof String)) return null;
        String key = obj.getString("key");
        byte[] der = Base64.getDecoder().decode(key);
        if (der.length == 0) return null;
        StringBuilder hash = new StringBuilder(64);
        for (byte b : MessageDigest.getInstance("SHA-256").digest(der)) {
            hash.append(Character.forDigit((b >>> 4) & 15, 16));
            hash.append(Character.forDigit(b & 15, 16));
        }
        return expectedHash.contentEquals(hash) ? key : null;
    }

    private final BluetoothGattCallback callbacks = new BluetoothGattCallback() {
        @Override public void onConnectionStateChange(BluetoothGatt c, int status, int next) {
            if (closed || c != gatt) return;
            if (status != BluetoothGatt.GATT_SUCCESS || next != BluetoothProfile.STATE_CONNECTED) {
                finish("failed_disconnect");
                return;
            }
            if (!"connect".equals(phase)) return;
            step("services", 10000);
            try {
                if (!c.discoverServices()) finish("failed_services");
            } catch (RuntimeException e) { finish("failed_services"); }
        }

        @Override public void onServicesDiscovered(BluetoothGatt c, int status) {
            if (closed || c != gatt || !"services".equals(phase)) return;
            if (status != BluetoothGatt.GATT_SUCCESS || !select(c)) {
                finish("failed_profile");
                return;
            }
            step("mtu", 8000);
            try {
                if (!c.requestMtu(512)) finish("failed_mtu");
            } catch (RuntimeException e) { finish("failed_mtu"); }
        }

        @Override public void onMtuChanged(BluetoothGatt c, int size, int status) {
            if (closed || c != gatt || !"mtu".equals(phase)) return;
            if (status != BluetoothGatt.GATT_SUCCESS || size < 23 || size > 517) {
                finish("failed_mtu");
                return;
            }
            mtu = size;
            step("read", 8000);
            try {
                if (!c.readCharacteristic(read)) finish("failed_read");
            } catch (RuntimeException e) { finish("failed_read"); }
        }

        @Override public void onCharacteristicRead(BluetoothGatt c, BluetoothGattCharacteristic ch,
                                                     byte[] value, int status) {
            if (closed || c != gatt || !"read".equals(phase)) return;
            if (status != BluetoothGatt.GATT_SUCCESS || ch != read) {
                finish("failed_read");
                return;
            }
            try {
                String key = verifiedKey(value);
                if (key == null) { finish("failed_status"); return; }
                step("offer", 30000);
                gotStatus.accept(key);
            } catch (Exception e) { finish("failed_status"); }
        }

        @Override public void onCharacteristicWrite(BluetoothGatt c, BluetoothGattCharacteristic ch, int status) {
            if (closed || c != gatt || !"write".equals(phase)) return;
            finish(ch == write && status == BluetoothGatt.GATT_SUCCESS ? "written" : "failed_write");
        }
    };

    void send(String json) {
        main.post(() -> {
            if (closed) return;
            if (!"offer".equals(phase) || json == null || json.length() > 512) {
                finish("failed_offer");
                return;
            }
            try {
                new JSONObject(json);
                byte[] data = json.getBytes(StandardCharsets.UTF_8);
                if (data.length > 512 || data.length > mtu - 3) {
                    finish("failed_mtu_small");
                    return;
                }
                step("write", 8000);
                if (gatt.writeCharacteristic(write, data, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT)
                        != BluetoothStatusCodes.SUCCESS) finish("failed_write");
            } catch (Exception e) { finish("failed_write"); }
        });
    }
}
