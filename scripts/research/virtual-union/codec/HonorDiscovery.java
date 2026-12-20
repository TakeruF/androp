// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;

/** In-memory attribute writers only. No accounts, radio or CoAP server. */
final class HonorDiscovery {
    private static final String STACK = "com.hihonor.nearby.ble.advstack.";
    private final Object writer;
    private final Class<?> tag;
    private final Method tlv, join;

    private HonorDiscovery(ClassLoader loader, boolean bkq16) throws Exception {
        Class<?> base = loader.loadClass(STACK + "BleAdvertiser");
        tag = loader.loadClass(STACK + (bkq16 ? "BleAdvertiser$DataTypeCoap" : "BleAdvertiser$g"));
        writer = loader.loadClass(STACK + "DiscoverAdvertiser").getConstructor().newInstance();
        if (bkq16) {
            tlv = base.getDeclaredMethod("b", tag, byte[].class);
            join = base.getDeclaredMethod("w", byte[][].class);
            tlv.setAccessible(true);
            join.setAccessible(true);
        } else {
            tlv = base.getMethod("b", tag, byte[].class);
            join = base.getMethod("w", byte[][].class);
        }
    }

    private byte[] attribute(String key, byte... value) throws Exception {
        return (byte[]) tlv.invoke(writer, constant(tag, key), value);
    }

    private static Object constant(Class<?> type, String name) throws Exception {
        var field = type.getField(name);
        if (!java.lang.reflect.Modifier.isPublic(type.getModifiers())) field.setAccessible(true);
        return field.get(null);
    }

    private byte[] concat(byte[]... chunks) throws Exception {
        return (byte[]) join.invoke(writer, (Object) chunks);
    }

    static String check(Context context, ClassLoader loader) throws Exception {
        return run(context, loader, false);
    }

    static String checkBkq16(Context context, ClassLoader loader) throws Exception {
        return run(context, loader, true);
    }

    private static String run(Context context, ClassLoader loader, boolean bkq16) throws Exception {
        HonorDiscovery d = new HonorDiscovery(loader, bkq16);
        Class<?> flag = loader.loadClass(STACK + (bkq16 ? "BleAdvertiser$AbilitiesExType" : "BleAdvertiser$d"));
        Object onlyShared = constant(flag, "ENABLE_ONLY_SHARED");
        Method valueOfFlag = flag.getMethod("getValue");
        if (bkq16) valueOfFlag.setAccessible(true);
        int limited = (int) valueOfFlag.invoke(onlyShared);
        if (limited != 4) throw new AssertionError();
        String brand = (String) loader.loadClass("com.hihonor.nearby.controller.InnerNearbyDevice")
                .getField("SHARE_PROTO_HONOR").get(null);
        Method hex = loader.loadClass("com.hihonor.hwddmp.utils.CommonUtils")
                .getMethod("byteArrayToHexString", byte[].class);
        JSONArray records = new JSONArray();
        // Android 16 h0 never writes USER_ID. Android 17 g0 can include it.
        // Recreate both layouts with synthetic inputs only.
        for (int wlan = 0; wlan < 4; wlan++) {
            for (boolean optional : new boolean[]{false, true}) {
                if (bkq16 && optional) continue;
                for (int value : new int[]{0, limited}) {
                    byte[] fields = d.concat(d.attribute("WLAN_TYPE", (byte) wlan),
                            d.attribute("OS_TYPE", (byte) 0),
                            d.attribute("BRAND", brand.getBytes(StandardCharsets.US_ASCII)),
                            optional ? d.attribute("USER_ID", new byte[8]) : new byte[0],
                            d.attribute("ABILITIES_EX", (byte) value));
                    byte[] record = d.concat(new byte[]{(byte)(fields.length + 1), 0x7f}, fields);
                    records.put(hex.invoke(null, record));
                }
            }
        }
        try (var out = context.openFileOutput("honor-fields.json", Context.MODE_PRIVATE)) {
            out.write(records.toString().getBytes(StandardCharsets.US_ASCII));
        }
        return bkq16 ? "honor_lan_fields_8" : "honor_lan_fields_16";
    }
}
