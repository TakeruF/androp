// SPDX-License-Identifier: GPL-3.0-only
package com.vivo.connect;

import com.vivo.connect.tasks.Task;
import com.vivo.connect.transfer.PayloadCallback;

// A request is observable, never a session or an SDK success.
public final class ConnectClient {
    public static String action, service, peer;
    public static long at;
    private static Task observe(String verb, String name, String id) {
        if (action != null) throw new AssertionError("repeated SDK call");
        action = verb;
        service = name;
        peer = id;
        at = android.os.SystemClock.elapsedRealtime();
        return null;
    }
    public Task acceptConnection(String name, String id, PayloadCallback callback) {
        if (callback == null) throw new AssertionError();
        return observe("accept", name, id);
    }
    public Task rejectConnection(String name, String id) { return observe("reject", name, id); }
}
