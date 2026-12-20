// SPDX-License-Identifier: GPL-3.0-only
package local.androp.group;

import android.app.Activity;
import android.content.Intent;
import android.net.wifi.p2p.WifiP2pConfig;
import android.net.wifi.p2p.WifiP2pGroup;
import android.net.wifi.p2p.WifiP2pInfo;
import android.net.wifi.p2p.WifiP2pManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.DataInputStream;
import java.io.IOException;
import java.net.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Locale;
import java.util.concurrent.*;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;
import local.androp.wire.ReturnServer;
import org.json.JSONObject;

/** Disposable ranchu group owner. No address, port or credential comes from the intent. */
public final class Owner extends Activity {
    private static final int ENCODE_GROUP = 7;
    private final SecureRandom random = new SecureRandom();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService pipes = Executors.newFixedThreadPool(4);
    private final ArrayList<Closeable> sockets = new ArrayList<>();
    private WifiP2pManager manager;
    private WifiP2pManager.Channel channel;
    private String ssid, password, iface;
    private InetAddress local, peer, loop;
    private String phase = "init";
    private volatile boolean stopped;
    private String receiverHash;
    private String profile = "honor";
    private byte[] vivoArchive;
    private Central central;

    private String hex(int digits) {
        StringBuilder s = new StringBuilder();
        for (int i = 0; i < digits; i++) s.append("0123456789abcdef".charAt(random.nextInt(16)));
        return s.toString();
    }

    private void write(String name, String text) throws IOException {
        try (var out = openFileOutput(name, MODE_PRIVATE)) {
            out.write(text.getBytes(StandardCharsets.US_ASCII));
        }
    }

    private synchronized void end(String result) {
        if (stopped) return;
        stopped = true;
        main.removeCallbacksAndMessages(null);
        if (central != null) central.close();
        closeSockets();
        pipes.shutdownNow();
        deleteFile("group");
        try { write("state", result); } catch (IOException ignored) { }
    }

    private synchronized void closeSockets() {
        for (Closeable item : sockets) {
            try { item.close(); } catch (IOException ignored) { }
        }
        sockets.clear();
    }

    private synchronized <T extends Closeable> T track(T item) throws IOException {
        if (stopped) {
            item.close();
            throw new IOException();
        }
        sockets.add(item);
        return item;
    }

    private WifiP2pGroup group() throws Exception {
        CompletableFuture<WifiP2pGroup> result = new CompletableFuture<>();
        manager.requestGroupInfo(channel, result::complete);
        return result.get(3, TimeUnit.SECONDS);
    }

    private boolean ours(WifiP2pGroup group) {
        return group != null && group.isGroupOwner() && ssid.equals(group.getNetworkName())
                && group.getInterface() != null && group.getInterface().startsWith("p2p");
    }

    // Verify that the interface still owns the GO address. Reject off-link clients.
    private boolean onLink(InetAddress remote) throws IOException {
        NetworkInterface link = NetworkInterface.getByName(iface);
        if (link == null || !link.isUp()) return false;
        for (InterfaceAddress addr : link.getInterfaceAddresses()) {
            if (!local.equals(addr.getAddress())) continue;
            if (remote == null) return true;
            int prefix = addr.getNetworkPrefixLength();
            if (!(remote instanceof Inet4Address) || !remote.isSiteLocalAddress()
                    || remote.equals(local) || prefix < 16 || prefix > 30) return false;
            int mask = -1 << (32 - prefix);
            int a = ByteBuffer.wrap(local.getAddress()).getInt();
            int b = ByteBuffer.wrap(remote.getAddress()).getInt();
            return (a & mask) == (b & mask) && (b & ~mask) != 0 && (b & ~mask) != ~mask;
        }
        return false;
    }

    private int waitForGroup() throws Exception {
        long until = SystemClock.elapsedRealtime() + 25000;
        while (SystemClock.elapsedRealtime() < until) {
            WifiP2pGroup g = group();
            if (ours(g)) {
                CompletableFuture<WifiP2pInfo> result = new CompletableFuture<>();
                manager.requestConnectionInfo(channel, result::complete);
                WifiP2pInfo info = result.get(3, TimeUnit.SECONDS);
                if (info != null && info.groupFormed && info.isGroupOwner
                        && info.groupOwnerAddress instanceof Inet4Address
                        && info.groupOwnerAddress.isSiteLocalAddress()) {
                    iface = g.getInterface();
                    local = info.groupOwnerAddress;
                    if (onLink(null)) return Math.max(0, g.getFrequency());
                }
            }
            Thread.sleep(250);
        }
        throw new SocketTimeoutException();
    }

    private void checkClient(InetAddress source) throws Exception {
        if (!onLink(source) || (peer != null && !peer.equals(source))) throw new IOException();
        WifiP2pGroup g = group();
        if (!ours(g) || !iface.equals(g.getInterface()) || g.getClientList().size() != 1)
            throw new IOException();
        InetAddress reported = g.getClientList().iterator().next().getIpAddress();
        if (reported != null && !reported.isAnyLocalAddress() && !source.equals(reported))
            throw new IOException();
        peer = source;
    }

    // Forward encrypted bytes unchanged. Each direction must carry a TLS handshake.
    private static Void pipe(Socket from, Socket to) throws IOException {
        DataInputStream in = new DataInputStream(from.getInputStream());
        var out = to.getOutputStream();
        byte[] block = new byte[8192];
        in.readFully(block, 0, 5);
        if (block[0] != 22 || block[1] != 3) throw new IOException();
        out.write(block, 0, 5);
        int total = 5;
        for (int n; (n = in.read(block)) != -1;) {
            total += n;
            if (total > 128 * 1024) throw new IOException();
            out.write(block, 0, n);
        }
        to.shutdownOutput();
        return null;
    }

    private synchronized void publish(boolean returning, int port, int frequency) throws Exception {
        if (stopped) throw new IOException();
        if (!returning) {
            write("group", new JSONObject().put("ssid", ssid).put("psk", password)
                    .put("port", port).put("freq", frequency).toString());
        }
        write("state", returning ? "relayed" : "ready");
    }

    private void relay(boolean returning, int frequency) throws Exception {
        String direction = returning ? "return" : "send";
        phase = direction + "_bind";
        InetAddress bind = returning ? loop : local;
        ServerSocket listener = track(new ServerSocket());
        try {
            listener.bind(new InetSocketAddress(bind, returning ? 38627 : 0), 2);
            publish(returning, listener.getLocalPort(), frequency);
            CompletionService<Void> jobs = new ExecutorCompletionService<>(pipes);
            long deadline = 0;
            for (int i = 0; i < 2; i++) {
                phase = direction + "_accept" + i;
                listener.setSoTimeout(i == 0 ? (returning ? 45000 : 120000) : 20000);
                Socket incoming = track(listener.accept());
                if (i == 0) deadline = SystemClock.elapsedRealtime() + 45000;
                phase = direction + "_peer" + i;
                if (!bind.equals(incoming.getLocalAddress())) throw new IOException();
                if (returning && !loop.equals(incoming.getInetAddress())) throw new IOException();
                checkClient(returning ? peer : incoming.getInetAddress());
                phase = direction + "_connect" + i;
                Socket outgoing = track(new Socket());
                outgoing.bind(new InetSocketAddress(returning ? local : loop, 0));
                outgoing.connect(returning ? new InetSocketAddress(peer, 38627)
                        : new InetSocketAddress(loop, 38626), 4000);
                if (!(returning ? local : loop).equals(outgoing.getLocalAddress())) throw new IOException();
                incoming.setSoTimeout(30000);
                outgoing.setSoTimeout(30000);
                jobs.submit(() -> pipe(incoming, outgoing));
                jobs.submit(() -> pipe(outgoing, incoming));
            }
            listener.close();
            phase = direction + "_data";
            for (int i = 0; i < 4; i++) {
                Future<Void> job = jobs.poll(deadline - SystemClock.elapsedRealtime(), TimeUnit.MILLISECONDS);
                if (job == null) throw new SocketTimeoutException();
                job.get();
            }
        } finally {
            closeSockets();
        }
    }

    // Only the commitment crosses the control channel. The credentials go
    // over BLE after Central verifies the per-trial receiver public key.
    private synchronized void startSender(int frequency) throws Exception {
        if (stopped) return;
        JSONObject offer = new JSONObject().put("id", hex(16)).put("mac", "02:00:00:00:00:43")
                .put("port", 38627).put("freq", frequency).put("ssid", ssid).put("psk", password);
        StringBuilder fields = new StringBuilder();
        for (String key : new String[]{"id", "mac", "port", "freq", "ssid", "psk"})
            fields.append(offer.get(key)).append('\n');
        byte[] digest = MessageDigest.getInstance("SHA-256")
                .digest(fields.toString().getBytes(StandardCharsets.UTF_8));
        StringBuilder hash = new StringBuilder(64);
        for (byte b : digest) hash.append(String.format(Locale.ROOT, "%02x", b & 255));
        write("commitment", hash.toString());
        central = new Central(this, receiverHash, getIntent().getBooleanExtra("nativeAd", false), key -> {
            if (stopped) return;
            try {
                Intent request = new Intent().setClassName("local.androp.codec", "local.androp.codec.Probe")
                        .putExtra("groupSender", offer.toString()).putExtra("receiverKey", key)
                        .putExtra("profile", profile);
                boolean nativeAd = getIntent().getBooleanExtra("nativeAd", false);
                request.putExtra("nativeAd", nativeAd);
                if (nativeAd || "xiaomi".equals(profile)) request.putExtra("scan", central.takeFixtureScan());
                startActivityForResult(request, ENCODE_GROUP);
            } catch (RuntimeException e) { end("failed_codec_launch"); }
        }, this::centralResult);
        write("state", "scanning");
        central.start();
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (stopped || central == null || code != ENCODE_GROUP) return;
        if (result != RESULT_OK || data == null) {
            String reason = data == null ? null : data.getStringExtra("failure");
            end("failed_" + (reason != null && reason.matches("[A-Za-z0-9_]{1,96}") ? reason : "codec"));
            return;
        }
        String encoded = data.getStringExtra("encoded");
        if (encoded == null || encoded.isEmpty()) { end("failed_codec_empty"); return; }
        if ("vivo".equals(profile)) {
            vivoArchive = data.getByteArrayExtra("returned");
            if (vivoArchive == null || vivoArchive.length == 0 || vivoArchive.length > 4096) {
                end("failed_vivo_archive");
                return;
            }
        }
        if (getIntent().getBooleanExtra("nativeAd", false) && !data.getBooleanExtra("parsed", false)) {
            end("failed_ad_parser");
            return;
        }
        central.send(encoded);
    }

    private synchronized void centralResult(String status) {
        if (stopped) return;
        if (!"written".equals(status)) { end(status); return; }
        try {
            write("state", "written");
            pipes.execute(this::sendFixture);
        } catch (IOException e) { end("failed_written"); }
    }

    // Mirror Link.standardArchive for the two standard ZIP profiles.
    private byte[] standardArchive() throws IOException {
        byte[] data = "anDropFixture".getBytes(StandardCharsets.US_ASCII);
        ByteArrayOutputStream archive = new ByteArrayOutputStream();
        try (ZipOutputStream zip = new ZipOutputStream(archive)) {
            zip.setLevel(0);
            boolean xiaomi = "xiaomi".equals(profile);
            ZipEntry entry = new ZipEntry(xiaomi ? "0/anDropFixture.txt" : "anDropFixture.txt");
            if (xiaomi) entry.setSize(data.length);
            zip.putNextEntry(entry);
            zip.write(data);
            zip.closeEntry();
        }
        return archive.toByteArray();
    }

    private void sendFixture() {
        try {
            WifiP2pGroup g = group();
            if (!ours(g) || !iface.equals(g.getInterface()) || !onLink(null))
                throw new IOException();
            // Preserve the VivoShare writer's exact bytes, including the stream ending.
            byte[] archive = "vivo".equals(profile) ? vivoArchive : standardArchive();
            if (stopped) return;
            ReturnServer.send(this, archive, profile, local);
            end("complete");
        } catch (Exception e) {
            Throwable error = e instanceof ExecutionException ? e.getCause() : e;
            end("failed_return_" + error.getClass().getSimpleName());
        }
    }

    private void runTest() {
        try {
            loop = InetAddress.getByName("127.0.0.1");
            phase = "group";
            int frequency = waitForGroup();
            if (receiverHash != null) {
                phase = "sender";
                startSender(frequency);
                return;
            }
            relay(false, frequency);
            relay(true, frequency);
            end("complete");
        } catch (Exception e) {
            Throwable error = e instanceof ExecutionException ? e.getCause() : e;
            end("failed_" + phase + "_" + error.getClass().getSimpleName());
        }
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (!"ranchu".equals(Build.HARDWARE)) { finish(); return; }
        try {
            deleteFile("group");
            deleteFile("commitment");
            write("state", "starting");
            if (getIntent().hasExtra("receiverHash")) {
                String pin = getIntent().getStringExtra("receiverHash");
                if (pin == null || !pin.matches("[0-9a-fA-F]{64}")) { end("failed_receiver_hash"); return; }
                receiverHash = pin.toLowerCase(Locale.ROOT);
                if (getIntent().hasExtra("profile")) profile = getIntent().getStringExtra("profile");
                if (profile == null || !profile.matches("honor|xiaomi|vivo")) {
                    end("failed_profile");
                    return;
                }
            }
            ssid = "DIRECT-AB-" + hex(10);
            password = hex(24);
            manager = getSystemService(WifiP2pManager.class);
            channel = manager.initialize(this, getMainLooper(), () -> end("failed_channel"));
            if (channel == null) { end("failed_channel"); return; }
            WifiP2pConfig config = new WifiP2pConfig.Builder()
                    .setNetworkName(ssid).setPassphrase(password)
                    .setGroupOperatingBand(WifiP2pConfig.GROUP_OWNER_BAND_2GHZ)
                    .enablePersistentMode(false).build();
            main.postDelayed(() -> end("failed_create_timeout"), 15000);
            manager.createGroup(channel, config, new WifiP2pManager.ActionListener() {
                @Override public void onSuccess() {
                    main.removeCallbacksAndMessages(null);
                    if (!stopped) new Thread(Owner.this::runTest).start();
                }
                @Override public void onFailure(int reason) { end("failed_create_" + reason); }
            });
        } catch (Exception e) {
            end("failed_setup_" + e.getClass().getSimpleName());
        }
    }

    @Override protected void onDestroy() {
        end("failed_stopped");
        if (channel != null) channel.close();
        super.onDestroy();
    }
}
