// SPDX-License-Identifier: GPL-3.0-only
package local.androp.uniontest;

import android.app.Activity;
import android.bluetooth.*;
import android.bluetooth.le.*;
import android.os.Build;
import android.os.Bundle;
import android.os.ParcelUuid;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.spec.ECGenParameterSpec;
import java.util.Arrays;
import java.util.UUID;

/** Synthetic peer for a disposable ranchu guest only. No networking or handoff. */
public final class Probe extends Activity {
    private BluetoothGattServer server;
    private BluetoothLeAdvertiser radio;
    private byte[] status;
    private String code;
    private int reads;
    private boolean failed;

    private static UUID uuid(String s) {
        return UUID.fromString("0000" + s + "-0000-1000-8000-00805f9b34fb");
    }

    private synchronized void record(String result) {
        if (failed) return;
        if (result.startsWith("unexpected") || result.endsWith("_failed")) failed = true;
        try (var file = openFileOutput("state", MODE_PRIVATE)) {
            file.write(result.getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) { finish(); }
    }

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        if (!"ranchu".equals(Build.HARDWARE)) { finish(); return; }
        record("starting");
        switch (String.valueOf(getIntent().getStringExtra("layout"))) {
            case "Xiaomi": code = "011e"; break;
            case "vivo": code = "0314"; break;
            case "HONOR": code = "038c"; break;
            default: finish(); return;
        }
        try {
            KeyPairGenerator generator = KeyPairGenerator.getInstance("EC");
            generator.initialize(new ECGenParameterSpec("secp256r1"));
            String key = Base64.encodeToString(generator.generateKeyPair().getPublic().getEncoded(), Base64.NO_WRAP);
            String extra = code.equals("011e") ? ",\"frequency\":5180" :
                code.equals("0314") ? ",\"band\":1,\"dName\":\"Virtual Fixture\"" : "";
            status = ("{\"state\":0,\"mac\":\"02:00:00:00:00:42\",\"key\":\"" + key +
                      "\"" + extra + "}").getBytes(StandardCharsets.UTF_8);
            BluetoothManager manager = getSystemService(BluetoothManager.class);
            radio = manager.getAdapter().getBluetoothLeAdvertiser();
            server = manager.openGattServer(this, callbacks);
            BluetoothGattService service = new BluetoothGattService(uuid("9955"), 0);
            service.addCharacteristic(new BluetoothGattCharacteristic(uuid("9954"),
                BluetoothGattCharacteristic.PROPERTY_READ, BluetoothGattCharacteristic.PERMISSION_READ));
            service.addCharacteristic(new BluetoothGattCharacteristic(uuid("9953"),
                BluetoothGattCharacteristic.PROPERTY_WRITE, BluetoothGattCharacteristic.PERMISSION_WRITE));
            if (radio == null || server == null || !server.addService(service)) record("gatt_failed");
        } catch (Exception e) { record("start_failed"); }
    }

    private final AdvertisingSetCallback callback = new AdvertisingSetCallback() {
        @Override public void onAdvertisingSetStarted(AdvertisingSet set, int power, int result) {
            record(result == ADVERTISE_SUCCESS ? "ready" : "advertise_failed");
        }
    };

    private final BluetoothGattServerCallback callbacks = new BluetoothGattServerCallback() {
        @Override public void onServiceAdded(int result, BluetoothGattService service) {
            if (result != BluetoothGatt.GATT_SUCCESS) { record("service_failed"); return; }
            boolean mi = code.equals("011e");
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
            radio.startAdvertisingSet(params, a, b, null, null, callback);
        }

        @Override public synchronized void onCharacteristicReadRequest(BluetoothDevice d, int id,
                int offset, BluetoothGattCharacteristic c) {
            if (offset == 0) reads++;
            boolean ok = uuid("9954").equals(c.getUuid()) && offset >= 0 && offset <= status.length;
            record(ok ? "reads=" + reads : "unexpected_read");
            server.sendResponse(d, id, ok ? BluetoothGatt.GATT_SUCCESS : BluetoothGatt.GATT_FAILURE,
                offset, ok ? Arrays.copyOfRange(status, offset, status.length) : null);
        }

        @Override public void onCharacteristicWriteRequest(BluetoothDevice d, int id,
                BluetoothGattCharacteristic c, boolean prepared, boolean respond, int offset, byte[] data) {
            record("unexpected_write");
            if (respond) server.sendResponse(d, id, BluetoothGatt.GATT_WRITE_NOT_PERMITTED, offset, null);
        }
    };

    @Override public void onDestroy() {
        if (radio != null) radio.stopAdvertisingSet(callback);
        if (server != null) server.close();
        super.onDestroy();
    }
}
