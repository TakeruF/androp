// SPDX-License-Identifier: GPL-3.0-only
package local.androp.radio;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.*;
import android.content.pm.PackageManager;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.os.*;
import android.view.*;
import android.widget.*;

import java.util.EnumSet;
import java.util.UUID;
import local.androp.radio.Sample.Honor;
import local.androp.radio.Sample.Match;
import local.androp.radio.Sample.Signal;
import local.androp.radio.Sample.Union;

/** Manual foreground test. No device objects, identifiers, logging or saved results. */
public final class MainActivity extends Activity {
    private static final String SCAN = Manifest.permission.BLUETOOTH_SCAN;
    private static final String START = "45秒間スキャン";
    private static final String[] TITLES = {"① 短い名前", "② 分割データ", "③ 制御文字を含む名前"};
    private Sample.Scan scan;
    private final TextView[] rows = new TextView[TITLES.length];
    private final Handler main = new Handler(Looper.getMainLooper());
    private TextView status, summary, nativeResult, honorResult;
    private Button action;
    private BluetoothLeScanner scanner;
    private ScanCallback current;
    private long deadline;
    private boolean resumed, startAfterGrant;

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    private TextView line(LinearLayout parent, String value, int size, boolean bold) {
        TextView text = new TextView(this);
        text.setText(value);
        text.setTextSize(size);
        text.setPadding(0, dp(4), 0, dp(4));
        if (bold) text.setTypeface(Typeface.DEFAULT_BOLD);
        parent.addView(text);
        return text;
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(0xfff7f9fc);
        scroll.setOnApplyWindowInsetsListener((view, insets) -> {
            Insets edge = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            view.setPadding(edge.left, edge.top, edge.right, edge.bottom);
            return insets;
        });
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(20), dp(16), dp(20), dp(16));
        scroll.addView(body);
        line(body, "anDrop Radio   0.4 β", 15, true).setTextColor(0xff00695c);
        line(body, "Mac からの受信診断", 23, true);
        line(body, "先にスキャンを開始し、Mac からテスト信号を送ってください。", 15, false);
        action = new Button(this);
        action.setText(START);
        action.setMinHeight(dp(54));
        action.setOnClickListener(v -> {
            if (current != null) stop("停止しました");
            else if (checkSelfPermission(SCAN) == PackageManager.PERMISSION_GRANTED) start();
            else requestPermissions(new String[]{SCAN}, 1);
        });
        body.addView(action);
        status = line(body, "開始待ち", 17, true);
        honorResult = line(body, "", 17, true);
        honorResult.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        line(body, "Native Lab 0.2 β　互伝の広告", 17, true);
        nativeResult = line(body, "", 15, false);
        nativeResult.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        line(body, "1回の通知で最も多くの条件を満たした結果です。広告の一致だけでは、共有先への表示や転送は確認できません。", 14, false);
        line(body, "Radio Lab　周囲の BLE 信号", 17, true);
        summary = line(body, "", 15, false);
        for (int i = 0; i < rows.length; i++) {
            line(body, TITLES[i], 17, true);
            rows[i] = line(body, "", 15, false);
            rows[i].setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        }
        resetRows();
        line(body, "上段は周囲の BLE 信号全体です。各テストでは、指定の UUID と名前の全バイトが"
                + "同じ通知にそろったかを調べます。", 14, false);
        line(body, "画面を離れると停止します。端末の識別情報や受信内容は記録しません。", 14, false);
        setContentView(scroll);
        getWindow().getInsetsController().setSystemBarsAppearance(
                WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS,
                WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS);
    }

    private void resetRows() {
        scan = new Sample.Scan();
        render();
    }

    private String seen(Signal signal) {
        return scan.signals.contains(signal) ? "あり" : "なし";
    }

    private void render() {
        honorResult.setTextColor(scan.honor == Honor.EXACT ? 0xff00695c
                : scan.honor == Honor.NONE ? 0xff536277 : 0xff925000);
        switch (scan.honor) {
            case NONE: honorResult.setText("HONOR 未検出"); break;
            case NAME_ONLY: honorResult.setText("HONOR 部分一致・FCF8 なし"); break;
            case FCF8_ONLY: honorResult.setText("HONOR 部分一致・規定名なし"); break;
            case INVALID: honorResult.setText("HONOR 部分一致・形式不正"); break;
            case MIXED: honorResult.setText("HONOR 部分一致・MTA 混在"); break;
            case EXACT: honorResult.setText("HONOR 広告一致"); break;
        }
        EnumSet<Union> found = scan.nativeLab;
        boolean exact = found.contains(Union.EXACT);
        nativeResult.setTextColor(exact ? 0xff00695c : found.isEmpty() ? 0xff536277 : 0xff925000);
        if (!found.contains(Union.UUID)) {
            nativeResult.setText(found.isEmpty() ? "3331 未検出" : "名前のみ・3331 未検出");
        } else {
            nativeResult.setText((exact ? "広告一致" : "部分一致") + "　3331 "
                    + (found.contains(Union.FIRST) ? "先頭" : "先頭以外")
                    + "　規定名" + (found.contains(Union.LOCAL_NAME) ? "あり" : "なし")
                    + "\n02FF (6 B) " + (found.contains(Union.PRIMARY) ? "あり" : "なし")
                    + "　FFFF (27 B) " + (found.contains(Union.RESPONSE) ? "あり" : "なし")
                    + "\nID " + mark(Union.ID) + "　末尾 01 " + mark(Union.END) + "　応答名 " + mark(Union.NAME)
                    + (found.contains(Union.AMBIGUOUS) ? "\n余分なデータ・形式不正・重複または名前の矛盾" : ""));
        }
        summary.setText("BLE 通知 " + seen(Signal.CALLBACK) + "　FFF0 " + seen(Signal.FFF0)
                + "　名前 " + seen(Signal.NAME) + "\nFFF0 と名前の同時受信 " + seen(Signal.FFF0_WITH_NAME)
                + "\n31 バイト境界の空白 " + seen(Signal.PADDED) + "　形式不正 " + seen(Signal.MALFORMED)
                + "\n試料の追加UUID" + seen(Signal.EXTRA_UUID)
                + "\n最後の UUID　① " + order(scan.first) + "　② " + order(scan.split));
        showRow(0, scan.first);
        showRow(1, scan.split);
        showRow(2, scan.control);
    }

    private String mark(Union field) {
        return scan.nativeLab.contains(field) ? "✓" : "—";
    }

    private String order(EnumSet<Match> row) {
        if (row.contains(Match.LAST_MATCH))
            return row.contains(Match.LAST_DIFFERENT) ? "順序混在" : "一致";
        return row.contains(Match.LAST_DIFFERENT) ? "順序違い" : "未確認";
    }

    private void showRow(int i, EnumSet<Match> found) {
        TextView row = rows[i];
        if (found.isEmpty()) {
            row.setText("未検出");
            row.setTextColor(0xff536277);
            return;
        }
        if (found.contains(Match.EXACT)) {
            row.setText("完全一致");
            row.setTextColor(0xff00695c);
            return;
        }
        StringBuilder detail = new StringBuilder("部分一致");
        if (i != 2) detail.append(found.contains(Match.UUID) ? "・固有 UUID あり" : "・固有 UUID なし");
        detail.append(found.contains(Match.NAME_EXACT) ? "・名前一致"
                : found.contains(Match.NAME_PRESENT) ? "・名前相違" : "・名前なし");
        if (!found.contains(Match.WITH_FFF0)) detail.append("・FFF0 なし");
        else if (!found.contains(Match.TOGETHER) && found.contains(Match.NAME_EXACT)
                && (i == 2 || found.contains(Match.UUID))) detail.append("・別々に受信");
        if (found.contains(Match.EXTRA_UUID)) detail.append("・追加 UUID");
        if (found.contains(Match.MULTIPLE_NAMES)) detail.append("・複数の名前");
        if (found.contains(Match.MALFORMED)) detail.append("・形式不正");
        row.setText(detail);
        row.setTextColor(0xff925000);
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(request, permissions, grants);
        if (request != 1) return;
        if (grants.length == 0 || grants[0] != PackageManager.PERMISSION_GRANTED) {
            status.setText("設定で「付近のデバイス」を許可してください");
        } else if (resumed) start();
        else startAfterGrant = true;
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (startAfterGrant) {
            startAfterGrant = false;
            start();
        }
    }

    @Override protected void onPause() {
        resumed = false;
        if (current != null) stop("画面を離れたため停止しました");
        super.onPause();
    }

    private void start() {
        if (!resumed || current != null) return;
        resetRows();
        try {
            BluetoothManager manager = getSystemService(BluetoothManager.class);
            BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
            scanner = adapter == null ? null : adapter.getBluetoothLeScanner();
            if (scanner == null) { status.setText("Bluetooth をオンにしてください"); return; }
            ScanSettings settings = new ScanSettings.Builder()
                    .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
                    .setCallbackType(ScanSettings.CALLBACK_TYPE_ALL_MATCHES)
                    .setLegacy(false).setReportDelay(0).build();
            current = new ScanCallback() {
                @Override public void onScanFailed(int error) {
                    if (current == this) stop("スキャンできません。少し待って再試行してください");
                }
                @Override public void onScanResult(int type, ScanResult result) {
                    if (current != this || SystemClock.elapsedRealtime() >= deadline) return;
                    // Android combines the advertisement and scan response in this record.
                    ScanRecord record = result.getScanRecord();
                    UUID last = null;
                    if (record != null && record.getServiceUuids() != null) {
                        for (ParcelUuid id : record.getServiceUuids())
                            last = Sample.lastNonLab(last, id.getUuid());
                    }
                    if (scan.observe(record == null ? null : record.getBytes(), last)) render();
                }
            };
            deadline = SystemClock.elapsedRealtime() + 45_000;
            // Deliberately unfiltered. A missing lab marker is itself a diagnostic.
            scanner.startScan(null, settings, current);
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            action.setText("停止");
            tick();
        } catch (SecurityException denied) {
            stop("設定で「付近のデバイス」を許可してください");
        } catch (RuntimeException unavailable) {
            stop("Bluetooth の状態を確認し、再試行してください");
        }
    }

    private void tick() {
        if (current == null) return;
        long remaining = deadline - SystemClock.elapsedRealtime();
        if (remaining <= 0) { stop("スキャン完了"); return; }
        status.setText("受信中　残り " + ((remaining + 999) / 1000) + " 秒");
        main.postDelayed(this::tick, Math.min(1000, remaining));
    }

    private void stop(String message) {
        main.removeCallbacksAndMessages(null);
        ScanCallback previous = current;
        current = null;
        if (previous != null) {
            try { scanner.stopScan(previous); } catch (RuntimeException ignored) {}
        }
        scanner = null;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        action.setText(START);
        status.setText(message);
    }
}
