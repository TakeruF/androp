// SPDX-License-Identifier: GPL-3.0-only
package com.takeruf.androp.unionscan;

final class Observation {
    static Boolean nonzero(byte[] raw, int start, int end) {
        if (end >= raw.length) return null;
        for (int i = start; i <= end; i++) {
            if (raw[i] != 0) return true;
        }
        return false;
    }

    static String summarize(byte[] raw, Iterable<byte[]> serviceData) {
        boolean six = false, twentySeven = false;
        for (byte[] data : serviceData) {
            if (data == null) continue;
            six |= data.length == 6;
            twentySeven |= data.length == 27;
        }
        return "{\"match\":true,\"length\":" + raw.length
            + ",\"nz23\":" + nonzero(raw, 23, 23)
            + ",\"nz24\":" + nonzero(raw, 24, 24)
            + ",\"nz25_30\":" + nonzero(raw, 25, 30)
            + ",\"nz35_44\":" + nonzero(raw, 35, 44)
            + ",\"nz45_60\":" + nonzero(raw, 45, 60)
            + ",\"nz61\":" + nonzero(raw, 61, 61)
            + ",\"service6\":" + six + ",\"service27\":" + twentySeven + "}";
    }
}
