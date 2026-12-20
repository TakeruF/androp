// SPDX-License-Identifier: GPL-3.0-only
package com.vivo.pcsuite;

// Private test Application. Never attach to an installed OEM app or read its preferences.
public final class PcSuiteApplication extends android.app.Application {
    public static PcSuiteApplication J1;
    private final StringBuffer events = new StringBuffer();
    @Override public void onCreate() { super.onCreate(); J1 = this; }
    public StringBuffer A() { return events; }
    public boolean S() { return false; } // No existing connection.
    public static void c(PcSuiteApplication app, String value) {
        if (value != null) throw new AssertionError("unexpected credential");
    }
    public static String b(PcSuiteApplication app) { return null; }
    public void c1(boolean sameOwner) { if (sameOwner) throw new AssertionError(); }
    public void B0(int value) {}
    public void F0(String value) {}
}
