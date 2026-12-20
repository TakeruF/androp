// SPDX-License-Identifier: GPL-3.0-only
package i2;

// UI sink for the callbacks registered by the actual X300 control model.
// No OEM overlay permission and no manual or programmatic system UI taps.
public final class h {
    public interface c { void onStatus(boolean confirmed, boolean remember); }
    private static final h dialog = new h();
    public static h q() { return dialog; }
    public boolean shown, dismissed;
    public int kind;
    public String name;
    public c positive, negative;
    public boolean v() { return shown && !dismissed; }
    public void s(int type, String unused) { kind = type; }
    public void x(String value) { name = value; }
    public void A(String account) { if (account != null && !account.isEmpty()) throw new AssertionError(); }
    public void z(c listener) { positive = listener; }
    public void y(c listener) { negative = listener; }
    public void B() { shown = true; }
    public void o() { dismissed = true; }
}
