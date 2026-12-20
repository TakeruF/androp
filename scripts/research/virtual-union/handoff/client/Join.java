// SPDX-License-Identifier: GPL-3.0-only
package local.androp.wire;

import android.app.Activity;
import android.content.Intent;
import android.net.wifi.p2p.*;
import android.os.*;
import android.util.JsonReader;
import android.util.JsonToken;
import java.io.StringReader;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Collections;
import java.util.Locale;
import org.json.JSONObject;

/** Receives one lab-only offer on the private netsim instance. */
public final class Join extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private LabGatt radio;
    private WifiP2pManager manager;
    private WifiP2pManager.Channel channel;
    private String brand, pin, ssid, commitment;
    private int port;
    private boolean incoming, terminal;

    private void record(String file, String status) {
        try (var out = openFileOutput(file, MODE_PRIVATE)) {
            out.write(status.getBytes(StandardCharsets.US_ASCII));
        } catch (Exception e) { finish(); }
    }

    private void state(String value) {
        if (terminal) return;
        record("state", value);
        if (value.startsWith("failed_")) {
            terminal = true;
            if (radio != null) radio.close();
        }
    }

    private static void check(boolean ok) {
        if (!ok) throw new IllegalArgumentException();
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        brand = getIntent().getStringExtra("brand");
        if (!"ranchu".equals(Build.HARDWARE) || brand == null ||
                !brand.matches("HONOR|Xiaomi|vivo")) { finish(); return; }
        deleteFile("peer");
        deleteFile("route");
        state("starting");
        incoming = getIntent().getBooleanExtra("incoming", false);
        if (incoming) {
            try {
                JSONObject group = selected();
                check(!getIntent().hasExtra("commitment")
                        && !getIntent().hasExtra("pin"));
                connect(group);
            } catch (Exception e) { state("failed_" + e.getClass().getSimpleName()); }
            return;
        }
        if (getIntent().hasExtra("commitment")) {
            pin = getIntent().getStringExtra("pin");
            commitment = getIntent().getStringExtra("commitment");
            if (pin == null || !pin.matches("[0-9a-f]{64}") || commitment == null ||
                    !commitment.matches("[0-9a-f]{64}")) { state("failed_commitment"); return; }
            startActivityForResult(new Intent().setClassName("local.androp.codec", "local.androp.codec.Probe")
                    .putExtra("prepareGroup", brand), 6);
            return;
        }
        state("failed_commitment");
    }

    // The Mac already checked the commitment. Consume its private file once,
    // before parsing, and only accept the six fields of a reverse lab trial.
    private JSONObject selected() throws Exception {
        byte[] bytes;
        try (var in = openFileInput("selected")) {
            check(deleteFile("selected"));
            bytes = in.readNBytes(513);
        }
        check(bytes.length > 0 && bytes.length <= 512);
        JSONObject group = new JSONObject();
        try (JsonReader json = new JsonReader(new StringReader(new String(bytes, StandardCharsets.US_ASCII)))) {
            json.beginObject();
            while (json.hasNext()) {
                String name = json.nextName();
                check(!group.has(name));
                if (name.equals("port") || name.equals("freq")) {
                    check(json.peek() == JsonToken.NUMBER);
                    String number = json.nextString();
                    check(number.matches("0|[1-9][0-9]{0,4}"));
                    group.put(name, Integer.parseInt(number));
                } else {
                    check(name.matches("id|mac|ssid|psk") && json.peek() == JsonToken.STRING);
                    group.put(name, json.nextString());
                }
            }
            json.endObject();
            check(json.peek() == JsonToken.END_DOCUMENT);
        }
        check(group.length() == 6 && group.getString("id").matches("[0-9a-f]{16}")
                && group.getString("mac").equals("02:00:00:00:00:43")
                && group.getInt("port") == 38627
                && group.getInt("freq") >= 0 && group.getInt("freq") <= 7100);
        return group;
    }

    private void advertise(String groupKey) {
        try {
            radio = new LabGatt(this, brand, value -> main.post(() -> state(value)),
                    text -> main.post(() -> inspect(text)));
            radio.start(groupKey);
        } catch (Exception e) { state("failed_gatt_" + e.getClass().getSimpleName()); }
    }

    private void inspect(String text) {
        if (terminal) return;
        try {
            check(commitment != null);
            state("group_wire");
            startActivityForResult(new Intent().setClassName("local.androp.codec", "local.androp.codec.Probe")
                    .putExtra("groupOffer", text).putExtra("brand",brand), 7);
        } catch (Exception e) { state("failed_offer_" + e.getClass().getSimpleName()); }
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (terminal || (code != 6 && code != 7)) return;
        if (radio != null) radio.close();
        if (result != RESULT_OK || data == null) {
            String reason = data == null ? null : data.getStringExtra("failure");
            state("failed_" + (reason != null && reason.matches("[a-zA-Z0-9_]{1,96}") ? reason : "codec"));
            return;
        }
        try {
            if (code == 6) {
                String key = data.getStringExtra("key");
                check(key != null && !key.isEmpty());
                advertise(key);
                return;
            }
            JSONObject group = new JSONObject(data.getStringExtra("group"));
            if (commitment != null) {
                // The lab commits to all six recovered fields before sending.
                // Only the digest and the test certificate pin travel via ADB.
                StringBuilder fields = new StringBuilder();
                for (String key : new String[]{"id","mac","port","freq","ssid","psk"})
                    fields.append(group.get(key)).append('\n');
                byte[] digest = MessageDigest.getInstance("SHA-256")
                        .digest(fields.toString().getBytes(StandardCharsets.UTF_8));
                StringBuilder hex = new StringBuilder();
                for (byte b : digest) hex.append(String.format(Locale.ROOT, "%02x", b & 255));
                if (!commitment.contentEquals(hex)) { state("failed_commitment_mismatch"); return; }
            }
            connect(group);
        } catch (Exception e) { state("failed_p2p_" + e.getClass().getSimpleName()); }
    }

    private void connect(JSONObject group) throws Exception {
        ssid = group.getString("ssid");
        port = group.getInt("port");
        String pass = group.getString("psk");
        check(ssid.matches("DIRECT-AB-[0-9a-f]{10}") && pass.matches("[0-9a-f]{24}")
                && port > 1023 && port <= 65535);
        manager = getSystemService(WifiP2pManager.class);
        channel = manager.initialize(this, getMainLooper(), () -> state("failed_channel"));
        WifiP2pConfig config = new WifiP2pConfig.Builder()
            .setNetworkName(ssid).setPassphrase(pass)
            .setGroupOperatingBand(WifiP2pConfig.GROUP_OWNER_BAND_2GHZ)
            .enablePersistentMode(false).build();
        state("joining");
        manager.connect(channel, config, new WifiP2pManager.ActionListener() {
            @Override public void onSuccess() { poll(); }
            @Override public void onFailure(int reason) { state("failed_join_" + reason); }
        });
        main.postDelayed(() -> state("failed_join_timeout"), 18000);
    }

    private void relay(InetAddress local, InetAddress owner) {
        try {
            ReturnPath.run(local, owner, port, () -> record("state", "serving"));
            record("state", "complete");
        } catch (Exception e) {
            String stage = e.getMessage();
            if (stage == null || !stage.matches("(ws|get)_(in|out)_(records|finish)_[A-Za-z]+"))
                stage = e.getClass().getSimpleName();
            record("state", "failed_" + stage);
        }
    }

    private void poll() {
        if (terminal) return;
        manager.requestGroupInfo(channel, group -> {
            if (terminal || group == null || group.isGroupOwner() || !ssid.equals(group.getNetworkName())) return;
            manager.requestConnectionInfo(channel, info -> {
                if (terminal || info == null || !info.groupFormed || info.isGroupOwner
                        || !(info.groupOwnerAddress instanceof Inet4Address)) return;
                try {
                    String iface = group.getInterface();
                    if (iface == null || !iface.startsWith("p2p")) return;
                    NetworkInterface nic = NetworkInterface.getByName(iface);
                    if (nic == null || !nic.isUp()) return;
                    for (InetAddress local : Collections.list(nic.getInetAddresses())) {
                        if (!(local instanceof Inet4Address) || !local.isSiteLocalAddress()
                                || local.equals(info.groupOwnerAddress)) continue;
                        record("route", "p2p_client_" + brand);
                        state("joined");
                        if (incoming) {
                            new Thread(() -> relay(local, info.groupOwnerAddress), "return-path").start();
                            terminal = true;
                            return;
                        }
                        Intent open = new Intent(this, Link.class)
                            .putExtra("owner", info.groupOwnerAddress.getAddress())
                            .putExtra("local", local.getAddress()).putExtra("port", port)
                            .putExtra("pin", pin).putExtra("profile", brand.toLowerCase(Locale.ROOT));
                        startActivityForResult(open, 8);
                        terminal = true;
                        return;
                    }
                } catch (Exception e) { state("failed_route_" + e.getClass().getSimpleName()); }
            });
        });
        main.postDelayed(this::poll, 300);
    }

    @Override public void onDestroy() {
        terminal = true;
        main.removeCallbacksAndMessages(null);
        if (radio != null) radio.close();
        if (channel != null) channel.close();
        super.onDestroy();
    }
}
