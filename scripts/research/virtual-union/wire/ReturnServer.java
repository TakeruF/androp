// SPDX-License-Identifier: GPL-3.0-only
package local.androp.wire;

import android.content.Context;
import android.os.Build;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.spec.ECGenParameterSpec;
import java.util.Collections;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import okhttp3.Protocol;
import okhttp3.Response;
import okhttp3.WebSocket;
import okhttp3.WebSocketListener;
import okhttp3.mockwebserver.Dispatcher;
import okhttp3.mockwebserver.MockResponse;
import okhttp3.mockwebserver.MockWebServer;
import okhttp3.mockwebserver.RecordedRequest;
import okio.Buffer;
import org.json.JSONObject;

/** One synthetic return transfer on guest loopback or the verified lab P2P interface. */
public final class ReturnServer extends WebSocketListener {
    private static final String ALIAS = "androp-wire-temporary";
    private final String task = UUID.randomUUID().toString().replace("-", "");
    private final CompletableFuture<Void> finished = new CompletableFuture<>();
    private final CountDownLatch approved = new CountDownLatch(1);
    private final AtomicBoolean connected = new AtomicBoolean();
    private final AtomicBoolean downloaded = new AtomicBoolean();
    private volatile WebSocket channel;
    private boolean offered, confirmed;
    private final String profile;

    private ReturnServer(String profile) {
        this.profile = profile;
    }

    public static void send(Context ctx, byte[] archive, String profile, InetAddress local) throws Exception {
        if (!"ranchu".equals(Build.HARDWARE) && !"goldfish".equals(Build.HARDWARE))
            throw new IOException("Dedicated emulator required");
        run(ctx, archive, profile, local, null);
    }

    public interface LabLink {
        void exchange(int port, byte[] certificate) throws Exception;
        boolean active();
    }

    /** Separate, interactive Link Lab only. Never serve caller-supplied files. */
    public static void sendFixture(Context ctx, InetAddress local, LabLink link) throws Exception {
        if (!"local.androp.linklab".equals(ctx.getPackageName()) || link == null || !link.active())
            throw new IOException("Link Lab session required");
        if (!("ranchu".equals(Build.HARDWARE) && local.isLoopbackAddress())) {
            java.net.NetworkInterface nic = java.net.NetworkInterface.getByInetAddress(local);
            if (!local.isSiteLocalAddress() || nic == null || !nic.getName().startsWith("p2p") || !nic.isUp())
                throw new IOException("Dedicated P2P link required");
        }
        var bytes = new java.io.ByteArrayOutputStream();
        try (var zip = new java.util.zip.ZipOutputStream(bytes)) {
            zip.setLevel(0);
            zip.putNextEntry(new java.util.zip.ZipEntry("anDropFixture.txt"));
            zip.write("anDropFixture".getBytes(StandardCharsets.US_ASCII));
            zip.closeEntry();
        }
        run(ctx, bytes.toByteArray(), "oppo_union", local, link);
    }

    private static void run(Context ctx, byte[] archive, String profile, InetAddress local, LabLink link) throws Exception {
        if (archive.length == 0 || archive.length > 4096) throw new IOException("Unexpected ZIP size");
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        try {
            KeyPairGenerator generator = KeyPairGenerator.getInstance("EC", "AndroidKeyStore");
            generator.initialize(new KeyGenParameterSpec.Builder(ALIAS,
                    KeyProperties.PURPOSE_SIGN | KeyProperties.PURPOSE_VERIFY)
                    .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                    .setDigests(KeyProperties.DIGEST_NONE, KeyProperties.DIGEST_SHA256)
                    .build());
            generator.generateKeyPair();
            KeyManagerFactory keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
            keys.init(store, null);
            SSLContext tls = SSLContext.getInstance("TLS");
            tls.init(keys.getKeyManagers(), null, null);
            byte[] pin = java.security.MessageDigest.getInstance("SHA-256")
                    .digest(store.getCertificate(ALIAS).getEncoded());
            new ReturnServer(profile).serve(ctx, archive, tls, local, link, pin);
        } finally {
            store.deleteEntry(ALIAS);
        }
    }

    private void serve(Context ctx, byte[] archive, SSLContext tls, InetAddress local,
                       LabLink link, byte[] pin) throws Exception {
        try (MockWebServer server = new MockWebServer()) {
            server.setProtocols(Collections.singletonList(Protocol.HTTP_1_1));
            server.useHttps(tls.getSocketFactory(), false);
            server.setDispatcher(new Dispatcher() {
                @Override public MockResponse dispatch(RecordedRequest request) throws InterruptedException {
                    if ("GET".equals(request.getMethod())) {
                        if ("/websocket".equals(request.getPath())
                                && "websocket".equalsIgnoreCase(request.getHeader("Upgrade"))
                                && connected.compareAndSet(false, true))
                            return new MockResponse().withWebSocketUpgrade(ReturnServer.this);
                        // HTTP and WebSocket callbacks run on separate threads.
                        if (("/download?taskId=" + task).equals(request.getPath())
                                && approved.await(3, TimeUnit.SECONDS)
                                && downloaded.compareAndSet(false, true))
                            return new MockResponse().setHeader("Content-Type", "application/zip").setHeader("Connection", "close")
                                    .setBody(new Buffer().write(archive));
                    }
                    finished.completeExceptionally(new IOException("Unexpected HTTP request"));
                    return new MockResponse().setResponseCode(403);
                }
            });
            server.start(local, link == null ? 38627 : 0);
            try {
                if (link != null) link.exchange(server.getPort(), pin);
                try (OutputStream state = ctx.openFileOutput("state", Context.MODE_PRIVATE)) {
                    state.write("serving".getBytes(StandardCharsets.US_ASCII));
                }
                long end = System.nanoTime() + TimeUnit.SECONDS.toNanos(60);
                while (!finished.isDone()) {
                    if (link != null && !link.active()) throw new IOException("Stopped");
                    if (System.nanoTime() >= end) throw new java.util.concurrent.TimeoutException();
                    try { finished.get(200, TimeUnit.MILLISECONDS); }
                    catch (java.util.concurrent.TimeoutException pending) { /* poll cancellation */ }
                }
                finished.get();
            } finally {
                // A server WebSocket has no client Call to cancel.
                if (channel != null && (!finished.isDone() || finished.isCompletedExceptionally()))
                    channel.close(1001, "aborted");
            }
        }
    }

    @Override public void onOpen(WebSocket socket, Response response) {
        channel = socket;
        // Replay the order and delay of OShare 17.25.5 without blocking the
        // reader. A premature bandwidth ACK must fail onMessage below.
        if ("oppo_union".equals(profile)) {
            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(() -> {
                if (!finished.isDone() && !socket.send("action:0:versionNegotiation?{\"versions\":[1]}"))
                    finished.completeExceptionally(new IOException("Delayed negotiation failed"));
            }, 500);
            return;
        }
        String hello = profile.startsWith("vivo") ? "{\"versions\":[1]}" : "{\"version\":1,\"versions\":[1]}";
        if (!socket.send("action:0:versionNegotiation?" + hello))
            finished.completeExceptionally(new IOException("Negotiation failed"));
    }

    @Override public void onMessage(WebSocket socket, String message) {
        try {
            if (message.length() > 4096) throw new IOException("Oversize control frame");
            String[] parts = message.split("[?]", 2);
            int offerIndex = "oppo_union".equals(profile) ? 0 : 1;
            if (!offered && "ack:0:versionNegotiation".equals(parts[0])
                    && new JSONObject(parts[1]).getInt("version") == 1) {
                offered = true;
                JSONObject offer = new JSONObject().put("id", task)
                        .put("senderId", task.substring(0, 12)).put("senderName", "anDropLab")
                        .put("fileName", "anDropFixture.txt").put("fileCount", 1)
                        .put("mimeType", "text/plain").put("totalSize", 13);
                if ("xiaomi".equals(profile)) offer.put("taskId", task);
                if (!socket.send("action:" + offerIndex + ":sendRequest?" + offer)) throw new IOException("Offer failed");
            } else if (offered && approved.getCount() == 1 && ("ack:" + offerIndex + ":sendRequest").equals(message)) {
                approved.countDown();
            } else if (downloaded.get() && !confirmed && "action:100:status".equals(parts[0])) {
                JSONObject status = new JSONObject(parts[1]);
                if (!task.equals(status.getString("taskId")) || status.getInt("type") != 1
                        || !"ok".equals(status.getString("reason"))) throw new IOException("Bad status");
                confirmed = true;
                if (!socket.send("ack:100:status") || !socket.close(1000, "done"))
                    throw new IOException("Status acknowledgment failed");
            } else {
                throw new IOException("Unexpected control frame");
            }
        } catch (Exception e) {
            finished.completeExceptionally(e);
        }
    }

    @Override public void onClosing(WebSocket socket, int code, String reason) {
        if (!confirmed || code != 1000) finished.completeExceptionally(new IOException("Early close"));
    }

    @Override public void onClosed(WebSocket socket, int code, String reason) {
        if (confirmed && code == 1000) finished.complete(null);
        else finished.completeExceptionally(new IOException("Return incomplete"));
    }

    @Override public void onFailure(WebSocket socket, Throwable error, Response response) {
        finished.completeExceptionally(error);
    }
}
