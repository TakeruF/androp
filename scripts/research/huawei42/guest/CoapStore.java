// SPDX-License-Identifier: GPL-3.0-only
package com.huawei.nearby.controller;

import java.util.BitSet;

public final class CoapStore {
    private CoapStore() {}

    public static BitSet discoveryType(String summary) throws ReflectiveOperationException {
        Class<?> store = Class.forName("com.huawei.nearby.controller.d");
        // The original method has package visibility, as does its normal caller.
        return (BitSet) store.getDeclaredMethod("h", String.class).invoke(null, summary);
    }
}
