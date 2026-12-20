// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;

/** In-memory CoAP payload and route selection only. No account or radio use. */
final class HonorLan {
    private static final String PHONE = "192.0.2.9", MAC = "192.0.2.10";
    private static final String ID = "020000000042";

    private static byte[] sample(int type, boolean id) {
        // Type-first PC layout. The four-byte header and TLVs count toward
        // the length. The trailing UTF-8 name does not.
        byte[] data = {0x7f, 25, (byte)(0x50 | type), 0, 0, 1,
                0x70, 1, 2, 0x71, 1, 1, 0x72, 5, 'A', 'p', 'p', 'l', 'e',
                0x73, 6, 2, 0, 0, 0, 0, 0x42, 'L', 'a', 'b'};
        if (!id) data[19] = 0x72;
        return data;
    }

    static String check(ClassLoader loader, String request) throws Exception {
        return check(loader, request, false);
    }

    // The caller pins the APK. Some short class names exist in both builds
    // with different meanings, so never probe another version on failure.
    static String check(ClassLoader loader, String request, boolean hnfap) throws Exception {
        return run(loader, request, hnfap, false, null);
    }

    static String checkBkq16(ClassLoader loader, String request) throws Exception {
        return run(loader, request, false, true, null);
    }

    static String opening(android.content.Context context, ClassLoader loader, String reply) throws Exception {
        if (reply == null) return "honor_wlan_missing_reply";
        return run(loader, reply, false, false, context);
    }

    // BKQ Android 16 keeps the in-memory layout helpers package-local.
    private static Method parserMethod(Class<?> model, boolean bkq16, String name, Class<?>... types)
            throws ReflectiveOperationException {
        if (!bkq16) return model.getMethod(name, types);
        Method method = model.getDeclaredMethod(name, types);
        method.setAccessible(true);
        return method;
    }

    private static Object field(Object fields, boolean bkq16, String name) throws ReflectiveOperationException {
        Class<?> model = fields.getClass();
        if (!bkq16) return model.getField(name).get(fields);
        Field member = model.getDeclaredField(name);
        member.setAccessible(true);
        return member.get(fields);
    }

    private static String run(ClassLoader loader, String request, boolean hnfap, boolean bkq16,
                              android.content.Context opening) throws Exception {
        String stage = "parser";
        try {
            byte[] adv = sample(7, true);
            String id = ID, label = "Lab";
            if (request != null) {
                // This harness validates the CoAP envelope. Only the hex
                // advertisement crosses the OEM Java callback boundary.
                stage = "request";
                byte[] wire = android.util.Base64.decode(request, android.util.Base64.NO_WRAP);
                boolean reply = wire.length == 80 && wire[0] == 0x58 && wire[1] == 0x45;
                if (opening != null && !reply) return "honor_wlan_missing_reply";
                if (reply) {
                    if (wire[12] != (byte)0xff || wire[79] != 0 ||
                            !"anDtest1".equals(new String(wire, 4, 8, StandardCharsets.US_ASCII)))
                        return "honor_lan_invalid_reply";
                } else if (wire.length != 95 || wire[0] != 0x58 || wire[1] != 1
                           || wire[12] != (byte)0xbd || wire[13] != 1 || wire[28] != (byte)0xff
                           || !"share_discover".equals(new String(wire, 14, 14, StandardCharsets.US_ASCII))) {
                    return "honor_lan_invalid_request";
                }
                String hex = new String(wire, reply ? 13 : 29, 66, StandardCharsets.US_ASCII);
                if (!hex.matches("7F195700000170010271010[01]72054170706C65730602[0-9A-F]{10}616E44726F70"))
                    return "honor_lan_invalid_advertisement";
                // 16.0.0.21 yo.u calls z83.x0. 16.0.0.27 wo.u calls Util.E0.
                Class<?> decoder = loader.loadClass(hnfap || bkq16 ? "com.hihonor.nearby.util.Util" : "z83");
                adv = (byte[])decoder.getMethod(bkq16 ? "y0" : hnfap ? "E0" : "x0", String.class).invoke(null, hex);
                byte[] expected = sample(7, true);
                expected[11] = (byte)(hex.charAt(23) - '0');
                if (!Arrays.equals(Arrays.copyOf(adv, 22), Arrays.copyOf(expected, 22)))
                    return "honor_lan_wrong_header";
                id = hex.substring(42, 54);
                label = "anDrop";
                stage = "parser";
            }
            Class<?> model = loader.loadClass(bkq16 ? "com.hihonor.nearby.ble.advstack.i" : hnfap ? "xx0" : "kx0");
            var parse = parserMethod(model, bkq16, bkq16 ? "b0" : "V",
                    byte[].class, int.class, String.class, int.class, String.class);
            for (byte[] wrong : new byte[][] {sample(2, true), sample(7, false)}) {
                if (!Boolean.FALSE.equals(parse.invoke(model.getConstructor().newInstance(), wrong, 1,
                        PHONE, 1, MAC))) return "honor_lan_negative";
            }
            Object fields = model.getConstructor().newInstance();
            if (!Boolean.TRUE.equals(parse.invoke(fields, adv, 1, PHONE, 1, MAC))
                    // All three parsers retain both hex digits of the WLAN byte.
                    || !("0" + adv[11]).equals(field(fields, bkq16, "L"))
                    || !id.equalsIgnoreCase((String)parserMethod(model, bkq16, bkq16 ? "s" : "o").invoke(fields))
                    || !Integer.valueOf(7).equals(model.getMethod(bkq16 ? "t" : "p").invoke(fields)))
                return "honor_lan_fields";

            // Same mapping as the phone callback. No listener, share service or system
            // account is initialized, and no real network endpoint is used.
            stage = "device";
            Class<?> device = loader.loadClass("com.hihonor.nearby.controller.InnerNearbyDevice");
            Object candidate = device.getMethod("buildInnerNearbyDevice", String.class).invoke(null, id);
            parserMethod(model, bkq16, bkq16 ? "m" : "i", device, int.class, int.class)
                    .invoke(fields, candidate, 1, 1);
            if (!label.equals(device.getMethod("getBtName").invoke(candidate))
                    || !Integer.valueOf(7).equals(device.getMethod("getDeviceType").invoke(candidate)))
                return "honor_lan_device_fields";
            stage = "wlan";
            device.getMethod("setDiscoveryInfo", int.class, String.class, int.class, String.class)
                    .invoke(candidate, Integer.parseInt((String)field(fields, bkq16, "L")),
                            field(fields, bkq16, "J"), field(fields, bkq16, bkq16 ? "U" : "N"),
                            field(fields, bkq16, "I"));
            if (!Integer.valueOf(2).equals(device.getMethod("getReportDiscoveryType").invoke(candidate)))
                return "honor_lan_wrong_channel";
            // SendSession asks the native channel chooser for local and
            // remote endpoints. Stop before openNearbySocket.
            stage = "route";
            Class<?> selector = loader.loadClass(bkq16 ? "dg" : hnfap ? "rj" : "uj");
            Object choice = selector.getMethod("f", List.class).invoke(selector.getMethod("b").invoke(null),
                    device.getMethod("getDiscoveryInfoList").invoke(candidate));
            if (choice == null || !PHONE.equals(choice.getClass().getMethod("e").invoke(choice))
                    || !MAC.equals(choice.getClass().getMethod("g").invoke(choice)))
                return "honor_lan_wrong_route";
            if (request == null) return "honor_lan_pc_wlan_route";
            if (opening != null) {
                var hex = new String(android.util.Base64.decode(request, android.util.Base64.NO_WRAP),
                                     13, 66, StandardCharsets.US_ASCII);
                return HonorWlan.open(opening, loader, hex, PHONE, MAC, id);
            }
            return android.util.Base64.decode(request, android.util.Base64.NO_WRAP)[1] == 0x45
                    ? "honor_lan_reply_wlan_route" : "honor_lan_androp_wlan_route";
        } catch (ReflectiveOperationException | LinkageError error) {
            Throwable cause = error;
            while (cause.getCause() != null && cause.getCause() != cause) cause = cause.getCause();
            return "honor_lan_" + stage + "_" + cause.getClass().getSimpleName();
        }
    }
}
