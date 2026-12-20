// SPDX-License-Identifier: GPL-3.0-only
package com.takeruf.androp.transferlab;

import android.app.Activity;
import android.graphics.Typeface;
import android.os.*;
import android.text.InputFilter;
import android.text.InputType;
import android.view.*;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.*;

public final class PairActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private LinearLayout panel;
    private PairTransfer transfer;
    private boolean finished;

    private TextView title(String value, int size) {
        TextView text = new TextView(this);
        text.setText(value);
        text.setTextSize(size);
        text.setGravity(Gravity.CENTER);
        text.setPadding(0, 12, 0, 12);
        panel.addView(text, -1, -2);
        return text;
    }

    private void show(String headline, String description) {
        panel.removeAllViews();
        title(headline, 23).setTypeface(Typeface.DEFAULT_BOLD);
        title(description, 16);
    }

    private void button(String text, Runnable click) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setOnClickListener(v -> click.run());
        panel.addView(b, -1, -2);
    }

    private EditText input(String hint, int mode, int length) {
        EditText value = new EditText(this);
        value.setSingleLine();
        value.setInputType(mode);
        value.setHint(hint);
        value.setFilters(new InputFilter[]{new InputFilter.LengthFilter(length)});
        value.setSaveEnabled(false);
        value.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        value.setImeOptions(EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        panel.addView(value, -1, -2);
        return value;
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setGravity(Gravity.CENTER);
        int dp = Math.round(getResources().getDisplayMetrics().density);
        panel.setPadding(20 * dp, 40 * dp, 20 * dp, 40 * dp);
        scroll.addView(panel);
        setContentView(scroll);
        show("Pair Wi-Fi", "Enter the address and code shown on your Mac.\n输入 Mac 显示的地址和 12 位配对码。");
        EditText host = input("IP:port · 地址和端口", InputType.TYPE_CLASS_TEXT |
            InputType.TYPE_TEXT_VARIATION_URI | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS, 32);
        EditText code = input("12 digits · 配对码", InputType.TYPE_CLASS_NUMBER, 12);
        TextView help = title("Private Wi-Fi only · 仅限私人网络", 15);
        button("Connect", () -> {
            if (finished || transfer != null) return;
            try {
                transfer = new PairTransfer(this, host.getText().toString().trim(), code.getText().toString());
            } catch (IllegalArgumentException invalid) {
                help.setText("Check private IP:port and 12 digits.\n请检查内网地址、端口和 12 位配对码。");
                return;
            } catch (Exception unavailable) {
                complete("TLS unavailable", "无法建立安全连接。");
                return;
            }
            getSystemService(InputMethodManager.class).hideSoftInputFromWindow(code.getWindowToken(), 0);
            host.setText("");
            code.setText("");
            panel.setKeepScreenOn(true);
            waiting("Connecting…", "正在连接 Mac…");
            ui.postDelayed(() -> complete("Time expired", "已超时，请重新配对。"), 180000);
            transfer.start();
        });
        button("Stop", this::finish);
    }

    private void waiting(String headline, String description) {
        show(headline, description);
        button("Stop", this::finish);
    }

    void challenge(String digits) {
        runOnUiThread(() -> {
            if (finished) return;
            show("Compare on Mac", "Approve on Mac only if both numbers match.\n仅当两端数字一致时，才在 Mac 上确认。");
            title(digits, 34).setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
            button("Stop", this::finish);
        });
    }

    void offer() {
        runOnUiThread(() -> {
            if (finished) return;
            show("anDropFixture.txt · 13 bytes", "Accept to save in Transfer Lab.\n接受后仅保存到本应用，覆盖上次的测试文件。");
            button("Accept", () -> {
                waiting("Verifying file…", "正在校验文件…");
                transfer.decide(true);
            });
            button("Reject", () -> {
                waiting("Declining…", "正在拒绝…");
                transfer.decide(false);
            });
            button("Stop", this::finish);
        });
    }

    void received() {
        runOnUiThread(() -> {
            if (finished) return;
            show("Saved · SHA-256 OK", "Send the verified 13-byte file back to your Mac?\n要将已校验的 13 字节测试文件发回 Mac 吗？");
            button("Send back", () -> {
                waiting("Waiting for Mac…", "请在 Mac 上确认接收测试文件。");
                transfer.sendBack();
            });
            button("Stop", this::finish);
        });
    }

    void complete(String headline, String description) {
        runOnUiThread(() -> {
            if (finished) return;
            stop();
            show(headline, description);
            button("Done", this::finish);
        });
    }

    private void stop() {
        finished = true;
        ui.removeCallbacksAndMessages(null);
        panel.setKeepScreenOn(false);
        if (transfer != null) transfer.stop();
    }

    @Override public void onStop() {
        stop();
        finish();
        super.onStop();
    }
}
