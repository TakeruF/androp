// SPDX-License-Identifier: GPL-3.0-only
package com.hihonor.android.os;
// Only non-identifying, synthetic device metadata in the isolated fixture.
public final class SystemPropertiesEx {
    public static String get(String name, String fallback) {
        if ("ro.build.characteristics".equals(name)) return "default";
        if ("ro.product.model".equals(name)) return "Lab";
        if ("ro.runmode".equals(name) || "runtime.mmitest.isrunning".equals(name) ||
                "msc.config.curved_side_disp".equals(name)) return fallback;
        throw new IllegalArgumentException();
    }
    public static boolean getBoolean(String name, boolean fallback) {
        if ("msc.config.desktop_mode".equals(name) || "msc.config.pad_pc_mode".equals(name))
            return fallback;
        throw new IllegalArgumentException();
    }
    public static String get(String name) {
        if ("ro.config.marketing_name".equals(name)) return "Lab";
        if ("ro.logsystem.usertype".equals(name)) return ""; // No OEM debug log profile.
        throw new IllegalArgumentException();
    }
}
