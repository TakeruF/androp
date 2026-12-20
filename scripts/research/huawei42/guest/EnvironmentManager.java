// SPDX-License-Identifier: GPL-3.0-only
package ohos.softbus.discovery.environment;

// The real hardware signal quality is unknown. Exercise both possible results.
public final class EnvironmentManager {
    public static boolean good;
    public static EnvironmentManager f() { return new EnvironmentManager(); }
    public boolean r() { return good; }
}
