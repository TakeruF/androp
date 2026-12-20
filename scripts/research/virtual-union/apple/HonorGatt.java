// SPDX-License-Identifier: GPL-3.0-only
package local.androp.apple;

import android.bluetooth.*;
import android.content.Context;
import android.os.Handler;
import java.util.Arrays;
import java.util.UUID;
import java.util.function.Consumer;

/** Test client only, using a matched emulator address and two OEM-generated vectors. */
final class HonorGatt extends BluetoothGattCallback {
    private static UUID id(String shortId) {
        return UUID.fromString("0000" + shortId + "-0000-1000-8000-00805f9b34fb");
    }

    private final byte[] request, expected;
    private final Consumer<String> end;
    private BluetoothGatt link;
    private BluetoothGattCharacteristic tx, rx;
    private int sent, received;
    private int capacity = 20;
    private boolean writesComplete;

    HonorGatt(byte[] request, byte[] expected, Consumer<String> end) {
        this.request = request;
        this.expected = expected;
        this.end = end;
    }

    void start(Context context, BluetoothDevice device, Handler main) {
        if (request == null || expected == null || !((request.length == 137 && expected.length == 141)
                || (request.length == 27 && expected.length == 27)
                || (request.length == 16400 && expected.length == 271))) {
            end.accept("failed_vectors");
            return;
        }
        link = device.connectGatt(context, false, this, BluetoothDevice.TRANSPORT_LE,
                BluetoothDevice.PHY_LE_1M_MASK, main);
        if (link == null) end.accept("failed_connect");
    }

    void close() {
        if (link != null) link.close();
        link = null;
    }

    @Override public void onConnectionStateChange(BluetoothGatt g, int status, int state) {
        if (g != link) return;
        if (status != 0 || state != BluetoothProfile.STATE_CONNECTED || !g.discoverServices())
            end.accept("failed_connect");
    }

    @Override public void onServicesDiscovered(BluetoothGatt g, int status) {
        if (g != link) return;
        BluetoothGattService service = g.getService(id("fcf8"));
        if (status != 0 || service == null) { end.accept("failed_service"); return; }
        // These UUIDs are also used by GAP. Always select under FCF8.
        tx = service.getCharacteristic(id("2a00"));
        rx = service.getCharacteristic(id("2a01"));
        BluetoothGattDescriptor cfg = rx == null ? null : rx.getDescriptor(id("2902"));
        if (tx == null || cfg == null || (tx.getProperties() & 10) != 10
                || (rx.getProperties() & 48) != 48 || !g.setCharacteristicNotification(rx, true)
                || g.writeDescriptor(cfg, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE) != 0)
            end.accept("failed_cccd");
    }

    @Override public void onDescriptorWrite(BluetoothGatt g, BluetoothGattDescriptor d, int status) {
        if (g != link) return;
        if (status != 0 || d.getCharacteristic() != rx || !d.getUuid().equals(id("2902")))
            end.accept("failed_subscribe");
        else if (request.length != 16400) writeNext(g);
        else if (!g.requestMtu(503)) end.accept("failed_mtu_start");
    }

    @Override public void onMtuChanged(BluetoothGatt g, int mtu, int status) {
        if (g != link || request.length != 16400 || capacity != 20) return;
        if (status != 0 || mtu < 503) { end.accept("failed_mtu"); return; }
        capacity = Math.min(mtu - 3, 503);
        writeNext(g);
    }

    private void writeNext(BluetoothGatt g) {
        if (sent == request.length) {
            writesComplete = true;
            if (received == expected.length) end.accept("complete");
            return;
        }
        int next = Math.min(sent + capacity, request.length);
        byte[] value = Arrays.copyOfRange(request, sent, next);
        sent = next;
        if (g.writeCharacteristic(tx, value, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT) != 0)
            end.accept("failed_write");
    }

    @Override public void onCharacteristicWrite(BluetoothGatt g, BluetoothGattCharacteristic c, int status) {
        if (g != link) return;
        if (status != 0 || c != tx) end.accept("failed_write_ack");
        else writeNext(g);
    }

    @Override public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic c, byte[] bytes) {
        if (g != link) return;
        if (c != rx || sent != request.length || bytes.length == 0 || bytes.length > capacity
                || received + bytes.length > expected.length
                || !Arrays.equals(bytes, Arrays.copyOfRange(expected, received, received + bytes.length))) {
            end.accept("failed_notification");
            return;
        }
        received += bytes.length;
        if (writesComplete && received == expected.length) end.accept("complete");
    }
}
