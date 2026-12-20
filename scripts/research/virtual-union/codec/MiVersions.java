// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.text.TextUtils;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.BitSet;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Replay a single Mac plus a second, unrelated Mac into three MiShare DEX files.
 * All objects below belong to this test. Never create an application, query an
 * account, resolve a system service or make a channel.
 */
final class MiVersions {
    private static final String NET = "com.xiaomi.continuity.netbus.";
    private static final String DEVICE = "com.miui.mishare.RemoteDevice";
    private static final int BLE = 0x20000, MDNS = 4;

    // Names are from the pinned primary DEX files only.
    private enum Version {
        GLOBAL("407g", "h2.", "n", "h", "k3.j", "c0", "W"),
        CN("411", "i2.", "p", "i", "l3.j", "a0", "U"),
        CURRENT("550", "u1.", "s", "j", "d2.i", "Z", "U");

        final String label, prefix, listener, action, helper, basic, xiaomiOnly;
        Version(String label, String prefix, String listener, String action, String helper,
                String basic, String xiaomiOnly) {
            this.label = label;
            this.prefix = prefix;
            this.listener = listener;
            this.action = action;
            this.helper = helper;
            this.basic = basic;
            this.xiaomiOnly = xiaomiOnly;
        }

        ClassLoader load(Context context, ClassLoader current) throws Exception {
            if (this == GLOBAL) return FormatFixture.load(context, "mi407g.bin", 6610764,
                    "f0faa34d9e29763fbd9bd1d3cdc40c5f961a161a2ad0ec14b0725947c4b9921f");
            if (this == CN) return FormatFixture.load(context, "mi411.bin", 6793512,
                    "f374463522fa569c43b57f2a1a7a13b0ec02cdc826a54d105aaa4dc25214bd79");
            return current;
        }
    }

    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    static void checkOlderFormats(Context ctx, MiFormats formats) throws Exception {
        formats.roundTrip(Version.GLOBAL.load(ctx, null), "v2.d");
        formats.roundTrip(Version.CN.load(ctx, null), "w2.d");
    }

    private final Version version;
    private final ClassLoader apk;
    private final Class<?> helper;
    private final MiDiscovery discovery;
    private final AtomicReference<Object> update = new AtomicReference<>();
    private final Object receiver;
    private final Map<?, ?> held;
    private final Method receive, basic, bleOnly, sameAccount, xiaomiOnly;
    private final Object sources;
    private final Method add, list;

    private MiVersions(Version v, ClassLoader apk, MiDiscovery discovery) throws Exception {
        this.version = v;
        this.apk = apk;
        this.discovery = discovery;
        helper = apk.loadClass(v.helper);
        Class<?> device = apk.loadClass(DEVICE);
        Class<?> target = apk.loadClass(v.prefix + "f");
        Class<?> listener = apk.loadClass(v.prefix + v.listener);
        Object sink = Proxy.newProxyInstance(apk, new Class<?>[]{listener}, (proxy, method, args) -> {
            require(v.action.equals(method.getName()) && update.compareAndSet(null, args[0]));
            return null;
        });
        var ctor = target.getDeclaredConstructor(String.class, listener, apk.loadClass(NET + "NetBusManager"),
                apk.loadClass(v.prefix + (v == Version.CURRENT ? "c0" : "u0")), AtomicBoolean.class);
        ctor.setAccessible(true);
        receiver = ctor.newInstance("00270525", sink, null, null, new AtomicBoolean());
        receive = target.getDeclaredMethod(v == Version.CURRENT ? "m" : "l", device,
                v == Version.GLOBAL ? BitSet.class : apk.loadClass(NET + "DiscoveryData"));
        receive.setAccessible(true);
        // Read only this isolated listener's map. Calling onReceiveData instead
        // starts a logger thread in 4.x which needs a vendor application context.
        var cache = target.getDeclaredField(v == Version.GLOBAL ? "j" : "g");
        cache.setAccessible(true);
        held = (Map<?, ?>)cache.get(receiver);
        require(held.isEmpty());
        basic = helper.getMethod(v.basic, device);
        bleOnly = helper.getMethod("e", device);
        sameAccount = helper.getMethod(v == Version.CURRENT ? "C" : "z", device);
        xiaomiOnly = helper.getMethod(v.xiaomiOnly, device);

        // 5.5.0 allows running the actual source merger without a global
        // application context. Its output is distinct from the listener map.
        if (v == Version.CURRENT) {
            Class<?> merger = apk.loadClass("t1.e");
            sources = merger.getConstructor(apk.loadClass("t1.e$a")).newInstance((Object)null);
            add = merger.getDeclaredMethod("c", device);
            list = merger.getDeclaredMethod("h");
            add.setAccessible(true);
            list.setAccessible(true);
        } else {
            sources = add = list = null;
        }
    }

    private void gates() throws Exception {
        // Test the pure rejection predicate separately. In 4.x rejection
        // itself has an unrelated file-logger dependency.
        if (version == Version.GLOBAL) {
            Method invalid = apk.loadClass("h2.x").getDeclaredMethod("c", int.class);
            invalid.setAccessible(true);
            require(Boolean.TRUE.equals(invalid.invoke(receiver, 21)));
            for (int type = 13; type <= 17; type++)
                require(Boolean.FALSE.equals(invalid.invoke(receiver, type)));
        } else {
            Method invalid = version == Version.CN
                    ? apk.loadClass("i2.t").getDeclaredMethod("d", int.class, int.class)
                    : apk.loadClass("u1.w").getDeclaredMethod("e", int.class, int.class);
            invalid.setAccessible(true);
            require(Boolean.FALSE.equals(invalid.invoke(receiver, 21, MDNS)));
            for (int type = 13; type <= 17; type++) {
                for (int mask : new int[]{0, 128, 2, BLE, MDNS, BLE | MDNS})
                    require(Boolean.valueOf(mask == 0 || mask == 128).equals(invalid.invoke(receiver, type, mask)));
            }
        }
    }

    private void route(Object mac, boolean viaBle) throws Exception {
        require(Boolean.FALSE.equals(sameAccount.invoke(null, mac)));
        require(Boolean.FALSE.equals(xiaomiOnly.invoke(null, mac)));
        require(Boolean.valueOf(viaBle).equals(basic.invoke(null, mac)));
        require(Boolean.valueOf(viaBle).equals(bleOnly.invoke(null, mac)));
    }

    private Object apply(int event, String id, int type, int mask, String remoteUid) throws Exception {
        Object info = discovery.dispatch(event, id, type, mask, remoteUid);
        String uid = (String)info.getClass().getMethod("getUidHash").invoke(info);
        // Test a missing peer hash and an explicitly different hash. Never
        // treat null==null in legacy TextUtils.equals as proof of linkage.
        boolean same = version == Version.CURRENT
                ? (boolean)helper.getMethod("L", String.class, String.class).invoke(null, "aaaa", uid)
                : TextUtils.equals("aaaa", uid);
        require(!same);
        Object mac = MiCandidate.device(apk, info, same);
        receive.invoke(receiver, mac, null);
        require(update.getAndSet(null) == mac && held.get(id) == mac);
        if (sources != null) {
            require(add.invoke(sources, mac) == mac);
            List<?> selected = (List<?>)list.invoke(sources);
            require(selected.size() == held.size());
            for (Object entry : selected) {
                String key = (String)entry.getClass().getMethod("getDeviceId").invoke(entry);
                require(held.get(key) == entry);
            }
        }
        route(mac, (mask & MDNS) == 0);
        return mac;
    }

    // Bind the same value objects the sender constructor reads. Do not create
    // the sender itself, which would access application services and transport.
    private Object selection(Object mac) throws Exception {
        Class<?> task = apk.loadClass("com.miui.mishare.MiShareTask");
        Object request = task.getConstructor().newInstance();
        task.getField("send").setBoolean(request, true);
        task.getField("device").set(request, mac);
        boolean latest = version == Version.CURRENT;
        String inner = latest ? "s1.l" : version == Version.CN ? "g2.j" : "f2.j";
        String config = latest ? "T1.r$a" : version == Version.CN ? "a3.l$a" : "z2.l$a";
        Class<?> wrapper = apk.loadClass(inner);
        Object delivery = wrapper.getConstructor(task, boolean.class, apk.loadClass(inner + "$a"))
                .newInstance(request, true, null);
        Class<?> sender = apk.loadClass(config);
        Object selected = sender.getConstructor(String.class).newInstance("miLyraShareTransfer");
        if (latest) sender.getMethod("m", wrapper).invoke(selected, delivery);
        else sender.getMethod("n", apk.loadClass(DEVICE)).invoke(selected,
                wrapper.getMethod("d").invoke(delivery));
        require(selectedDevice(selected) == mac);
        return selected;
    }

    private Object selectedDevice(Object selection) throws Exception {
        return selection.getClass().getMethod("c").invoke(selection);
    }

    // MiShareTransferView copies the row's b field into a new MiShareTask.
    // Exercise the real in-place row merger separately from the lookup map.
    private Object row(String id, Object device) throws Exception {
        String type = version == Version.CURRENT ? "d1.a" : version == Version.CN ? "r1.a" : "q1.a";
        Class<?> cls = apk.loadClass(type);
        Object row = cls.getConstructor(boolean.class).newInstance(false);
        cls.getField("c").set(row, id);
        cls.getField("b").set(row, device);
        return row;
    }

    private Object updateRow(Object row, String id, Object device) throws Exception {
        Class<?> cls = row.getClass();
        // With identical visible metadata, p returns false but still replaces b.
        require(Boolean.FALSE.equals(cls.getMethod("p", cls).invoke(row, row(id, device))));
        Object selected = cls.getField("b").get(row);
        require(selected == device);
        return selected;
    }

    private void run() throws Exception {
        gates();
        // A 4.0.7.global-specific control: type alone passes the first gate.
        // No attempt is made to connect a candidate without a usable medium.
        if (version == Version.GLOBAL) {
            Object noMedia = MiCandidate.device(apk,
                    discovery.dispatch(MiDiscovery.FOUND, "00000100", 14, 0, null), false);
            receive.invoke(receiver, noMedia, null);
            require(update.getAndSet(null) == noMedia && held.get("00000100") == noMedia);
            require(Boolean.FALSE.equals(basic.invoke(null, noMedia)));
        }
        for (int type = 13; type <= 17; type++) {
            for (String uid : new String[]{null, "bbbb"}) {
                String id = Integer.toHexString(0x10203000 + type + (uid == null ? 0 : 64));
                String other = Integer.toHexString(0x20203000 + type + (uid == null ? 0 : 64));
                int count = held.size();
                Object first = apply(MiDiscovery.FOUND, id, type, BLE, uid);
                Object row = row(id, first);
                Object early = selection(row.getClass().getField("b").get(row));
                Object unrelated = apply(MiDiscovery.FOUND, other, type, MDNS, uid);
                require(held.get(id) == first);
                Object both = apply(MiDiscovery.CHANGED, id, type, BLE | MDNS, uid);
                require(first != both && first.equals(both));
                require(selectedDevice(early) == first);
                route(selectedDevice(early), true);
                Object late = selection(updateRow(row, id, held.get(id)));
                route(selectedDevice(late), false);
                Object back = apply(MiDiscovery.CHANGED, id, type, BLE, uid);
                require(back != both && back.equals(both));
                require(selectedDevice(late) == both);
                route(selectedDevice(late), false);
                route(selectedDevice(selection(updateRow(row, id, held.get(id)))), true);
                require(held.size() == count + 2 && held.get(other) == unrelated);
            }
        }
    }

    static String check(Context context, ClassLoader current) {
        String stage = "connect";
        try {
            ClassLoader connect = FormatFixture.load(context, 8759456,
                    "33af1d0f03dae934131e4e95439eba2cf21633610e40d485c2b381128a18407e");
            for (Version v : Version.values()) {
                stage = v.label + "_load";
                ClassLoader apk = v.load(context, current);
                stage = v.label + "_batch";
                MiFileSend.checkBatch(apk, v == Version.CURRENT ? "P1.d" : v == Version.CN ? "w2.d" : "v2.d");
                for (boolean v2 : new boolean[]{false, true}) {
                    String name = v.label + (v2 ? "_v2" : "_v1");
                    stage = name + "_init";
                    MiVersions replay = new MiVersions(v, apk, new MiDiscovery(connect, apk, v2));
                    stage = name + "_run";
                    replay.run();
                }
            }
            return "mac_407g_411_550_no_uid_ble_mdns_retained";
        } catch (Exception | LinkageError | AssertionError failure) {
            Throwable root = failure.getCause() == null ? failure : failure.getCause();
            return "failed_" + stage + "_" + root.getClass().getSimpleName();
        }
    }
}
