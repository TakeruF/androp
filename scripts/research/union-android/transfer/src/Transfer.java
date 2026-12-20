// SPDX-License-Identifier: GPL-3.0-only
package com.takeruf.androp.transferlab;

import android.content.Context;
import org.json.JSONObject;
import java.io.*;
import java.net.Proxy;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.security.cert.*;
import java.util.Arrays;
import java.util.concurrent.TimeUnit;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import javax.net.ssl.*;
import okhttp3.*;

final class Transfer extends WebSocketListener {
    static final String NAME = "anDropFixture.txt";
    private static final byte[] DATA = Handoff.utf8("anDropFixture");
    private final MainActivity screen;
    private final Handoff.Endpoint endpoint;
    private final OkHttpClient client;
    private volatile WebSocket socket;
    private volatile String task;
    private volatile int decision;
    private volatile boolean stopped;

    Transfer(MainActivity screen, Handoff.Endpoint endpoint) throws Exception {
        this.screen = screen;
        this.endpoint = endpoint;
        X509TrustManager trust = new X509TrustManager() {
            public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
            public void checkClientTrusted(X509Certificate[] chain, String type) throws CertificateException {
                throw new CertificateException();
            }
            public void checkServerTrusted(X509Certificate[] chain, String type) throws CertificateException {
                try {
                    if (chain.length != 1 || !MessageDigest.isEqual(endpoint.pin,
                        MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded())))
                        throw new CertificateException();
                    chain[0].checkValidity();
                } catch (Exception e) { throw new CertificateException(e); }
            }
        };
        SSLContext tls = SSLContext.getInstance("TLS");
        tls.init(null, new TrustManager[]{trust}, null);
        client = new OkHttpClient.Builder().proxy(Proxy.NO_PROXY).followRedirects(false)
            .retryOnConnectionFailure(false).connectTimeout(8, TimeUnit.SECONDS)
            .callTimeout(15, TimeUnit.SECONDS).sslSocketFactory(tls.getSocketFactory(), trust).build();
    }

    private Request request(String path) {
        return new Request.Builder().url(endpoint.url + path)
            .header("Authorization", "Bearer " + endpoint.bearer).build();
    }

    void start() { socket = client.newWebSocket(request("/websocket"), this); }
    void stop() {
        stopped = true;
        // Closing an idle TLS socket can write close_notify.
        client.dispatcher().executorService().execute(() -> {
            if (socket != null) socket.cancel();
            client.dispatcher().cancelAll();
            client.connectionPool().evictAll();
        });
    }

    @Override public void onClosing(WebSocket ws, int code, String reason) {
        ws.close(1000, null);
        if (!stopped) screen.finishTest("Connection closed before confirmation");
    }

    @Override public void onFailure(WebSocket ws, Throwable e, Response response) {
        if (!stopped) screen.finishTest("Connection failed · " + e.getClass().getSimpleName());
    }

    @Override public void onMessage(WebSocket ws, String text) {
        if (stopped) return;
        try {
            if (text.length() > 4096) throw new IOException();
            String[] parts = text.split("[?]", 2);
            if (parts[0].equals("action:0:versionNegotiation") && task == null &&
                    new JSONObject(parts[1]).getInt("version") == 1) {
                ws.send("ack:0:versionNegotiation?{\"version\":1}");
            } else if (parts[0].equals("action:1:sendRequest") && task == null) {
                JSONObject offer = new JSONObject(parts[1]);
                if (!NAME.equals(offer.getString("fileName")) || offer.getInt("fileCount") != 1 ||
                    offer.getLong("totalSize") != DATA.length ||
                    !offer.getString("taskId").matches("[0-9a-f]{24}")) throw new IOException();
                task = offer.getString("taskId");
                screen.offer();
            } else if (parts[0].equals("ack:2:status") && decision != 0) {
                screen.finishTest(decision == 1 ? "Saved · SHA-256 OK" : "Rejected · no download");
            } else throw new IOException();
        } catch (Exception e) { screen.finishTest("Unexpected message"); }
    }

    private void status(int value) {
        decision = value;
        socket.send("action:2:status?{\"taskId\":\"" + task + "\",\"type\":" + value + "}");
    }

    void decide(boolean accept) {
        if (stopped || task == null) return;
        if (!accept) { status(3); return; }
        client.newCall(request("/download?taskId=" + task)).enqueue(new Callback() {
            @Override public void onFailure(Call c, IOException e) {
                if (!stopped) screen.finishTest("Download failed");
            }
            @Override public void onResponse(Call c, Response response) {
                try (Response r = response) {
                    saveFixture(screen, r, () -> stopped);
                    if (!stopped) status(1);
                } catch (Exception e) { screen.finishTest("Fixture verification failed"); }
            }
        });
    }

    static void saveFixture(Context screen, Response r, java.util.function.BooleanSupplier stopped) throws Exception {
        ResponseBody body = r.body();
        if (r.code() != 200 || body == null || body.contentLength() <= 0 ||
            body.contentLength() > 4096) throw new IOException();
        try (ZipInputStream zip = new ZipInputStream(body.byteStream())) {
            ZipEntry entry = zip.getNextEntry();
            if (entry == null || !NAME.equals(entry.getName()) ||
                entry.getMethod() != ZipEntry.STORED || entry.getSize() != DATA.length)
                throw new IOException();
            byte[] data = new byte[DATA.length];
            new DataInputStream(zip).readFully(data);
            if (zip.read() != -1 || zip.getNextEntry() != null || !Arrays.equals(data, DATA) ||
                    stopped.getAsBoolean()) throw new IOException();
            try (OutputStream out = screen.openFileOutput(NAME, Context.MODE_PRIVATE)) {
                out.write(data);
            }
            verifiedFile(screen);
        }
    }

    static byte[] verifiedFile(Context screen) throws Exception {
        File file = screen.getFileStreamPath(NAME);
        if (file.length() != DATA.length) throw new IOException();
        byte[] saved = Files.readAllBytes(file.toPath());
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        if (!MessageDigest.isEqual(digest.digest(saved), digest.digest(DATA))) throw new IOException();
        return saved;
    }
}
