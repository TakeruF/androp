// SPDX-License-Identifier: GPL-3.0-only
package b.a.b.d;

// Drop device and packet values. Only the known rejection category is needed.
public final class c {
    public static String failure;
    public static void a(String tag, String message) {}
    public static void b(String tag, String message) {
        if (message.equals("createCoapDevice: summary is invalid")) failure = "summary";
        if (message.equals("local network quality is poor")) failure = "local";
        if (message.equals("parseReceivedData: peer network quality is poor")) failure = "peer";
        if (message.equals("createCoapDevice: json exception occurred")) failure = "json";
    }
}
