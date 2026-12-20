// SPDX-License-Identifier: GPL-3.0-only
package com.takeruf.androp.transferlab;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.Proxy;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Locale;
import java.util.concurrent.TimeUnit;
import java.util.zip.*;
import javax.net.ssl.*;
import okhttp3.*;
import okio.ByteString;
import org.json.JSONObject;

/** Single, explicitly paired Wi-Fi session. No BLE, discovery, or file picker. */
final class PairTransfer extends WebSocketListener {
    private enum Step { CONNECT, PAIR, VERSION, OFFER, DECIDE, DOWNLOAD, DECLINE, SAVED,
                        RETURN, READ, NEGOTIATE, APPROVE, STATUS, DONE }
    private final PairActivity screen;
    private final String url;
    private final OkHttpClient client;
    private final SecureRandom random = new SecureRandom();
    private WebSocket socket;
    private volatile Step step = Step.CONNECT;
    private String task;
    private ByteString fixture;

    PairTransfer(PairActivity screen, String address, String code) throws Exception {
        this.screen = screen;
        if (!code.matches("[0-9]{12}") || !address.matches("[0-9]{1,3}([.][0-9]{1,3}){3}:[0-9]{1,5}"))
            throw new IllegalArgumentException();
        String[] parts = address.split(":");
        int port = Integer.parseInt(parts[1]);
        byte[] octets = new byte[4];
        String[] fields = parts[0].split("[.]");
        for (int i = 0; i < 4; i++) {
            int n = Integer.parseInt(fields[i]);
            if (n > 255 || !Integer.toString(n).equals(fields[i])) throw new IllegalArgumentException();
            octets[i] = (byte)n;
        }
        if (port < 1024 || port > 65535 || !InetAddress.getByAddress(octets).isSiteLocalAddress())
            throw new IllegalArgumentException();
        url = "https://" + parts[0] + ":" + port;
        X509TrustManager trust = new X509TrustManager() {
            private byte[] firstPin;
            public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
            public void checkClientTrusted(X509Certificate[] chain, String type) throws CertificateException {
                throw new CertificateException();
            }
            public synchronized void checkServerTrusted(X509Certificate[] chain, String type)
                    throws CertificateException {
                try {
                    chain[0].checkValidity();
                    byte[] pin = MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded());
                    long prefix = 0;
                    for (int i = 0; i < 5; i++) prefix = (prefix << 8) | (pin[i] & 255);
                    if (prefix % 1_000_000_000_000L != Long.parseLong(code) ||
                            (firstPin != null && !MessageDigest.isEqual(pin, firstPin)))
                        throw new CertificateException();
                    // Subsequent connections, including the download, must match all 32 bytes.
                    firstPin = pin;
                } catch (Exception invalid) { throw new CertificateException(); }
            }
        };
        SSLContext tls = SSLContext.getInstance("TLS");
        tls.init(null, new TrustManager[]{trust}, null);
        // Keep OkHttp's default IP SAN check in addition to the session pin.
        client = new OkHttpClient.Builder().sslSocketFactory(tls.getSocketFactory(), trust)
            .proxy(Proxy.NO_PROXY).followRedirects(false).followSslRedirects(false)
            .connectionPool(new ConnectionPool(0, 1, TimeUnit.SECONDS))
            .retryOnConnectionFailure(false).connectTimeout(8, TimeUnit.SECONDS)
            .callTimeout(15, TimeUnit.SECONDS).build();
    }

    private Request request(String path) {
        return new Request.Builder().url(url + path).build();
    }

    synchronized void start() {
        try { socket = client.newWebSocket(request("/websocket"), this); }
        catch (RuntimeException error) { fail(); }
    }

    synchronized void stop() {
        if (step == Step.DONE) return;
        step = Step.DONE;
        client.dispatcher().executorService().execute(() -> {
            if (socket != null) socket.cancel();
            client.dispatcher().cancelAll();
        });
    }

    private synchronized void fail() {
        if (step == Step.DONE) return;
        stop();
        screen.complete("Connection failed", "连接失败，请检查地址、配对码和网络。");
    }

    private void finish(String message, String chinese) {
        step = Step.DONE;
        socket.close(1000, null);
        screen.complete(message, chinese);
    }

    private void send(String message) {
        if (!socket.send(message)) fail();
    }

    @Override public synchronized void onOpen(WebSocket ws, Response response) {
        if (step != Step.CONNECT) return;
        String digits = String.format(Locale.ROOT, "%06d", random.nextInt(1_000_000));
        step = Step.PAIR;
        screen.challenge(digits);
        send("action:0:pair?{\"check\":\"" + digits + "\"}");
    }

    @Override public void onFailure(WebSocket ws, Throwable error, Response response) { fail(); }
    @Override public void onClosing(WebSocket ws, int code, String reason) { fail(); }
    @Override public void onMessage(WebSocket ws, ByteString bytes) { fail(); }

    @Override public synchronized void onMessage(WebSocket ws, String text) {
        if (step == Step.DONE) return;
        try {
            if (text.length() > 4096) throw new IOException();
            String[] parts = text.split("[?]", 2);
            String command = parts[0];
            JSONObject data = new JSONObject(parts.length == 2 ? parts[1] : "{}");
            if (step == Step.PAIR && command.equals("ack:0:pair")) {
                if (!Boolean.TRUE.equals(data.get("accepted"))) {
                    finish("Pairing failed", "Mac 未确认配对。");
                    return;
                }
                step = Step.VERSION;
            } else if (step == Step.VERSION && command.equals("action:0:versionNegotiation")
                    && data.getInt("version") == 1) {
                step = Step.OFFER;
                send("ack:0:versionNegotiation?{\"version\":1}");
            } else if (step == Step.OFFER && command.equals("action:1:sendRequest")) {
                task = data.getString("taskId");
                if (!task.matches("[0-9a-f]{24}") || !Transfer.NAME.equals(data.getString("fileName"))
                        || data.getInt("fileCount") != 1 || data.getLong("totalSize") != 13)
                    throw new IOException();
                step = Step.DECIDE;
                screen.offer();
            } else if (command.equals("ack:2:status") && step == Step.DECLINE) {
                finish("Rejected · no download", "已拒绝，未下载文件。");
            } else if (command.equals("ack:2:status") && step == Step.SAVED) {
                step = Step.RETURN;
                screen.received();
            } else if (step == Step.NEGOTIATE && command.equals("ack:0:versionNegotiation")
                    && data.getInt("version") == 1) {
                step = Step.APPROVE;
                send("action:1:sendRequest?{\"id\":\"" + task + "\",\"fileCount\":1,\"totalSize\":13,"
                    + "\"file\":[{\"name\":\"" + Transfer.NAME + "\",\"size\":13}]}");
            } else if (step == Step.APPROVE && command.equals("ack:1:sendRequest")
                    && data.getJSONArray("versions").getInt(0) == 1) {
                step = Step.STATUS;
                if (!socket.send(fixture)) fail();
            } else if ((step == Step.APPROVE || step == Step.STATUS)
                    && command.equals("action:2:status") && task.equals(data.getString("taskId"))) {
                String type = data.getString("type");
                if ("1".equals(type) && step == Step.STATUS) {
                    send("ack:2:status?{}");
                    finish("Round trip · SHA-256 OK", "往返传输完成，文件校验通过。");
                } else if ("3".equals(type)) {
                    send("ack:2:status?{}");
                    finish("Mac declined", "Mac 已拒绝接收。");
                } else if ("2".equals(type)) {
                    send("ack:2:status?{}");
                    finish("Mac reported failure", "Mac 报告传输失败。");
                } else throw new IOException();
            } else throw new IOException();
        } catch (Exception invalid) { fail(); }
    }

    private synchronized void status(int value) {
        if (step == Step.DONE) return;
        step = value == 1 ? Step.SAVED : Step.DECLINE;
        send("action:2:status?{\"taskId\":\"" + task + "\",\"type\":" + value + "}");
    }

    synchronized void decide(boolean accept) {
        if (step != Step.DECIDE) return;
        if (!accept) { status(3); return; }
        step = Step.DOWNLOAD;
        client.newCall(request("/download?taskId=" + task)).enqueue(new Callback() {
            @Override public void onFailure(Call call, IOException error) { fail(); }
            @Override public void onResponse(Call call, Response response) {
                try (Response r = response) {
                    Transfer.saveFixture(screen, r, () -> step != Step.DOWNLOAD);
                    status(1);
                } catch (Exception invalid) { fail(); }
            }
        });
    }

    synchronized void sendBack() {
        if (step != Step.RETURN) return;
        step = Step.READ;
        client.dispatcher().executorService().execute(() -> {
            try {
                byte[] data = Transfer.verifiedFile(screen);
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                try (ZipOutputStream zip = new ZipOutputStream(out)) {
                    CRC32 crc = new CRC32();
                    crc.update(data);
                    ZipEntry entry = new ZipEntry(Transfer.NAME);
                    entry.setMethod(ZipEntry.STORED);
                    entry.setSize(data.length);
                    entry.setCompressedSize(data.length);
                    entry.setCrc(crc.getValue());
                    zip.putNextEntry(entry);
                    zip.write(data);
                    zip.closeEntry();
                }
                byte[] id = new byte[12];
                random.nextBytes(id);
                synchronized (PairTransfer.this) {
                    if (step != Step.READ) return;
                    task = ByteString.of(id).hex();
                    fixture = ByteString.of(out.toByteArray());
                    step = Step.NEGOTIATE;
                    send("action:0:versionNegotiation?{\"versions\":[1]}");
                }
            } catch (Exception error) { fail(); }
        });
    }
}
