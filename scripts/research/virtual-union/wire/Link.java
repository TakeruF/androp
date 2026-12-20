// SPDX-License-Identifier: GPL-3.0-only
package local.androp.wire;

import android.app.Activity;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.Proxy;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.InetSocketAddress;
import java.net.Socket;
import javax.net.SocketFactory;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Arrays;
import java.util.Collections;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.zip.ZipInputStream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;
import javax.net.ssl.SSLContext;
import javax.net.ssl.X509TrustManager;
import okhttp3.*;
import org.json.JSONObject;

/** Test-only peer. The transport has no OEM code, the codec has no network permissions. */
public final class Link extends Activity {
    private String host = "127.0.0.1";
    private int port = 38626;
    private InetAddress local;
    private String base() { return "https://" + host + ":" + port; }
    private static final String NAME = "anDropFixture.txt";
    private static final byte[] DATA = "anDropFixture".getBytes(StandardCharsets.US_ASCII);
    private final CompletableFuture<byte[]> finished = new CompletableFuture<>();
    private volatile CompletableFuture<Intent> reply;
    private volatile String step = "start";
    private boolean decline;
    private String profile;
    private String sample;
    private OkHttpClient client;

    private void state(String label) {
        try (var file = openFileOutput("state", MODE_PRIVATE)) {
            file.write(label.getBytes(StandardCharsets.US_ASCII));
        } catch (IOException e) { throw new IllegalStateException(e); }
    }

    private static void check(boolean valid) throws IOException {
        if (!valid) throw new IOException();
    }

    private OkHttpClient pinned(String expected) throws Exception {
        check(expected != null && expected.matches("[0-9a-f]{64}"));
        X509TrustManager trust = new X509TrustManager() {
            public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
            public void checkClientTrusted(X509Certificate[] chain, String type) throws CertificateException {
                throw new CertificateException();
            }
            public void checkServerTrusted(X509Certificate[] chain, String type) throws CertificateException {
                try {
                    check(chain.length == 1);
                    chain[0].checkValidity();
                    StringBuilder hex = new StringBuilder();
                    for (byte b : MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded()))
                        hex.append(String.format("%02x", b & 255));
                    check(expected.contentEquals(hex));
                } catch (Exception e) { throw new CertificateException(e); }
            }
        };
        SSLContext tls = SSLContext.getInstance("TLS");
        tls.init(null, new X509TrustManager[]{trust}, null);
        // The engine uses a one-session certificate with CN anDrop and no IP SAN.
        OkHttpClient.Builder builder = new OkHttpClient.Builder().proxy(Proxy.NO_PROXY).followRedirects(false)
            .retryOnConnectionFailure(false).connectTimeout(6, TimeUnit.SECONDS)
            .readTimeout(20, TimeUnit.SECONDS).protocols(Collections.singletonList(Protocol.HTTP_1_1))
            .sslSocketFactory(tls.getSocketFactory(), trust)
            .hostnameVerifier((name, session) -> host.equals(name));
        if (!local.isLoopbackAddress()) builder.socketFactory(new SocketFactory() {
            public Socket createSocket() throws IOException {
                Socket s = new Socket();
                s.bind(new InetSocketAddress(local, 0));
                return s;
            }
            public Socket createSocket(String s, int p) throws IOException { throw new IOException(); }
            public Socket createSocket(InetAddress s, int p) throws IOException { throw new IOException(); }
            public Socket createSocket(String s, int p, InetAddress l, int n) throws IOException { throw new IOException(); }
            public Socket createSocket(InetAddress s, int p, InetAddress l, int n) throws IOException { throw new IOException(); }
        });
        return builder.build();
    }

    private Intent inspect(Intent intent) throws Exception {
        CompletableFuture<Intent> current = new CompletableFuture<>();
        reply = current;
        intent.setClassName("local.androp.codec", "local.androp.codec.Probe");
        runOnUiThread(() -> startActivityForResult(intent, 12));
        return current.get(12, TimeUnit.SECONDS);
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != 12 || reply == null) return;
        if (result == RESULT_OK && data != null) reply.complete(data);
        else {
            String reason = data == null ? null : data.getStringExtra("failure");
            if (reason != null && reason.matches("[a-zA-Z_0-9]{1,90}")) step = reason;
            reply.completeExceptionally(new IOException());
        }
    }

    // Reproduce the public Android API calls seen in Mi Share and HnNearby.
    // Their actual sender services require system state and are not running.
    // For oppo_union only the control exchange is modeled. Its ZIP is synthetic.
    private byte[] standardArchive(byte[] saved) throws Exception {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        try (ZipOutputStream zip = new ZipOutputStream(bytes)) {
            zip.setLevel(0);
            ZipEntry entry = new ZipEntry("xiaomi".equals(profile) ? "0/" + NAME : NAME);
            if ("xiaomi".equals(profile)) entry.setSize(saved.length);
            zip.putNextEntry(entry);
            zip.write(saved);
            zip.closeEntry();
        }
        return bytes.toByteArray();
    }

    private byte[] downloadZip(String task) throws Exception {
        step = "download";
        Request.Builder builder = new Request.Builder().url(base() + "/download?taskId=" + task);
        if (!local.isLoopbackAddress()) builder.header("Connection", "close");
        if ("xiaomi".equals(profile)) builder.header("Content-Type", "application/x-tar");
        Request req = builder.build();
        byte[] archive;
        try (Response res = client.newCall(req).execute()) {
            check(res.code() == 200 && "application/zip".equals(res.header("Content-Type")));
            check(res.body() != null && res.body().contentLength() > 0 && res.body().contentLength() <= 4096);
            archive = res.body().bytes();
        }
        return archive;
    }

    private byte[] download(String task) throws Exception {
        byte[] archive = downloadZip(task);
        step = "verify_zip";
        byte[] saved;
        try (ZipInputStream in = new ZipInputStream(new ByteArrayInputStream(archive))) {
            var entry = in.getNextEntry();
            check(entry != null && NAME.equals(entry.getName()));
            saved = new byte[DATA.length];
            new java.io.DataInputStream(in).readFully(saved);
            check(Arrays.equals(DATA, saved) && in.read() == -1 && in.getNextEntry() == null);
        }
        step = "inspect_zip";
        Intent result = inspect(new Intent().putExtra("archive", archive).putExtra("profile", profile));
        byte[] returned = result.getByteArrayExtra("returned");
        check(returned != null && returned.length > 0 && returned.length <= 4096);
        try (var out = openFileOutput(NAME, MODE_PRIVATE)) { out.write(saved); }
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        check(Arrays.equals(sha.digest(DATA), sha.digest(Files.readAllBytes(getFileStreamPath(NAME).toPath()))));
        return profile.startsWith("vivo") ? returned : standardArchive(saved);
    }

    private final WebSocketListener handler = new WebSocketListener() {
        private int phase;
        private String task;
        private byte[] returned;
        @Override public void onMessage(WebSocket ws, String raw) {
            try {
                check(raw.length() < 2048);
                String[] p = raw.split("[?]", 2);
                if (phase == 0) {
                    check(p[0].equals("action:0:versionNegotiation") && new JSONObject(p[1]).getInt("version") == 1);
                    JSONObject reply = new JSONObject().put("version", 1);
                    if ("xiaomi".equals(profile)) reply.put("threadLimit", 5);
                    if ("honor".equals(profile)) reply.put("versions", new org.json.JSONArray().put(1));
                    check(ws.send("ack:0:versionNegotiation?" + reply));
                } else if (phase == 1) {
                    step = "inspect_offer";
                    check(p[0].equals("action:1:sendRequest"));
                    task = new JSONObject(p[1]).getString("taskId");
                    check(task.matches("[a-f0-9]{32}"));
                    if (sample != null) {
                        FormatTrial trial = new FormatTrial(profile, sample);
                        trial.offer(new JSONObject(p[1]), task);
                        step = "preview";
                        trial.fetchPreview(client, base(), task);
                        byte[] zip = downloadZip(task);
                        step = "format_zip";
                        trial.unpack(zip);
                        step = "format_codec";
                        inspect(new Intent().putExtra("frame", raw).putExtra("mediaProfile", profile)
                                .putExtra("archive", zip));
                        step = "mediastore";
                        trial.verifyStorage(Link.this, task);
                    } else {
                        inspect(new Intent().putExtra("frame", raw));
                        if (!decline) returned = download(task);
                    }
                    step = "status";
                    check(ws.send("action:2:status?" + new JSONObject().put("taskId", task).put("type", decline ? 3 : 1)));
                } else {
                    check(phase == 2 && p[0].equals("ack:2:status"));
                    JSONObject ack = new JSONObject(p[1]);
                    check(task.equals(ack.getString("taskId")) && ack.getInt("type") == (decline ? 3 : 1));
                    finished.complete(returned);
                    ws.close(1000, "done");
                }
                phase++;
            } catch (Exception e) { finished.completeExceptionally(e); }
        }
        @Override public void onFailure(WebSocket ws, Throwable e, Response response) {
            finished.completeExceptionally(e);
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (!"ranchu".equals(Build.HARDWARE)) { finish(); return; }
        profile = getIntent().getStringExtra("profile");
        if (profile == null || !profile.matches("decline|xiaomi|honor|vivo|vivo_file|vivo_uri|oppo_union")) {
            finish();
            return;
        }
        decline = "decline".equals(profile);
        sample = getIntent().getStringExtra("sample");
        if (sample != null && (getIntent().hasExtra("owner") || !profile.matches("xiaomi|honor|vivo")
                || !sample.matches("pdf|photo|images|mixed|pdf_first"))) {
            finish();
            return;
        }
        new Thread(() -> {
            try {
                state("starting");
                local = InetAddress.getByName(host);
                if (getIntent().hasExtra("owner")) {
                    check(getPackageName().equals(getCallingPackage()));
                    InetAddress owner = InetAddress.getByAddress(getIntent().getByteArrayExtra("owner"));
                    local = InetAddress.getByAddress(getIntent().getByteArrayExtra("local"));
                    port = getIntent().getIntExtra("port", 0);
                    check(port > 1023 && port <= 65535 && !owner.equals(local) &&
                            owner.isSiteLocalAddress() && local.isSiteLocalAddress() &&
                            NetworkInterface.getByInetAddress(local).getName().startsWith("p2p"));
                    host = owner.getHostAddress();
                }
                client = pinned(getIntent().getStringExtra("pin"));
                step = "negotiation";
                client.newWebSocket(new Request.Builder().url(base() + "/websocket").build(), handler);
                byte[] result = finished.get(45, TimeUnit.SECONDS);
                if (sample != null) {
                    state("media_complete");
                    return;
                }
                if (decline) {
                    check(!getFileStreamPath(NAME).exists());
                    state("declined");
                    return;
                }
                step = "return";
                ReturnServer.send(this, result, profile, local);
                state("complete");
            } catch (Exception e) {
                Throwable cause = e;
                while (cause.getCause() != null && cause != cause.getCause()) cause = cause.getCause();
                state("failed_" + step + "_" + cause.getClass().getSimpleName());
            } finally {
                if (client != null) {
                    client.dispatcher().cancelAll();
                    client.connectionPool().evictAll();
                    client.dispatcher().executorService().shutdown();
                }
                runOnUiThread(this::finish);
            }
        }).start();
    }
}
