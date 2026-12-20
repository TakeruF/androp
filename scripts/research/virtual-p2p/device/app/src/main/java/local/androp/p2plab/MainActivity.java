// SPDX-License-Identifier: GPL-3.0-only
package local.androp.p2plab;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.graphics.Typeface;
import android.net.wifi.p2p.WifiP2pConfig;
import android.net.wifi.p2p.WifiP2pGroup;
import android.net.wifi.p2p.WifiP2pInfo;
import android.net.wifi.p2p.WifiP2pManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.IOException;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import org.json.JSONObject;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** A single, interactive Wi-Fi Direct owner test on Android 13+. */
public class MainActivity extends Activity {
    private static final String NEARBY = Manifest.permission.NEARBY_WIFI_DEVICES;
    private final Handler main = new Handler(Looper.getMainLooper());
    private TextView status, details;
    private Button action;
    private boolean asking, visible;
    private Session active;

    protected final void save(String name, String value) throws IOException {
        try (var file = openFileOutput(name, MODE_PRIVATE)) {
            file.write(value.getBytes(StandardCharsets.US_ASCII));
        }
    }

    protected final void state(String label) {
        try { save("state", label); } catch (IOException ignored) { }
    }

    protected String[] permissions() { return new String[]{NEARBY}; }
    private boolean permitted() {
        for (String permission : permissions())
            if (checkSelfPermission(permission) != PackageManager.PERMISSION_GRANTED) return false;
        return true;
    }

    protected String labTitle() { return "anDrop P2P Lab    0.2-beta"; }
    protected String instructions() {
        return "Mac の Wi-Fi で表示されたネットワークを選び、接続後に Mac 側のテストを実行してください。";
    }
    protected String scope() {
        return "固定の 13 バイトだけを返します。画面を閉じるか、開始から 3 分経つと終了します。パスワードは共有しないでください。";
    }
    protected void progress(String value) { main.post(() -> { if (active != null) status.setText(value); }); }
    protected interface FileTrial {
        String run(InterfaceAddress ip, String name, String password, int frequency,
                   java.util.function.BooleanSupplier active) throws Exception;
    }
    protected FileTrial fileTrial() { return null; }

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private TextView label(LinearLayout parent, String text, int sp, int color) {
        TextView view = new TextView(this);
        view.setTextSize(sp);
        view.setTextColor(color);
        view.setText(text);
        view.setSaveEnabled(false);
        view.setLineSpacing(dp(3), 1);
        view.setPadding(0, dp(8), 0, dp(8));
        parent.addView(view);
        return view;
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        deleteFile("endpoint");
        state("idle");
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        ScrollView page = new ScrollView(this);
        page.setBackgroundColor(0xfff6f9fa);
        page.setOnApplyWindowInsetsListener((v, insets) -> {
            var bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return insets;
        });
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(24), dp(24), dp(24), dp(20));
        page.addView(body);
        label(body, labTitle(), 14, 0xff006a75);
        label(body, "Mac との接続テスト", 25, 0xff142f37).setTypeface(Typeface.DEFAULT_BOLD);
        label(body, "一時的な Wi-Fi Direct グループを作ります。Wi-Fi 接続が一時的に切り替わる場合があります。", 16, 0xff40575d);
        status = label(body, "開始すると「付近のデバイス」の許可を求めます。", 17, 0xff005b65);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        details = label(body, "", 16, 0xff142f37);
        details.setTypeface(Typeface.MONOSPACE);
        details.setPadding(dp(14), dp(14), dp(14), dp(14));
        details.setBackgroundColor(0xffe0eff1);
        details.setVisibility(View.GONE);
        action = new Button(this);
        action.setText("テストを開始");
        action.setTextColor(0xffffffff);
        action.setBackgroundTintList(android.content.res.ColorStateList.valueOf(0xff006a75));
        action.setMinHeight(dp(60));
        action.setOnClickListener(v -> {
            if (active != null) active.stop("停止しました。");
            else if (permitted()) start();
            else {
                asking = true;
                action.setEnabled(false);
                requestPermissions(permissions(), 1);
            }
        });
        body.addView(action);
        label(body, instructions(), 15, 0xff40575d);
        label(body, scope(), 14, 0xff40575d);
        setContentView(page);
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (code != 1 || !asking) return;
        asking = false;
        action.setEnabled(true);
        if (visible && permitted()) start();
        else {
            state("failed_permission");
            status.setText("許可が必要です。グループは作成していません。");
        }
    }

    private void start() {
        if (!visible || active != null) return;
        deleteFile("endpoint");
        state("starting");
        active = new Session();
        action.setText("停止");
        status.setText("既存の接続を確認中…");
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        main.postDelayed(active.timeout, 180000);
        new Thread(active, "P2PLab").start();
    }

    @Override protected void onStart() { super.onStart(); visible = true; }
    @Override protected void onStop() {
        visible = false;
        asking = false;
        if (active != null) active.stop("停止しました。");
        else action.setEnabled(true);
        super.onStop();
    }

    private void hideDetails() {
        details.setText("");
        details.setVisibility(View.GONE);
    }

    private static final class Problem extends Exception {
        Problem(String text) { super(text); }
    }

    private final class Session implements Runnable {
        final Runnable timeout = () -> stop("時間切れです。もう一度お試しください。");
        private WifiP2pManager manager;
        private WifiP2pManager.Channel channel;
        private String ssid, password, iface;
        private boolean requested, sawGroup;
        private volatile boolean finishing;
        private volatile String stopped;
        private volatile Socket client;
        private String phase = "setup";

        // UI thread. The worker owns cleanup even if creation is still pending.
        synchronized void stop(String reason) {
            if (active != this || stopped != null || finishing) return;
            stopped = reason;
            deleteFile("endpoint");
            state("stopping");
            hideDetails();
            action.setEnabled(false);
            status.setText("終了処理中…");
            Socket current = client;
            if (current != null) new Thread(() -> {
                try { current.close(); } catch (IOException ignored) { }
            }).start();
        }

        private void check() throws Problem {
            if (stopped != null) throw new Problem(stopped);
        }

        private String hex(SecureRandom random, int digits) {
            StringBuilder text = new StringBuilder();
            for (int i = 0; i < digits; i++) text.append("0123456789abcdef".charAt(random.nextInt(16)));
            return text.toString();
        }

        private WifiP2pGroup group() throws Exception {
            CompletableFuture<WifiP2pGroup> f = new CompletableFuture<>();
            manager.requestGroupInfo(channel, f::complete);
            return f.get(3, TimeUnit.SECONDS);
        }

        private WifiP2pInfo connection() throws Exception {
            CompletableFuture<WifiP2pInfo> f = new CompletableFuture<>();
            manager.requestConnectionInfo(channel, f::complete);
            return f.get(3, TimeUnit.SECONDS);
        }

        private boolean mine(WifiP2pGroup g) {
            return requested && g != null && Fixture.owns(ssid, password, g.isGroupOwner(),
                    g.getNetworkName(), g.getPassphrase()) && (iface == null || iface.equals(g.getInterface()));
        }

        private WifiP2pManager.ActionListener callback(CompletableFuture<Integer> result) {
            return new WifiP2pManager.ActionListener() {
                @Override public void onSuccess() { result.complete(-1); }
                @Override public void onFailure(int reason) { result.complete(reason); }
            };
        }

        private void create() throws Exception {
            manager = getSystemService(WifiP2pManager.class);
            if (manager == null) throw new Problem("Wi-Fi Direct を利用できません。");
            channel = manager.initialize(MainActivity.this, getMainLooper(),
                    () -> stop("Wi-Fi Direct との接続が切れました。"));
            if (channel == null) throw new Problem("Wi-Fi Direct を初期化できませんでした。");
            CompletableFuture<Integer> state = new CompletableFuture<>();
            manager.requestP2pState(channel, state::complete);
            if (state.get(3, TimeUnit.SECONDS) != WifiP2pManager.WIFI_P2P_STATE_ENABLED)
                throw new Problem("Wi-Fi Direct が無効です。Wi-Fi の状態を確認してください。");
            SecureRandom random = new SecureRandom();
            ssid = "DIRECT-AB-" + hex(random, 10);
            password = hex(random, 24);
            WifiP2pConfig config = new WifiP2pConfig.Builder().setNetworkName(ssid)
                    .setPassphrase(password).enablePersistentMode(false)
                    .setGroupOperatingBand(WifiP2pConfig.GROUP_OWNER_BAND_2GHZ).build();
            WifiP2pInfo info = connection();
            phase = "existing";
            if (info == null || info.groupFormed || group() != null)
                throw new Problem("既存の Wi-Fi Direct 接続を保護するため、テストを開始しませんでした。");
            check();
            phase = "create";
            CompletableFuture<Integer> result = new CompletableFuture<>();
            manager.createGroup(channel, config, callback(result));
            requested = true;
            int reason = result.get(8, TimeUnit.SECONDS);
            if (reason != -1) {
                requested = false;
                throw new Problem(reason == WifiP2pManager.BUSY ? "Wi-Fi Direct は使用中です。"
                        : "一時グループを作成できませんでした。");
            }
        }

        private InterfaceAddress waitForLink() throws Exception {
            long until = SystemClock.elapsedRealtime() + 20000;
            do {
                check();
                WifiP2pGroup g = group();
                if (g != null && !mine(g)) throw new Problem("別のグループを検出したため停止しました。");
                if (mine(g)) {
                    sawGroup = true;
                    iface = g.getInterface();
                    if (iface != null && iface.startsWith("p2p")) {
                        WifiP2pInfo info = connection();
                        NetworkInterface link = NetworkInterface.getByName(iface);
                        if (info != null && info.groupFormed && info.isGroupOwner && link != null && link.isUp()) {
                            for (InterfaceAddress ip : link.getInterfaceAddresses()) {
                                InetAddress a = ip.getAddress();
                                if (a instanceof Inet4Address && a.isSiteLocalAddress()
                                        && a.equals(info.groupOwnerAddress)) return ip;
                            }
                        }
                    }
                }
                Thread.sleep(300);
            } while (SystemClock.elapsedRealtime() < until);
            throw new Problem("Wi-Fi Direct の待受アドレスを確認できませんでした。");
        }

        private String listen(InterfaceAddress ip) throws Exception {
            InetAddress local = ip.getAddress();
            try (ServerSocket server = new ServerSocket()) {
                server.bind(new InetSocketAddress(local, 0), 1);
                server.setSoTimeout(1000);
                int port = server.getLocalPort();
                synchronized (this) {
                    check();
                    save("endpoint", new JSONObject().put("ssid", ssid).put("psk", password)
                            .put("host", local.getHostAddress()).put("port", port).toString());
                    save("state", "ready");
                }
                main.post(() -> {
                    if (active != this || stopped != null) return;
                    status.setText("Mac の接続を待っています。");
                    details.setText("SSID\n" + ssid + "\n\nパスワード\n" + password
                            + "\n\nアドレス\n" + local.getHostAddress() + "\n\nポート\n" + port);
                    details.setVisibility(View.VISIBLE);
                });
                while (true) {
                    check();
                    if (!mine(group())) throw new Problem("グループが終了しました。");
                    Socket next;
                    try { next = server.accept(); } catch (SocketTimeoutException e) { continue; }
                    try (Socket socket = next) {
                        client = socket;
                        check();
                        if (!local.equals(socket.getLocalAddress()) || !mine(group())
                                || !Fixture.sameLink(local, socket.getInetAddress(), ip.getNetworkPrefixLength()))
                            throw new Problem("接続元を確認できませんでした。");
                        socket.setSoTimeout(5000);
                        if (!Fixture.echo(socket.getInputStream(), socket.getOutputStream()))
                            throw new Problem("テストデータが一致しませんでした。");
                        socket.shutdownOutput();
                        finishing = true;
                        Thread.sleep(500);
                        return "13 バイトを確認し、Mac に返信しました。Mac 側でも結果を確認してください。";
                    } finally { client = null; }
                }
            }
        }

        // Do not cancel pending connections or remove an unrecognized group.
        // If the user stopped during creation, allow the asynchronous group to appear.
        private boolean release() throws Exception {
            if (!requested) return true;
            long until = SystemClock.elapsedRealtime() + 8000;
            do {
                CompletableFuture<Integer> result = new CompletableFuture<>();
                manager.requestGroupInfo(channel, g -> {
                    if (g == null) result.complete(-2);
                    else if (!mine(g)) result.complete(-3);
                    else {
                        try { manager.removeGroup(channel, callback(result)); }
                        catch (RuntimeException e) { result.completeExceptionally(e); }
                    }
                });
                int outcome = result.get(4, TimeUnit.SECONDS);
                if (outcome == -1) {
                    // A removal request was accepted. Check the subsequent group state
                    // before closing our channel or publishing a successful result.
                    while (SystemClock.elapsedRealtime() < until) {
                        if (!mine(group())) return true;
                        Thread.sleep(200);
                    }
                    return false;
                }
                if (outcome == -3 || (outcome == -2 && sawGroup)) return true;
                if (outcome >= 0) return false;
                Thread.sleep(250);
            } while (SystemClock.elapsedRealtime() < until);
            return false;
        }

        @Override public void run() {
            String outcome;
            boolean passed = false;
            try {
                create();
                phase = "group";
                InterfaceAddress ip = waitForLink();
                FileTrial trial = fileTrial();
                if (trial == null) {
                    phase = "echo";
                    outcome = listen(ip);
                } else {
                    phase = "link";
                    check();
                    WifiP2pGroup owner = group();
                    if (!mine(owner)) throw new Problem("グループが終了しました。");
                    outcome = trial.run(ip, ssid, password, owner.getFrequency(), () -> stopped == null);
                }
                passed = true;
            } catch (Problem e) {
                outcome = e.getMessage();
            } catch (SecurityException e) {
                outcome = "「付近のデバイス」の許可を確認してください。";
            } catch (TimeoutException | SocketTimeoutException e) {
                outcome = "接続の応答がありませんでした。";
            } catch (Exception e) {
                outcome = "接続できませんでした。Mac と端末の状態を確認してください。";
            } finally {
                // Channel.close() may itself dispatch onChannelDisconnected.
                // This notification must never supersede a completed exchange.
                finishing = true;
                deleteFile("endpoint");
            }
            boolean released;
            try { released = release(); } catch (Exception e) { released = false; }
            if (channel != null) channel.close();
            String message = outcome;
            boolean clean = released;
            String terminal = passed ? "complete" : "failed_" + phase;
            main.post(() -> {
                if (active != this) return;
                main.removeCallbacks(timeout);
                active = null;
                state(!clean ? (fileTrial() == null ? "failed_release" : "failed_release_" + phase)
                        : stopped == null ? terminal : "stopped");
                hideDetails();
                getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                status.setText((stopped == null ? message : stopped)
                        + (clean ? "" : "\nグループの終了を確認できません。Wi-Fi Direct の状態を確認してください。"));
                action.setText("もう一度テスト");
                action.setEnabled(true);
            });
        }
    }
}
