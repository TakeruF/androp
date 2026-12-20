// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.SystemClock;
import com.vivo.connect.ConnectClient;
import com.vivo.pcsuite.service.PcSuiteObserver;
import com.vivo.pcsuite.util.v;
import i2.h;
import java.nio.charset.StandardCharsets;

/**
 * Exercise the original PC Suite WLAN control method and its two listeners,
 * starting at an in-process discovery notice. No packets, QR, accounts or SDK session.
 * The activity has no network, Bluetooth, overlay or settings permissions.
 */
public final class WlanProbe extends Activity {
    private static final String PEER = "02aabbccddee";
    private static final String SERVICE = "com.vivo.pcsuite.SERVICE";
    private String mode;
    private ClassLoader pc;
    private Class<?> model;
    private long started;
    private Handler handler;

    private Class<?> original(String name) throws Exception {
        Class<?> type = pc.loadClass(name);
        if (type.getClassLoader() != pc) throw new AssertionError();
        return type;
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        handler = new Handler(getMainLooper());
        mode = getIntent().getStringExtra("choice");
        try {
            if ("decode".equals(mode)) {
                // This branch never injects a notification or starts the
                // PC Suite control model. A frame match is not a session.
                boolean matches = WlanRequest.matches(RomDiscovery.x300(this),
                        getIntent().getStringExtra("fixture"), PEER, SERVICE);
                if (h.q().shown || ConnectClient.action != null || PcSuiteObserver.request != null)
                    throw new AssertionError("unexpected dispatch");
                report(matches ? "request_decoded_no_session" : "request_rejected_no_session");
                return;
            }
            if (!"accept".equals(mode) && !"reject".equals(mode)
                    && !"offline".equals(mode) && !"expire".equals(mode)) throw new AssertionError();
            if (!getSharedPreferences("pcSuite_info", 0).getAll().isEmpty()) throw new AssertionError();
            pc = RomDiscovery.pc(this);
            model = original("com.vivo.pcsuite.connect.ConnectControlModel");
            String notice = RomDiscovery.x300Notice(RomDiscovery.x300(this), SERVICE, PEER,
                    "anDrop", "192.0.2.8", "{}".getBytes(StandardCharsets.US_ASCII));
            // The ordinary SDK result dispatcher, the PC Suite listener and
            // the control model are loaded unmodified. No Binder service.
            Class<?> app = com.vivo.pcsuite.PcSuiteApplication.class;
            Class<?> observer = original(app.getName() + "$f");
            var constructor = observer.getDeclaredConstructor(app);
            constructor.setAccessible(true);
            Object owner = constructor.newInstance(getApplication());
            Class<?> api = original("k1.a$a");
            Class<?> sdk = original("com.vivo.connect.sdk.a.a");
            Object dispatcher = sdk.getConstructor().newInstance();
            sdk.getMethod("a", api, api).invoke(null, null, owner);
            v.available = !"offline".equals(mode);
            started = SystemClock.elapsedRealtime();
            sdk.getMethod("a", String.class, long.class).invoke(dispatcher, notice, started);
            handler.post(this::choose);
        } catch (Throwable error) { fail(error); }
    }

    private void choose() {
        try {
            h dialog = h.q();
            if (!dialog.v() || dialog.kind != 3 || !"anDrop".equals(dialog.name)
                    || dialog.positive.getClass().getClassLoader() != pc
                    || dialog.negative.getClass().getClassLoader() != pc
                    || ConnectClient.action != null || PcSuiteObserver.request != null)
                throw new AssertionError("pre-approval");
            if ("expire".equals(mode)) {
                handler.postDelayed(this::verify, 30500);
                return;
            }
            started = SystemClock.elapsedRealtime();
            if ("reject".equals(mode)) dialog.negative.onStatus(false, false);
            else dialog.positive.onStatus(false, false);
            if ("offline".equals(mode)) {
                if (ConnectClient.action != null) throw new AssertionError("not deferred");
                handler.postDelayed(this::verify, 1300);
            } else verify();
        } catch (Throwable error) { fail(error); }
    }

    private void verify() {
        try {
            if ("expire".equals(mode)) {
                if (!h.q().dismissed || ConnectClient.action != null || PcSuiteObserver.request != null
                        || v.checks != 0 || SystemClock.elapsedRealtime() - started < 30000)
                    throw new AssertionError("deadline");
                report("dismissed_no_sdk_call");
                return;
            }
            if (!SERVICE.equals(ConnectClient.service) || !PEER.equals(ConnectClient.peer))
                throw new AssertionError("service or target");
            Object current = model.getMethod("getCurrentConnectBean").invoke(null);
            if ("reject".equals(mode)) {
                if (!"reject".equals(ConnectClient.action) || PcSuiteObserver.request != null
                        || v.checks != 0 || current != null) throw new AssertionError("reject");
                report("reject_no_service");
                return;
            }
            if (!"accept".equals(ConnectClient.action) || v.checks != 1 || current == null
                    || PcSuiteObserver.request.getIntExtra("connect_type", -1) != 3
                    || !PcSuiteObserver.class.getName().equals(PcSuiteObserver.request.getComponent().getClassName())
                    || !Boolean.FALSE.equals(current.getClass().getMethod("isAutoLink").invoke(current))
                    || !Boolean.FALSE.equals(current.getClass().getMethod("isOwnerId").invoke(current)))
                throw new AssertionError("accept");
            if (!v.available && ConnectClient.at - started < 980) throw new AssertionError("delay");
            report(v.available ? "accept_type3_immediate" : "accept_type3_deferred");
        } catch (Throwable error) { fail(error); }
    }

    private void fail(Throwable error) {
        while (error.getCause() != null && error.getCause() != error) error = error.getCause();
        String result = "failed_" + error.getClass().getSimpleName();
        for (StackTraceElement site : error.getStackTrace()) {
            if (site.getClassName().equals(getClass().getName())) {
                result += "_" + site.getLineNumber();
                break;
            }
        }
        android.util.Log.e("AndropWlanTest", result, error);
        report(result);
    }

    private void report(String outcome) {
        try (var out = openFileOutput("state", MODE_PRIVATE)) {
            out.write(outcome.getBytes(StandardCharsets.US_ASCII));
        } catch (Exception error) { throw new IllegalStateException(error); }
        finish();
    }
}
