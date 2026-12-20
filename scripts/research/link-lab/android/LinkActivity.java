// SPDX-License-Identifier: GPL-3.0-only
package local.androp.linklab;

import android.Manifest;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.function.BooleanSupplier;
import local.androp.p2plab.MainActivity;
import local.androp.wire.ReturnServer;
import org.json.JSONObject;

/** Manual foreground test. The only file is the built-in 13-byte fixture. */
public final class LinkActivity extends MainActivity {
    @Override protected String[] permissions() {
        return new String[] {Manifest.permission.NEARBY_WIFI_DEVICES,
                Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT};
    }
    @Override protected String labTitle() { return "anDrop Link Lab    0.2 β"; }
    @Override protected String instructions() {
        return "USB で接続した Mac の試験用アプリと照合し、Bluetooth で接続情報を渡します。画面は開いたままにしてください。";
    }
    @Override protected String scope() {
        return "送信するのはテスト用の 13 バイトだけです。画面を閉じると停止します。最長 3 分で自動終了します。";
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        deleteFile("pair");
        deleteFile("link_stage");
    }
    @Override protected FileTrial fileTrial() { return this::transfer; }

    private String transfer(InterfaceAddress ip, String ssid, String password, int freq,
                            BooleanSupplier active) throws Exception {
        // A fresh challenge prevents reusing any previous USB pairing file.
        deleteFile("pair");
        byte[] nonce = new byte[16];
        new SecureRandom().nextBytes(nonce);
        String challenge = Envelope.hex(nonce);
        save("challenge", challenge);
        state("pairing");
        progress("USB で Mac の試験セッションを確認中…");
        try {
            long end = SystemClock.elapsedRealtime() + 45000;
            while (!getFileStreamPath("pair").isFile()) {
                if (!active.getAsBoolean() || SystemClock.elapsedRealtime() > end) throw new IOException();
                Thread.sleep(120);
            }
            JSONObject config;
            try (var in = openFileInput("pair")) {
                if (in.available() > 512) throw new IOException();
                config = new JSONObject(new String(in.readAllBytes(), StandardCharsets.US_ASCII));
            }
            deleteFile("pair");
            if (!challenge.equals(config.getString("challenge"))) throw new IOException();
            String keyHash = config.getString("hash");
            byte[] secret = Base64.getDecoder().decode(config.getString("secret"));
            if (!keyHash.matches("[0-9a-f]{64}") || secret.length != 32) throw new IOException();
            InetAddress listen = "ranchu".equals(Build.HARDWARE) ?
                    InetAddress.getByName("127.0.0.1") : ip.getAddress();
            state("starting_tls");
            ReturnServer.sendFixture(this, listen, new ReturnServer.LabLink() {
                public boolean active() { return active.getAsBoolean(); }
                public void exchange(int port, byte[] pin) throws Exception {
                    Envelope envelope = new Envelope(ssid, password, port, freq, secret, keyHash);
                    // Neither the SSID nor the passphrase is sent through USB.
                    save("endpoint", new JSONObject().put("host", ip.getAddress().getHostAddress())
                            .put("digest", envelope.digest()).put("pin", Envelope.hex(pin))
                            .put("challenge", challenge).toString());
                    progress("Mac の Bluetooth 信号を確認中…");
                    LinkClient.exchange(LinkActivity.this, keyHash, envelope::seal, active, step -> {
                        state(step);
                        try { save("link_stage", step); } catch (IOException ignored) {}
                    });
                    if (!active()) throw new IOException();
                    progress("Bluetooth で照合しました。Mac からの接続を待っています。");
                }
            });
            return "Mac から 13 バイトの受信完了通知が届きました。";
        } finally {
            deleteFile("challenge");
            deleteFile("pair");
            deleteFile("pair.tmp");
            deleteFile("endpoint");
        }
    }
}
