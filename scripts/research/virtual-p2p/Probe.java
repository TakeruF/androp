// SPDX-License-Identifier: GPL-3.0-only
package local.androp.p2ptest;

import android.app.Activity;
import android.net.wifi.p2p.*;
import android.os.*;
import java.io.FileOutputStream;
import java.io.DataInputStream;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Collections;

public final class Probe extends Activity {
    private final Handler handler = new Handler(Looper.getMainLooper());
    private WifiP2pManager manager;
    private WifiP2pManager.Channel channel;
    private boolean owner, finished;
    private int polls;
    private static final int PORT = 46597;
    private static final byte[] FIXTURE = "anDropFixture".getBytes(StandardCharsets.US_ASCII);
    private static final String DIGEST =
        "dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193";

    private void record(String status) {
        try (FileOutputStream out = openFileOutput("state", MODE_PRIVATE)) {
            out.write(status.getBytes(StandardCharsets.US_ASCII));
        } catch (Exception ignored) { }
    }

    private static String addressClass(WifiP2pDevice device) {
        String address = device == null ? null : device.deviceAddress;
        if (address == null || address.isEmpty()) return "absent";
        if ("02:00:00:00:00:00".equals(address)) return "masked";
        if (!address.matches("(?i)[0-9a-f][02468ace](:[0-9a-f]{2}){5}")
                || "00:00:00:00:00:00".equals(address)) return "invalid";
        return "unicast";
    }

    private static boolean matches(byte[] data) throws Exception {
        byte[] hash = MessageDigest.getInstance("SHA-256").digest(data);
        StringBuilder hex = new StringBuilder();
        for (byte b : hash) hex.append(String.format("%02x", b & 255));
        return MessageDigest.isEqual(FIXTURE, data) && DIGEST.contentEquals(hex);
    }

    private static String exchange(Socket socket, InetAddress local, boolean server) throws Exception {
        if (!local.equals(socket.getLocalAddress())) return "wrong_local";
        socket.setSoTimeout(5000);
        if (!server) {
            socket.getOutputStream().write(FIXTURE);
            socket.shutdownOutput();
        }
        byte[] data = new byte[13];
        DataInputStream in = new DataInputStream(socket.getInputStream());
        in.readFully(data);
        if (in.read() != -1 || !matches(data)) return "mismatch";
        if (server) {
            socket.getOutputStream().write(data);
            socket.shutdownOutput();
        }
        return "p2p_bound_sha256_match_13";
    }

    private String transfer(String iface, InetAddress go) throws Exception {
        if (iface == null || !iface.startsWith("p2p")) return "no_p2p_interface";
        NetworkInterface nic = NetworkInterface.getByName(iface);
        if (nic == null || !nic.isUp()) return "no_p2p_link";
        for (InetAddress local : Collections.list(nic.getInetAddresses())) {
            if (!(local instanceof Inet4Address) || owner != local.equals(go)) continue;
            if (owner) {
                try (ServerSocket listener = new ServerSocket()) {
                    listener.bind(new InetSocketAddress(local, PORT), 1);
                    listener.setSoTimeout(20000);
                    try (Socket peer = listener.accept()) {
                        return exchange(peer, local, true);
                    }
                }
            }
            for (int i = 0; i < 10; i++) {
                try (Socket peer = new Socket()) {
                    peer.bind(new InetSocketAddress(local, 0));
                    try {
                        peer.connect(new InetSocketAddress(go, PORT), 1000);
                    } catch (ConnectException | SocketTimeoutException e) {
                        Thread.sleep(400);
                        continue;
                    }
                    return exchange(peer, local, false);
                }
            }
            return "connect_timeout";
        }
        return "no_matching_address";
    }

    private void poll() {
        if (finished) return;
        if (++polls > 200) return;
        manager.requestGroupInfo(channel, group -> {
            if (group == null || !Pair.NAME.equals(group.getNetworkName())
                    || owner != group.isGroupOwner()) return;
            String result = (owner ? "owner" : "client") + " formed address=" +
                addressClass(group.getOwner()) + " peer=" + !group.getClientList().isEmpty();
            if (finished) return;
            record(result);
            if (owner && group.getClientList().isEmpty()) return;
            manager.requestConnectionInfo(channel, info -> {
                if (finished || info == null || !info.groupFormed || info.isGroupOwner != owner
                        || !(info.groupOwnerAddress instanceof Inet4Address)) return;
                finished = true;
                new Thread(() -> {
                    try {
                        record(result + " " + transfer(group.getInterface(), info.groupOwnerAddress));
                    } catch (Exception error) {
                        record(result + " " + error.getClass().getSimpleName());
                    }
                }).start();
            });
        });
        handler.postDelayed(this::poll, 1000);
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        owner = getIntent().getBooleanExtra("owner", false);
        record("initializing");
        manager = getSystemService(WifiP2pManager.class);
        if (manager == null) { record("unsupported"); return; }
        channel = manager.initialize(this, getMainLooper(), () -> record("channel_closed"));
        if (channel == null) { record("no_channel"); return; }
        WifiP2pConfig config = new WifiP2pConfig.Builder()
            .setNetworkName(Pair.NAME).setPassphrase(Pair.CODE)
            .setGroupOperatingBand(WifiP2pConfig.GROUP_OWNER_BAND_2GHZ)
            .enablePersistentMode(false).build();
        WifiP2pManager.ActionListener cb = new WifiP2pManager.ActionListener() {
            public void onSuccess() { record("accepted"); poll(); }
            public void onFailure(int reason) { record("failed=" + reason); }
        };
        try {
            if (owner) manager.createGroup(channel, config, cb);
            else manager.connect(channel, config, cb);
        } catch (SecurityException e) {
            record("permission_missing");
        }
    }

    @Override protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        if (channel != null) channel.close();
        super.onDestroy();
    }
}
