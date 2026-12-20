// SPDX-License-Identifier: GPL-3.0-only
package com.takeruf.androp.transferlab;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.*;
import android.bluetooth.le.*;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.*;
import android.view.*;
import android.widget.*;
import java.io.ByteArrayOutputStream;
import java.util.*;

public final class MainActivity extends Activity {
    private static final UUID UNION = UUID.fromString("00003331-0000-1000-8000-008123456789");
    private static final UUID STATUS = uuid("9954"), WRITE = uuid("9953");
    private static final String[] PERMS = {Manifest.permission.BLUETOOTH_ADVERTISE,
                                          Manifest.permission.BLUETOOTH_CONNECT};
    private static UUID uuid(String value) {
        return UUID.fromString("0000" + value + "-0000-1000-8000-00805f9b34fb");
    }

    private final Handler ui = new Handler(Looper.getMainLooper());
    private TextView label;
    private LinearLayout actions;
    private String layout;
    private volatile Handoff session;
    private volatile BluetoothGattServer server;
    private BluetoothLeAdvertiser radio;
    private Transfer transfer;
    private volatile boolean stopped;

    private void button(LinearLayout parent, String name, Runnable action) {
        Button b = new Button(this);
        b.setText(name);
        b.setAllCaps(false);
        b.setOnClickListener(v -> action.run());
        parent.addView(b, -1, -2);
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setGravity(Gravity.CENTER);
        body.setPadding(50, 120, 50, 120);
        label = new TextView(this);
        label.setTextSize(19);
        label.setText("anDrop Transfer Lab 0.2\n\n" +
            "Same private Wi-Fi as your Mac.\n请与 Mac 连接同一个私人 Wi-Fi。\n" +
            "13-byte test file only · 仅传输测试文件\n");
        body.addView(label);
        actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.VERTICAL);
        body.addView(actions);
        button(actions, "Pair Wi-Fi", () -> startActivity(new Intent(this, PairActivity.class)));
        TextView ble = new TextView(this);
        ble.setGravity(Gravity.CENTER);
        ble.setText("\nSimulated BLE layouts · 模拟蓝牙广播");
        actions.addView(ble);
        button(actions, "Xiaomi", () -> choose("011e"));
        button(actions, "vivo", () -> choose("0314"));
        button(actions, "HONOR", () -> choose("038c"));
        button(body, "Stop", this::finish);
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(body);
        setContentView(scroll);
    }

    private void choose(String key) {
        actions.removeAllViews();
        layout = key;
        for (String p : PERMS) {
            if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(PERMS, 1);
                return;
            }
        }
        start();
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] result) {
        super.onRequestPermissionsResult(code, permissions, result);
        for (String p : PERMS) {
            if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) {
                finishTest("Bluetooth permission required");
                return;
            }
        }
        start();
    }

    private void start() {
        if (stopped || session != null) return;
        label.setKeepScreenOn(true);
        label.setText("Starting Bluetooth…");
        ui.postDelayed(() -> finishTest("Time expired · reopen to retry"), 180000);
        try {
            session = new Handoff();
            BluetoothManager manager = getSystemService(BluetoothManager.class);
            radio = manager.getAdapter().getBluetoothLeAdvertiser();
            server = manager.openGattServer(this, callbacks);
            BluetoothGattService service = new BluetoothGattService(uuid("9955"), 0);
            service.addCharacteristic(new BluetoothGattCharacteristic(STATUS,
                BluetoothGattCharacteristic.PROPERTY_READ, BluetoothGattCharacteristic.PERMISSION_READ));
            service.addCharacteristic(new BluetoothGattCharacteristic(WRITE,
                BluetoothGattCharacteristic.PROPERTY_WRITE, BluetoothGattCharacteristic.PERMISSION_WRITE));
            if (radio == null || server == null || !server.addService(service)) finishTest("GATT unavailable");
        } catch (Exception e) { finishTest("Bluetooth unavailable"); }
    }

    private final AdvertisingSetCallback adv = new AdvertisingSetCallback() {
        @Override public void onAdvertisingSetStarted(AdvertisingSet set, int power, int code) {
            if (stopped || transfer != null) return;
            if (code != ADVERTISE_SUCCESS) { finishTest("Advertising error " + code); return; }
            String s = session.code;
            label.setText("Transfer Lab · 3 minutes\n\nPairing code\n" + s.substring(0,4) +
                " " + s.substring(4,8) + " " + s.substring(8) + "\n\nKeep this screen open.");
        }
    };

    private void advertise() {
        if (stopped) return;
        boolean mi = layout.equals("011e");
        String tag = session.code.substring(0, 4);
        byte[] primary = Handoff.utf8("AB" + tag);
        byte[] response = Arrays.copyOf(Handoff.utf8("01234567CDanDropXfer"), 27);
        if (mi) {
            int token = Integer.parseInt(tag);
            primary = new byte[]{(byte)(token >> 8), (byte)token, 0, 0, 0, 0};
            Arrays.fill(response, 0, 8, (byte)0);
            System.arraycopy(primary, 0, response, 8, 2);
        }
        response[26] = 1;
        AdvertiseData a = new AdvertiseData.Builder().addServiceUuid(new ParcelUuid(UNION))
            .addServiceData(new ParcelUuid(uuid(layout)), primary).build();
        AdvertiseData b = new AdvertiseData.Builder().addServiceData(
            new ParcelUuid(uuid(mi ? "ffff" : "0000")), response).build();
        AdvertisingSetParameters params = new AdvertisingSetParameters.Builder()
            .setLegacyMode(true).setScannable(true).setConnectable(true).setInterval(160).build();
        try { radio.startAdvertisingSet(params, a, b, null, null, 0, 0, adv, ui); }
        catch (RuntimeException e) { finishTest("Advertising failed"); }
    }

    private final BluetoothGattServerCallback callbacks = new BluetoothGattServerCallback() {
        private final ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        private BluetoothDevice writer;
        private boolean used;

        @Override public void onServiceAdded(int status, BluetoothGattService service) {
            if (status == BluetoothGatt.GATT_SUCCESS) ui.post(MainActivity.this::advertise);
            else finishTest("GATT service failed");
        }

        private void reply(BluetoothDevice d, int id, boolean ok, int offset, byte[] data) {
            BluetoothGattServer s = server;
            if (s == null) return;
            try { s.sendResponse(d, id, ok ? 0 : BluetoothGatt.GATT_FAILURE, offset, ok ? data : null); }
            catch (RuntimeException e) { finishTest("GATT stopped"); }
        }

        @Override public synchronized void onCharacteristicReadRequest(BluetoothDevice d, int id,
                int offset, BluetoothGattCharacteristic c) {
            byte[] status = session.status;
            boolean ok = !used && STATUS.equals(c.getUuid()) && offset >= 0 && offset <= status.length;
            reply(d, id, ok, offset, ok ? Arrays.copyOfRange(status, offset, status.length) : null);
        }

        @Override public synchronized void onConnectionStateChange(BluetoothDevice d, int status, int state) {
            if (state == BluetoothProfile.STATE_DISCONNECTED && d.equals(writer)) reset();
        }

        private void reset() { writer = null; buffer.reset(); }

        @Override public synchronized void onCharacteristicWriteRequest(BluetoothDevice d, int id,
                BluetoothGattCharacteristic c, boolean prepared, boolean respond, int offset, byte[] data) {
            if (!respond) return;
            if (used || stopped || !WRITE.equals(c.getUuid()) || data == null || data.length == 0 ||
                    offset != buffer.size() || data.length > 512 - offset ||
                    (writer != null && (!d.equals(writer) || !prepared))) {
                reply(d, id, false, offset, null);
                return;
            }
            if (prepared) {
                writer = d;
                buffer.write(data, 0, data.length);
                reply(d, id, true, offset, data);
            } else commit(d, id, data);
        }

        @Override public synchronized void onExecuteWrite(BluetoothDevice d, int id, boolean execute) {
            if (!d.equals(writer)) { reply(d, id, false, 0, null); return; }
            byte[] data = buffer.toByteArray();
            reset();
            if (execute && !used && !stopped) commit(d, id, data);
            else reply(d, id, !execute, 0, null);
        }

        private void commit(BluetoothDevice d, int id, byte[] data) {
            used = true;
            try {
                Handoff.Endpoint endpoint = session.verify(data);
                reply(d, id, true, 0, null);
                ui.post(() -> connect(endpoint));
            } catch (Exception e) {
                reply(d, id, false, 0, null);
                finishTest("Invalid handoff · reopen to retry");
            }
        }
    };

    private void connect(Handoff.Endpoint endpoint) {
        if (stopped) return;
        label.setText("Bluetooth handoff OK\nConnecting over Wi-Fi…");
        try {
            radio.stopAdvertisingSet(adv);
            transfer = new Transfer(this, endpoint);
            transfer.start();
        } catch (Exception e) { finishTest("Wi-Fi setup failed"); }
    }

    void offer() {
        runOnUiThread(() -> {
            if (stopped) return;
            label.setText("Bluetooth + TLS OK\n\nanDropFixture.txt · 13 bytes\nSave in Transfer Lab?");
            button(actions, "Accept", () -> decide(true));
            button(actions, "Reject", () -> decide(false));
        });
    }

    private void decide(boolean accept) {
        actions.removeAllViews();
        label.setText(accept ? "Verifying file…" : "Declining…");
        transfer.decide(accept);
    }

    void finishTest(String message) {
        runOnUiThread(() -> {
            if (stopped) return;
            stopped = true;
            label.setText(message);
            actions.removeAllViews();
            label.setKeepScreenOn(false);
            ui.removeCallbacksAndMessages(null);
            if (transfer != null) transfer.stop();
            try { if (radio != null) radio.stopAdvertisingSet(adv); } catch (RuntimeException ignored) {}
            try { if (server != null) server.close(); } catch (RuntimeException ignored) {}
            server = null;
        });
    }

    @Override public void onStop() {
        if (session != null) { finishTest("Stopped"); finish(); }
        super.onStop();
    }
}
