// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/** X300 Pro. Compare data models only. No service dispatch, user prompt or session. */
final class VivoFirstContact {
    static void check(ClassLoader conn, ClassLoader pc, String response, String probe) throws Exception {
        Class<?> info = VivoPair.checked(pc, "com.vivo.connect.discovery.ScanInfo");
        Object gson = VivoPair.checked(pc, "com.google.gson.Gson").getConstructor().newInstance();
        Method decode = gson.getClass().getMethod("fromJson", String.class, Class.class);

        // Both discovery messages have already passed the ConnBase SSDP reader.
        // Reading the same JSON as an internal notification is a negative control.
        for (String json : new String[]{response, probe}) {
            Object scan = decode.invoke(gson, json, info);
            if (info.getMethod("getServiceId").invoke(scan) != null
                    || info.getMethod("getDeviceId").invoke(scan) != null
                    || !Integer.valueOf(0).equals(info.getMethod("getDeviceType").invoke(scan))
                    || info.getMethod("getToken").invoke(scan) != null)
                throw new AssertionError("unexpected discovery mapping");
        }

        // Model the fields of u0's internal notification. Vary the service and
        // optional data independently. This does not exercise delivery to an app.
        String name = "anDrop 电脑";
        String ip = "192.0.2.8";
        byte[] sample = "{\"businessName\":\"pcsuiteTransfer\"}".getBytes(StandardCharsets.UTF_8);
        for (String service : new String[]{VivoPair.SUITE, "com.vivo.share.CONNECT_PC"}) {
            for (byte[] extra : new byte[][]{null, new byte[0], sample}) {
                String json = RomDiscovery.x300Notice(conn, service, VivoPair.ID, name, ip, extra);
                Object scan = decode.invoke(gson, json, info);
                if (!service.equals(info.getMethod("getServiceId").invoke(scan))
                        || !Integer.valueOf(4).equals(info.getMethod("getDeviceType").invoke(scan))
                        || !name.equals(info.getMethod("getDeviceName").invoke(scan))
                        || !ip.equals(info.getMethod("getRemoteIp").invoke(scan))
                        || !VivoPair.ID.equals(info.getMethod("getDeviceId").invoke(scan))
                        || !Boolean.FALSE.equals(info.getMethod("isSameOpenId").invoke(scan))
                        || !"".equals(info.getMethod("getAccount").invoke(scan))
                        || info.getMethod("getToken").invoke(scan) != null
                        || !Arrays.equals(extra, (byte[]) info.getMethod("getCustomizedData").invoke(scan)))
                    throw new AssertionError("unexpected internal notification mapping");
            }
        }
    }
}
