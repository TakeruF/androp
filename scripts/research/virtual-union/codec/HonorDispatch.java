// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.bluetooth.BluetoothDevice;
import android.bluetooth.le.ScanRecord;
import android.bluetooth.le.ScanResult;
import android.content.Context;
import android.os.Bundle;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** In-memory discovery only. No publish(), no real adapter, service or account. */
final class HonorDispatch {
    static String stage;

    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    static void check(Context context, ClassLoader loader, ScanResult scan, String summary)
            throws Exception {
        stage = "init";
        loader.loadClass("z83").getMethod("j1", Context.class).invoke(null, context.getApplicationContext());
        dispatch(loader, scan, summary, null, null, null);
    }

    /** Use the parser called from the CoAP response callback. Only the
     * business listener registration and IP addresses are synthetic. */
    static Object pc(ClassLoader loader, String hex, String phone, String mac, String summary)
            throws Exception {
        return dispatch(loader, null, summary, hex, phone, mac);
    }

    private static Object dispatch(ClassLoader loader, ScanResult scan, String summary,
                                   String hex, String phone, String mac) throws Exception {
        Class<?> adv = loader.loadClass("c2");
        Object stack = adv.getMethod("o").invoke(null);
        Class<?> listener = loader.loadClass("mb1");
        Class<?> wrapper = loader.loadClass("na2");
        Class<?> business = loader.loadClass("com.hihonor.nearbysdk.NearbyConfig$BusinessTypeEnum");
        Object data = business.getField("Data").get(null);
        List<Object> found = new ArrayList<>();
        stage = "listener";
        Object sink = Proxy.newProxyInstance(loader, new Class<?>[]{listener}, (proxy, method, args) -> {
            switch (method.getName()) {
                case "getBusinessType": return data;
                case "getBusinessId": return 1;
                case "a": return null;
                case "d": found.add(args[0]); return null;
                default: throw new AssertionError();
            }
        });
        Object registration = wrapper.getConstructor(listener).newInstance(sink);
        Map<?, ?> table = (Map<?, ?>)wrapper.getField("f").get(registration);
        Object[] registrations = (Object[])adv.getField("c").get(stack);
        Map<?, ?> supported = (Map<?, ?>)adv.getField("n").get(stack);
        // Supply only the test listener state normally provided by the OS.
        // Exercise the original scan parser, business filter, W and callback.
        require(registrations[1] == null && !adv.getField("j").getBoolean(stack));
        require(Boolean.FALSE.equals(supported.get("IOS")));
        Class<?> parser = loader.loadClass("h2");
        Class<?> filter = loader.loadClass("bi");
        Object scanHandler = parser.getConstructor(filter).newInstance(filter.getConstructor().newInstance());
        var parse = parser.getMethod("q", BluetoothDevice.class, ScanRecord.class);
        registrations[1] = registration;
        try {
            if (hex != null) {
                stage = "pc_parse";
                var coap = parser.getMethod("s", String.class, int.class, String.class, String.class);
                coap.invoke(scanHandler, phone, 1, mac, hex);
                stage = "pc_notify";
                require(table.size() == 1 && found.size() == 1);
                Object pc = found.get(0);
                Class<?> type = pc.getClass();
                stage = "pc_fields";
                require("anDrop".equals(type.getMethod("getBtName").invoke(pc)));
                require(summary.equalsIgnoreCase((String)type.getMethod("getSummary").invoke(pc)));
                require((int)type.getMethod("getDeviceType").invoke(pc) == 7);
                require(!(boolean)type.getMethod("isSameAccount").invoke(pc));
                require((int)type.getMethod("getReportDiscoveryType").invoke(pc) == 2);
                stage = "pc_repeat";
                coap.invoke(scanHandler, phone, 1, mac, hex);
                require(table.size() == 1 && found.size() == 1);
                return pc;
            }
            stage = "off";
            parse.invoke(scanHandler, scan.getDevice(), scan.getScanRecord());
            require(table.isEmpty() && found.isEmpty());
            stage = "select";
            Bundle protocols = new Bundle();
            protocols.putStringArray("params", new String[]{"IOS"});
            Bundle result = (Bundle)adv.getMethod("b0", Bundle.class).invoke(stack, protocols);
            require(result.getInt("ret", -1) == 0 && Boolean.TRUE.equals(supported.get("IOS")));
            // Model the post-publish state of a business-1 listener in this
            // disposable class loader. Never start the radio manager.
            adv.getField("j").setBoolean(stack, Boolean.TRUE.equals(supported.get("IOS")));
            stage = "on";
            parse.invoke(scanHandler, scan.getDevice(), scan.getScanRecord());
            require(table.size() == 1 && found.size() == 1);
            Object candidate = found.get(0);
            Class<?> type = candidate.getClass();
            Object ble = type.getMethod("getBleAdvNearbyDevice").invoke(candidate);
            stage = "candidate";
            require("Lab".equals(type.getMethod("getBtName").invoke(candidate)));
            require(summary.equals(type.getMethod("getSummary").invoke(candidate)));
            require("IOS".equals(ble.getClass().getMethod("n").invoke(ble)));
            require(Boolean.FALSE.equals(type.getMethod("isSameAccount").invoke(candidate)));
            require(1 == (int)type.getMethod("getDeviceType").invoke(candidate));
            require(2 == (int)ble.getClass().getMethod("f").invoke(ble));
            stage = "repeat";
            parse.invoke(scanHandler, scan.getDevice(), scan.getScanRecord());
            require(table.size() == 1 && found.size() == 1);
        } finally {
            registrations[1] = null;
            if (hex == null) adv.getField("j").setBoolean(stack, false);
            wrapper.getMethod("g").invoke(registration);
        }
        stage = null;
        return null;
    }
}
