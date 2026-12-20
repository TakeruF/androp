// SPDX-License-Identifier: GPL-3.0-only
// Foreground-only BLE fixture. Never launches a Wi-Fi or file-transfer service.
package com.takeruf.androp.catlab;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattServer;
import android.bluetooth.BluetoothGattServerCallback;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.AdvertiseData;
import android.bluetooth.le.AdvertisingSet;
import android.bluetooth.le.AdvertisingSetCallback;
import android.bluetooth.le.AdvertisingSetParameters;
import android.bluetooth.le.BluetoothLeAdvertiser;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelUuid;
import android.util.Log;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.ScrollView;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Base64;
import java.util.UUID;

public final class MainActivity extends Activity {
    private static final String TAG = "AnDropBleLab";
    private static final String[] PERMISSIONS = {
        Manifest.permission.BLUETOOTH_ADVERTISE, Manifest.permission.BLUETOOTH_CONNECT
    };
    private final Handler ui = new Handler(Looper.getMainLooper());
    private volatile BluetoothGattServer server;
    private volatile byte[] status;
    private BluetoothLeAdvertiser advertiser;
    private TextView label;
    private boolean started;
    private boolean ended;
    private boolean advertising;
    private Fixture fixture;
    private final byte[] token = new byte[2];
    private boolean compare;
    private int phase;
    private final int[] successes = new int[Fixture.COMPARISON.length];
    private final int[] failures = new int[Fixture.COMPARISON.length];
    private int lastError;
    private AdvertisingSetCallback current;

    private void report(String message) {
        Log.i(TAG, message);
        ui.post(() -> label.append("\n" + message));
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER);
        layout.setPadding(40, 100, 40, 100);
        label = new TextView(this);
        label.setTextSize(19);
        label.setText("anDrop BLE Lab 0.5\n\n" + Fixture.NAME + " · 120 seconds\nBLE test only. No file transfer.\n");
        layout.addView(label);
        String mode = getIntent().getStringExtra("format");
        if (mode == null) {
            LinearLayout chooser = new LinearLayout(this);
            chooser.setOrientation(LinearLayout.VERTICAL);
            layout.addView(chooser);
            addChoice(chooser, "Compare · Xiaomi / vivo / HONOR", "compare");
            addChoice(chooser, "Xiaomi", "mi-unknown");
            addChoice(chooser, "vivo", "vivo");
            addChoice(chooser, "iQOO", "iqoo");
            addChoice(chooser, "HONOR", "honor");
            addChoice(chooser, "Meizu", "meizu");
            addChoice(chooser, "nubia", "nubia");
            addChoice(chooser, "Lenovo", "lenovo");
            addChoice(chooser, "CatShare", "cat");
        }
        Button stop = new Button(this);
        stop.setText("Stop");
        stop.setOnClickListener(v -> finish());
        layout.addView(stop);
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(layout);
        setContentView(scroll);
        if (mode != null) choose(mode);
    }

    private void addChoice(LinearLayout chooser, String title, String mode) {
        Button button = new Button(this);
        button.setText(title);
        button.setAllCaps(false);
        button.setOnClickListener(v -> {
            chooser.setVisibility(android.view.View.GONE);
            choose(mode);
        });
        chooser.addView(button);
    }

    private void choose(String mode) {
        if (fixture != null || ended) return;
        compare = mode.equals("compare");
        new SecureRandom().nextBytes(token);
        try {
            fixture = new Fixture(compare ? Fixture.COMPARISON[0] : mode, token);
        } catch (IllegalArgumentException e) {
            report("Unknown fixture");
            return;
        }
        report("Synthetic fixture · " + mode);
        if (allowed()) start();
        else requestPermissions(PERMISSIONS, 1);
    }

    private boolean allowed() {
        for (String p : PERMISSIONS) {
            if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) return false;
        }
        return true;
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] result) {
        super.onRequestPermissionsResult(code, permissions, result);
        if (allowed()) start();
        else report("Bluetooth permission denied");
    }

    private void start() {
        if (started || ended) return;
        started = true;
        ui.postDelayed(this::finish, 120_000);
        try {
            BluetoothManager manager = getSystemService(BluetoothManager.class);
            advertiser = manager.getAdapter().getBluetoothLeAdvertiser();
            if (advertiser == null) {
                report("Bluetooth advertising unavailable");
                return;
            }
            if (compare) {
                label.setKeepScreenOn(true);
                advertise();
                return;
            }
            KeyPairGenerator generator = KeyPairGenerator.getInstance("EC");
            generator.initialize(256);
            String key = Base64.getEncoder().encodeToString(generator.generateKeyPair().getPublic().getEncoded());
            status = ("{\"state\":0,\"key\":\"" + key
                + "\",\"mac\":\"02:00:00:00:00:00\",\"catShare\":7}").getBytes(StandardCharsets.UTF_8);
            server = manager.openGattServer(this, gatt);
            BluetoothGattService service = new BluetoothGattService(Fixture.SERVICE, BluetoothGattService.SERVICE_TYPE_PRIMARY);
            // Match the advertised characteristic properties. The callback rejects every write.
            for (UUID id : new UUID[]{Fixture.STATUS, Fixture.P2P}) {
                service.addCharacteristic(new BluetoothGattCharacteristic(id,
                    BluetoothGattCharacteristic.PROPERTY_READ | BluetoothGattCharacteristic.PROPERTY_WRITE,
                    BluetoothGattCharacteristic.PERMISSION_READ | BluetoothGattCharacteristic.PERMISSION_WRITE));
            }
            if (server == null || !server.addService(service)) {
                report("GATT unavailable");
                advertise();
            }
        } catch (Exception e) {
            report("Start failed " + e.getClass().getSimpleName());
        }
    }

    private final BluetoothGattServerCallback gatt = new BluetoothGattServerCallback() {
        @Override public void onServiceAdded(int code, BluetoothGattService service) {
            report("GATT service status=" + code);
            ui.post(() -> advertise());
        }

        @Override public void onCharacteristicReadRequest(BluetoothDevice device, int request,
                int offset, BluetoothGattCharacteristic characteristic) {
            BluetoothGattServer s = server;
            if (s == null) return;
            byte[] value = status;
            boolean valid = characteristic.getUuid().equals(Fixture.STATUS) && offset >= 0 && offset <= value.length;
            try {
                s.sendResponse(device, request, valid ? BluetoothGatt.GATT_SUCCESS : BluetoothGatt.GATT_READ_NOT_PERMITTED,
                    offset, valid ? Arrays.copyOfRange(value, offset, value.length) : null);
                if (valid) Log.i(TAG, "9954 read offset=" + offset);
            } catch (RuntimeException e) {
                Log.i(TAG, "GATT read no longer available");
            }
        }

        @Override public void onCharacteristicWriteRequest(BluetoothDevice device, int request,
                BluetoothGattCharacteristic characteristic, boolean prepared, boolean response, int offset, byte[] value) {
            BluetoothGattServer s = server;
            if (s == null || !response) return;
            try {
                s.sendResponse(device, request, BluetoothGatt.GATT_WRITE_NOT_PERMITTED, offset, null);
            } catch (RuntimeException e) {
                Log.i(TAG, "GATT closed");
            }
        }
    };

    private void showProgress(String state) {
        StringBuilder text = new StringBuilder("BLE Lab 0.5 · Compare\nKeep this screen open.\nMac → Compare Lab · 40 s\n\n");
        for (int i = 0; i < successes.length; i++) {
            text.append(Fixture.COMPARISON[i]).append("   OK ").append(successes[i])
                .append("   Errors ").append(failures[i]).append("\n");
        }
        if (lastError != 0) text.append("Last error ").append(lastError).append("\n");
        label.setText(text.append("\n").append(state));
    }

    private void nextPhase() {
        if (ended) return;
        current = null;
        advertising = false;
        phase = (phase + 1) % Fixture.COMPARISON.length;
        fixture = new Fixture(Fixture.COMPARISON[phase], token);
        ui.postDelayed(this::advertise, 150);
    }

    private final class Callback extends AdvertisingSetCallback {
        @Override public void onAdvertisingSetStarted(AdvertisingSet set, int power, int code) {
            if (ended || current != this) return;
            if (!compare) {
                report("BLE advertising status=" + code);
                return;
            }
            ui.removeCallbacks(watchdog);
            String mode = Fixture.COMPARISON[phase];
            Log.i(TAG, "Compare " + mode + " status=" + code);
            if (code != ADVERTISE_SUCCESS) {
                failures[phase]++;
                lastError = code;
                showProgress("Start failed · " + mode);
                ui.postDelayed(MainActivity.this::nextPhase, 1200);
                return;
            }
            successes[phase]++;
            showProgress("Advertising · " + mode);
            ui.postDelayed(() -> {
                if (ended || current != this) return;
                try {
                    ui.postDelayed(watchdog, 4000);
                    advertiser.stopAdvertisingSet(this);
                } catch (RuntimeException error) {
                    failed("Stop failed");
                }
            }, 2200);
        }

        @Override public void onAdvertisingSetStopped(AdvertisingSet set) {
            if (!compare || ended || current != this) return;
            ui.removeCallbacks(watchdog);
            nextPhase();
        }
    }

    private final Runnable watchdog = () -> failed("Bluetooth callback timed out");

    private void failed(String reason) {
        failures[phase]++;
        showProgress(reason + " · " + Fixture.COMPARISON[phase] + "\nStop and retry.");
        shutdown();
    }

    private void advertise() {
        if (ended || advertising) return;
        advertising = true;
        try {
            AdvertiseData primary = new AdvertiseData.Builder()
                .addServiceUuid(new ParcelUuid(Fixture.DISCOVERY))
                .addServiceData(new ParcelUuid(fixture.primaryKey), fixture.primary).build();
            AdvertiseData response = new AdvertiseData.Builder()
                .addServiceData(new ParcelUuid(fixture.responseKey), fixture.response).build();
            AdvertisingSetParameters parameters = new AdvertisingSetParameters.Builder()
                .setLegacyMode(true).setScannable(true).setConnectable(true)
                .setInterval(160).setTxPowerLevel(1).build();
            current = new Callback();
            if (compare) {
                showProgress("Starting · " + Fixture.COMPARISON[phase]);
                ui.postDelayed(watchdog, 4000);
            }
            advertiser.startAdvertisingSet(parameters, primary, response, null, null, 0, 0, current, ui);
        } catch (Exception e) {
            if (compare) failed("Advertising failed " + e.getClass().getSimpleName());
            else report("Advertising failed " + e.getClass().getSimpleName());
        }
    }

    @Override protected void onStop() {
        super.onStop();
        if (started) {
            shutdown();
            finish();
        }
    }

    @Override protected void onDestroy() {
        shutdown();
        super.onDestroy();
    }

    private void shutdown() {
        if (ended) return;
        ended = true;
        label.setKeepScreenOn(false);
        ui.removeCallbacksAndMessages(null);
        try {
            if (advertising && current != null) advertiser.stopAdvertisingSet(current);
        } catch (RuntimeException e) {
            Log.i(TAG, "Advertising unavailable");
        }
        try {
            if (server != null) server.close();
        } catch (RuntimeException e) {
            Log.i(TAG, "GATT unavailable");
        }
        server = null;
        Log.i(TAG, "Stopped");
    }
}
