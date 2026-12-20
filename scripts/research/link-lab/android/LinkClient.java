// SPDX-License-Identifier: GPL-3.0-only
package local.androp.linklab;

import android.bluetooth.*;
import android.bluetooth.le.*;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelUuid;
import android.os.SystemClock;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.Collections;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;
import java.util.function.Function;
import org.json.JSONObject;

/** Single-use central for the FFF0 Link Lab peripheral. Call exchange on a worker. */
public final class LinkClient extends BluetoothGattCallback {
    private static UUID uuid(String id) {
        return UUID.fromString("0000" + id + "-0000-1000-8000-00805f9b34fb");
    }
    private static final UUID SERVICE = uuid("fff0"), READ = uuid("9954"), WRITE = uuid("9953");
    private static final ParcelUuid LAB = new ParcelUuid(SERVICE);
    private final ArrayBlockingQueue<String> events = new ArrayBlockingQueue<>(8);
    private final BooleanSupplier active;
    private final Consumer<String> progress;
    private long deadline = SystemClock.elapsedRealtime() + 45000;
    private volatile BluetoothGattCharacteristic read, write;
    private volatile byte[] statusValue;
    private volatile int mtu;

    private LinkClient(BooleanSupplier active, Consumer<String> progress) {
        this.active = active;
        this.progress = progress;
    }

    public static void exchange(Context context, String keyHash,
            Function<String, byte[]> seal, BooleanSupplier active, Consumer<String> progress)
            throws Exception {
        if (Looper.myLooper() == Looper.getMainLooper() || keyHash == null
                || !keyHash.matches("[0-9a-f]{64}"))
            throw new IllegalArgumentException("invalid_lab_session");
        // Use the first 16 hash bytes in UUID display order, preserving all bits.
        // This is only a scan marker. The GATT read must verify the entire hash.
        ParcelUuid marker = new ParcelUuid(new UUID(
                Long.parseUnsignedLong(keyHash.substring(0, 16), 16),
                Long.parseUnsignedLong(keyHash.substring(16, 32), 16)));
        if (LAB.equals(marker)) throw new IllegalArgumentException("invalid_lab_marker");
        LinkClient client = new LinkClient(active, progress);
        BluetoothDevice device = client.find(context, marker);
        client.step("ble_connect");
        BluetoothGatt gatt = device.connectGatt(context, false, client, BluetoothDevice.TRANSPORT_LE,
                BluetoothDevice.PHY_LE_1M_MASK, new Handler(Looper.getMainLooper()));
        if (gatt == null) throw new IOException("ble_connect");
        try {
            client.send(gatt, keyHash, seal);
        } finally {
            try { gatt.disconnect(); } catch (RuntimeException ignored) { }
            try { gatt.close(); } catch (RuntimeException ignored) { }
        }
    }

    private void check() throws InterruptedException, TimeoutException {
        if (!active.getAsBoolean() || Thread.currentThread().isInterrupted())
            throw new InterruptedException("ble_cancelled");
        if (SystemClock.elapsedRealtime() >= deadline) throw new TimeoutException("ble_timeout");
    }

    private void step(String phase) throws Exception {
        check();
        progress.accept(phase);
        check();
    }

    private void await(String expected) throws Exception {
        for (;;) {
            check();
            String event = events.poll(Math.min(100, Math.max(1, deadline - SystemClock.elapsedRealtime())),
                    TimeUnit.MILLISECONDS);
            if (event == null) continue;
            check();
            if ("found".equals(expected) && ("ble_saw_lab".equals(event) || "ble_match".equals(event))) {
                step(event);
                continue;
            }
            if (!expected.equals(event)) throw new IOException("ble_exchange");
            return;
        }
    }

    private BluetoothDevice find(Context context, ParcelUuid marker) throws Exception {
        step("ble_scan");
        BluetoothManager manager = context.getSystemService(BluetoothManager.class);
        BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
        BluetoothLeScanner scanner = adapter == null ? null : adapter.getBluetoothLeScanner();
        if (scanner == null) throw new IOException("ble_unavailable");
        class Scan extends ScanCallback {
            volatile BluetoothDevice target;
            private boolean sawLab, matched;
            @Override public void onScanFailed(int code) { events.offer("failed"); }
            @Override public synchronized void onScanResult(int type, ScanResult result) {
                if (target != null) return;
                if (!sawLab) {
                    sawLab = true;
                    events.offer("ble_saw_lab");
                }
                ScanRecord ad = result.getScanRecord();
                if (ad == null || ad.getServiceUuids() == null
                        || !ad.getServiceUuids().contains(LAB) || !ad.getServiceUuids().contains(marker)) return;
                if (!matched) {
                    matched = true;
                    events.offer("ble_match");
                }
                if (!result.isConnectable()) return;
                target = result.getDevice();
                events.offer("found");
            }
        }
        Scan scan = new Scan();
        ScanFilter filter = new ScanFilter.Builder().setServiceUuid(LAB).build();
        ScanSettings settings = new ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build();
        try {
            scanner.startScan(Collections.singletonList(filter), settings, scan);
            await("found");
            return scan.target;
        } finally {
            scanner.stopScan(scan);
        }
    }

    private void select(BluetoothGatt gatt) throws IOException {
        BluetoothGattService selected = null;
        for (BluetoothGattService service : gatt.getServices()) {
            if (!SERVICE.equals(service.getUuid())) continue;
            if (selected != null || service.getType() != BluetoothGattService.SERVICE_TYPE_PRIMARY)
                throw new IOException("ble_service");
            selected = service;
        }
        if (selected == null) throw new IOException("ble_service");
        for (BluetoothGattCharacteristic c : selected.getCharacteristics()) {
            if (READ.equals(c.getUuid())) {
                if (read != null || (c.getProperties() & BluetoothGattCharacteristic.PROPERTY_READ) == 0)
                    throw new IOException("ble_read");
                read = c;
            } else if (WRITE.equals(c.getUuid())) {
                if (write != null || (c.getProperties() & BluetoothGattCharacteristic.PROPERTY_WRITE) == 0)
                    throw new IOException("ble_write");
                write = c;
            }
        }
        if (read == null || write == null) throw new IOException("ble_characteristics");
    }

    private static String verifiedKey(byte[] value, String keyHash) throws Exception {
        if (value == null || value.length == 0 || value.length > 512) throw new IOException("ble_status");
        JSONObject status = new JSONObject(StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(value)).toString());
        if (!Integer.valueOf(0).equals(status.opt("state")) || !"02:00:00:00:00:42".equals(status.opt("mac"))
                || !(status.opt("key") instanceof String)) throw new IOException("ble_status");
        String key = status.getString("key");
        byte[] der = Base64.getDecoder().decode(key);
        if (der.length != 91 || !Base64.getEncoder().encodeToString(der).equals(key))
            throw new IOException("ble_key");
        StringBuilder hash = new StringBuilder(64);
        for (byte b : MessageDigest.getInstance("SHA-256").digest(der)) {
            hash.append(Character.forDigit((b >>> 4) & 15, 16));
            hash.append(Character.forDigit(b & 15, 16));
        }
        if (!keyHash.contentEquals(hash)) throw new IOException("ble_key");
        return key;
    }

    private void send(BluetoothGatt gatt, String hash, Function<String, byte[]> seal) throws Exception {
        await("connected");
        step("ble_services");
        if (!gatt.discoverServices()) throw new IOException("ble_services");
        await("services");
        select(gatt);
        step("ble_mtu");
        if (!gatt.requestMtu(517)) throw new IOException("ble_mtu");
        await("mtu");
        step("ble_read");
        deadline = Math.min(deadline, SystemClock.elapsedRealtime() + 5000);
        if (!gatt.readCharacteristic(read)) throw new IOException("ble_read");
        await("read");
        String key = verifiedKey(statusValue, hash);
        step("ble_seal");
        byte[] data = seal.apply(key);
        if (data == null || data.length < 400 || data.length > 512) throw new IOException("ble_offer");
        for (byte b : data) if (b < 0) throw new IOException("ble_offer");
        JSONObject envelope = new JSONObject(new String(data, StandardCharsets.US_ASCII));
        if (envelope.length() != 1 || !(envelope.opt("sealed") instanceof String)
                || Base64.getDecoder().decode(envelope.getString("sealed")).length < 28)
            throw new IOException("ble_offer");
        step("ble_write");
        // ATT write request header (3 bytes) plus Link Lab fragment header (3).
        int capacity = Math.min(mtu - 3, 512) - 3;
        int count = (data.length + capacity - 1) / capacity;
        if (count < 1 || count > 32) throw new IOException("ble_fragments");
        for (int index = 0; index < count; ++index) {
            check();
            int offset = index * capacity;
            int size = Math.min(capacity, data.length - offset);
            byte[] packet = ByteBuffer.allocate(size + 3).put((byte) 0xa1).put((byte) index)
                    .put((byte) count).put(data, offset, size).array();
            if (gatt.writeCharacteristic(write, packet, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT)
                    != BluetoothStatusCodes.SUCCESS) throw new IOException("ble_write");
            await("written");
        }
        step("ble_written");
    }

    @Override public void onConnectionStateChange(BluetoothGatt gatt, int status, int state) {
        events.offer(status == BluetoothGatt.GATT_SUCCESS && state == BluetoothProfile.STATE_CONNECTED
                ? "connected" : "failed");
    }

    @Override public void onServicesDiscovered(BluetoothGatt gatt, int status) {
        events.offer(status == BluetoothGatt.GATT_SUCCESS ? "services" : "failed");
    }

    @Override public void onMtuChanged(BluetoothGatt gatt, int size, int status) {
        mtu = size;
        events.offer(status == BluetoothGatt.GATT_SUCCESS && size >= 23 && size <= 517 ? "mtu" : "failed");
    }

    @Override public void onCharacteristicRead(BluetoothGatt gatt, BluetoothGattCharacteristic c,
                                               byte[] value, int status) {
        statusValue = value;
        events.offer(status == BluetoothGatt.GATT_SUCCESS && c == read ? "read" : "failed");
    }

    @Override public void onCharacteristicWrite(BluetoothGatt gatt, BluetoothGattCharacteristic c, int status) {
        events.offer(status == BluetoothGatt.GATT_SUCCESS && c == write ? "written" : "failed");
    }
}
