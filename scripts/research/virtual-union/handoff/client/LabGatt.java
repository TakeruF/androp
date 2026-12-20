// SPDX-License-Identifier: GPL-3.0-only
package local.androp.wire;

import android.bluetooth.*;
import android.bluetooth.le.*;
import android.content.Context;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelUuid;
import android.os.SystemClock;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Base64;
import java.util.UUID;
import java.util.function.Consumer;

/** Synthetic ranchu peer. The isolated APK probe supplies the receiver key and decodes the JSON. */
final class LabGatt implements AutoCloseable {
    private static final UUID SERVICE = uuid("9955"), STATUS = uuid("9954"), HANDOFF = uuid("9953");
    private static final int SPKI = 91, LIMIT = 512, WINDOW_MS = 5000;
    private final Context ctx;
    private final String brand;
    private final Consumer<String> state, received;
    private final Handler timer = new Handler(Looper.getMainLooper());
    private final Runnable timeout = () -> fail("failed_timeout");
    private final byte[] pending = new byte[LIMIT];
    private BluetoothGattServer server;
    private BluetoothLeAdvertiser radio;
    private BluetoothDevice peer, mtuDevice;
    private byte[] status;
    private String code;
    private int mtu = 23, nextRead, preparedBytes;
    private boolean started, ready, done, readEnd, advertising;
    private long deadline;

    LabGatt(Context ctx, String brand, Consumer<String> state, Consumer<String> received) {
        this.ctx = ctx;
        this.brand = brand;
        this.state = state;
        this.received = received;
    }

    private static UUID uuid(String shortId) {
        return UUID.fromString("0000" + shortId + "-0000-1000-8000-00805f9b34fb");
    }

    synchronized void start(String groupKey) throws Exception {
        if (started || done) throw new IllegalStateException();
        started = true;
        try {
            if (!"ranchu".equals(Build.HARDWARE)) throw new IllegalStateException();
            switch (brand) {
                case "Xiaomi": code = "011e"; break;
                case "vivo": code = "0314"; break;
                case "HONOR": code = "038c"; break;
                default: throw new IllegalArgumentException();
            }
            byte[] der = Base64.getDecoder().decode(groupKey);
            if (der.length != SPKI) throw new GeneralSecurityException();
            StringBuilder fingerprint = new StringBuilder(64);
            for (byte b : MessageDigest.getInstance("SHA-256").digest(der)) {
                fingerprint.append(Character.forDigit((b >>> 4) & 15, 16));
                fingerprint.append(Character.forDigit(b & 15, 16));
            }
            try (var file = ctx.openFileOutput("peer", Context.MODE_PRIVATE)) {
                file.write(fingerprint.toString().getBytes(StandardCharsets.US_ASCII));
            }
            String extra = "Xiaomi".equals(brand) ? ",\"frequency\":5180" :
                "vivo".equals(brand) ? ",\"band\":1,\"dName\":\"Virtual Fixture\"" : "";
            status = ("{\"state\":0,\"mac\":\"02:00:00:00:00:42\",\"key\":\"" +
                    Base64.getEncoder().encodeToString(der) + "\"" + extra + "}").getBytes(StandardCharsets.UTF_8);
            BluetoothManager manager = ctx.getSystemService(BluetoothManager.class);
            radio = manager.getAdapter().getBluetoothLeAdvertiser();
            server = manager.openGattServer(ctx, callbacks);
            BluetoothGattService service = new BluetoothGattService(SERVICE, BluetoothGattService.SERVICE_TYPE_PRIMARY);
            service.addCharacteristic(new BluetoothGattCharacteristic(STATUS,
                    BluetoothGattCharacteristic.PROPERTY_READ, BluetoothGattCharacteristic.PERMISSION_READ));
            service.addCharacteristic(new BluetoothGattCharacteristic(HANDOFF,
                    BluetoothGattCharacteristic.PROPERTY_WRITE, BluetoothGattCharacteristic.PERMISSION_WRITE));
            if (radio == null) throw new UnsupportedOperationException();
            if (server == null) throw new IllegalStateException();
            if (!server.addService(service)) throw new IOException();
        } catch (Exception e) {
            fail("failed_start");
            close();
            throw e;
        }
    }

    private synchronized void advertise(int result, BluetoothGattService service) {
        if (done) return;
        if (result != BluetoothGatt.GATT_SUCCESS || !SERVICE.equals(service.getUuid()) || advertising) {
            fail("failed_service");
            return;
        }
        try {
            boolean mi = "Xiaomi".equals(brand);
            byte[] primary = mi ? new byte[]{42, 1, 0, 0, 0, 0} : "QTAxMD".getBytes(StandardCharsets.US_ASCII);
            byte[] response = Arrays.copyOf("ExQjJDM0Q0Virtual Fixture".getBytes(StandardCharsets.US_ASCII), 27);
            if (mi) {
                Arrays.fill(response, 0, 8, (byte)0);
                System.arraycopy(primary, 0, response, 8, 2);
            }
            response[26] = 1;
            AdvertiseData a = new AdvertiseData.Builder()
                    .addServiceUuid(ParcelUuid.fromString("00003331-0000-1000-8000-008123456789"))
                    .addServiceData(new ParcelUuid(uuid(code)), primary).build();
            AdvertiseData b = new AdvertiseData.Builder().addServiceData(
                    new ParcelUuid(uuid(mi ? "ffff" : "0000")), response).build();
            AdvertisingSetParameters params = new AdvertisingSetParameters.Builder()
                    .setLegacyMode(true).setScannable(true).setConnectable(true).setInterval(160).build();
            advertising = true;
            radio.startAdvertisingSet(params, a, b, null, null, adCallback);
        } catch (RuntimeException e) {
            fail("failed_advertise");
        }
    }

    private final AdvertisingSetCallback adCallback = new AdvertisingSetCallback() {
        @Override public void onAdvertisingSetStarted(AdvertisingSet set, int power, int result) {
            synchronized (LabGatt.this) {
                if (done || ready) return;
                if (result != ADVERTISE_SUCCESS) { fail("failed_advertise"); return; }
                ready = true;
                state.accept("ready");
            }
        }
    };

    // Keep the server open until close() so the last ATT response can leave the guest.
    private void end() {
        done = true;
        timer.removeCallbacks(timeout);
        Arrays.fill(pending, (byte)0);
        if (advertising) {
            advertising = false;
            try { radio.stopAdvertisingSet(adCallback); } catch (RuntimeException ignored) {}
        }
    }

    private synchronized void fail(String reason) {
        if (done) return;
        end();
        state.accept(reason);
    }

    @Override public synchronized void close() {
        if (!done) end();
        if (server != null) {
            server.close();
            server = null;
        }
    }

    private boolean expired() {
        return peer != null && SystemClock.elapsedRealtime() >= deadline;
    }

    private boolean reply(BluetoothDevice device, int id, int offset, byte[] value, boolean ok) {
        try {
            if (server != null && server.sendResponse(device, id,
                    ok ? BluetoothGatt.GATT_SUCCESS : BluetoothGatt.GATT_FAILURE, offset, value)) return true;
        } catch (RuntimeException ignored) {}
        if (ok) fail("failed_response");
        return false;
    }

    private void reject(BluetoothDevice device, int id, boolean respond, String reason) {
        if (respond) reply(device, id, 0, null, false);
        fail(expired() ? "failed_timeout" : reason);
    }

    private synchronized void read(BluetoothDevice device, int id, int offset, BluetoothGattCharacteristic c) {
        if (done || !ready || expired() || !STATUS.equals(c.getUuid()) || readEnd
                || offset != nextRead || (peer != null && !peer.equals(device))) {
            reject(device, id, true, "failed_read");
            return;
        }
        if (peer == null) {
            peer = device;
            deadline = SystemClock.elapsedRealtime() + WINDOW_MS;
            timer.postDelayed(timeout, WINDOW_MS);
        }
        int capacity = (device.equals(mtuDevice) ? mtu : 23) - 1;
        nextRead = Math.min(status.length, offset + capacity);
        // A full-sized final fragment permits one empty Read Blob at EOF.
        readEnd = nextRead - offset < capacity;
        reply(device, id, offset, Arrays.copyOfRange(status, offset, nextRead), true);
    }

    private boolean canWrite(BluetoothDevice device) {
        return !done && ready && peer != null && peer.equals(device) && !expired() && nextRead == status.length;
    }

    private synchronized void write(BluetoothDevice device, int id, BluetoothGattCharacteristic c,
                                    boolean prepared, boolean respond, int offset, byte[] value) {
        if (!canWrite(device) || !HANDOFF.equals(c.getUuid()) || !respond
                || value == null || value.length == 0 || value.length > LIMIT - preparedBytes
                || offset != preparedBytes || (!prepared && preparedBytes != 0)) {
            reject(device, id, respond, "failed_write");
            return;
        }
        readEnd = true;
        if (prepared) {
            System.arraycopy(value, 0, pending, offset, value.length);
            preparedBytes += value.length;
            reply(device, id, offset, value, true);
        } else {
            deliver(device, id, value);
        }
    }

    private synchronized void execute(BluetoothDevice device, int id, boolean commit) {
        if (!canWrite(device) || !commit || preparedBytes == 0) {
            reject(device, id, true, "failed_execute");
            return;
        }
        deliver(device, id, Arrays.copyOf(pending, preparedBytes));
    }

    private void deliver(BluetoothDevice device, int id, byte[] packet) {
        String message = new String(packet, StandardCharsets.US_ASCII);
        if (!Arrays.equals(packet, message.getBytes(StandardCharsets.US_ASCII))
                || !message.startsWith("{")) {
            reject(device, id, true, "failed_packet");
            return;
        }
        if (expired()) { reject(device, id, true, "failed_timeout"); return; }
        if (!reply(device, id, 0, null, true)) return;
        end();
        received.accept(message);
    }

    private final BluetoothGattServerCallback callbacks = new BluetoothGattServerCallback() {
        @Override public void onServiceAdded(int result, BluetoothGattService service) {
            advertise(result, service);
        }
        @Override public void onMtuChanged(BluetoothDevice d, int size) {
            synchronized (LabGatt.this) {
                if (!done && (peer == null || peer.equals(d)) && size >= 23 && size <= 517) {
                    mtuDevice = d;
                    mtu = size;
                }
            }
        }
        @Override public void onConnectionStateChange(BluetoothDevice d, int status, int newState) {
            synchronized (LabGatt.this) {
                if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                    if (d.equals(mtuDevice)) mtuDevice = null;
                    if (d.equals(peer)) fail(expired() ? "failed_timeout" : "failed_disconnect");
                }
            }
        }
        @Override public void onCharacteristicReadRequest(BluetoothDevice d, int id, int offset,
                                                            BluetoothGattCharacteristic c) {
            read(d, id, offset, c);
        }
        @Override public void onCharacteristicWriteRequest(BluetoothDevice d, int id, BluetoothGattCharacteristic c,
                boolean prepared, boolean respond, int offset, byte[] value) {
            write(d, id, c, prepared, respond, offset, value);
        }
        @Override public void onExecuteWrite(BluetoothDevice d, int id, boolean commit) {
            execute(d, id, commit);
        }
    };
}
