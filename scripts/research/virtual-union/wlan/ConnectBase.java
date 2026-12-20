// SPDX-License-Identifier: GPL-3.0-only
package com.vivo.connect;

// Only the final call boundary. Never bind a real vendor service.
public final class ConnectBase {
    public static ConnectClient getConnectionClient(android.content.Context unused) {
        return new ConnectClient();
    }
}
