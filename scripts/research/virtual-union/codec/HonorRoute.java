// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;

/** Offline CCMP list selection and address comparison. No P2P or key operations. */
final class HonorRoute {
    private static String versions(Context ctx, ClassLoader cl) throws Exception {
        cl.loadClass("z83").getMethod("j1", Context.class).invoke(null, ctx.getApplicationContext());
        Class<?> local = cl.loadClass("od");
        local.getField("o").set(local.getMethod("z").invoke(null), "02:00:00:00:00:42");
        Class<?> link = cl.loadClass("ew");
        Object unused = Proxy.newProxyInstance(cl, new Class<?>[]{link},
                (obj, method, args) -> { throw new AssertionError("Unexpected link activity"); });
        Class<?> session = cl.loadClass("lk");
        var parse = session.getMethod("x", byte[].class);
        var tlv = cl.loadClass("yj").getMethod("k", int.class, byte[].class);
        byte[] hello = (byte[])tlv.invoke(null, 1, new byte[]{4});
        byte[] reply = (byte[])tlv.invoke(null, 2, new byte[]{4});
        byte[] list = (byte[])tlv.invoke(null, 12, new byte[]{1, 2, 3, 4, 6});
        var result = new StringBuilder();
        for (byte[] offered : new byte[][]{{4, 6, 5, 1}, {5, 4, 3}, {3, 2, 1}, {5, 7}}) {
            Object receiver = session.getConstructor(link).newInstance(unused);
            if (!Arrays.equals((byte[])parse.invoke(receiver, (Object)hello), reply))
                throw new AssertionError("Version check reply");
            // Use the pure payload handler. Dispatch of tag 11 also starts a
            // system P2P timer. Tag 12's initiator side enters authentication.
            byte[] response = (byte[])session.getMethod("f0", byte[].class)
                    .invoke(receiver, (Object)offered);
            int selected = session.getField("i").getInt(receiver);
            if (!Arrays.equals(response, selected == -1 ? new byte[0] : list)
                    || session.getField("j").getBoolean(receiver))
                throw new AssertionError("Version selection or unexpected authentication");
            result.append('_').append(selected == -1 ? "none" : Integer.toString(selected));
        }
        return result.toString();
    }

    private static String subnet(ClassLoader cl) throws Exception {
        var match = cl.loadClass("gb3").getMethod("D2", String.class, String.class,
                String.class, String.class);
        String a = "192.0.2.10", b = "192.0.2.20", c = "192.0.2.130";
        String m24 = "255.255.255.0", m25 = "255.255.255.128", zero = "0.0.0.0";
        StringBuilder result = new StringBuilder();
        for (String[] pair : new String[][]{
                {a, m24, b, m24}, {a, m24, "192.0.3.20", m24},
                {a, m25, b, m24}, {a, m25, c, m24}, {a, m24, c, m25},
                {zero, m24, b, m24}, {a, zero, b, zero}}) {
            result.append((boolean)match.invoke(null, (Object[])pair) ? '1' : '0');
        }
        return result.toString();
    }

    static byte[] offer(ClassLoader cl) throws Exception {
        // Exercise the OEM serializers and common capability handler, without
        // ever constructing a ChannelManager or executing a Wi-Fi operation.
        Class<?> codec = cl.loadClass("yj");
        var integer = codec.getMethod("a", int.class);
        var tlv = codec.getMethod("k", int.class, byte[].class);
        var join = codec.getMethod("c", byte[].class, byte[].class);
        var tag = cl.loadClass("tg2").getMethod("a", int.class, byte[].class);
        byte[] wifi = "192.0.2.10#255.255.255.0#53442".getBytes(StandardCharsets.US_ASCII);
        byte[] ap = "198.51.100.10#255.255.255.0#53442".getBytes(StandardCharsets.US_ASCII);
        byte[] endpoints = (byte[])join.invoke(null, tlv.invoke(null, 8, wifi), tlv.invoke(null, 9, ap));
        byte[] channel = (byte[])join.invoke(null, integer.invoke(null, 5), tlv.invoke(null, 5, endpoints));
        byte[] media = (byte[])join.invoke(null, integer.invoke(null, 101), integer.invoke(null, 101101));
        byte[] body = (byte[])join.invoke(null, media, channel);
        byte[] request = (byte[])tag.invoke(null, 1, body);
        StringBuilder hex = new StringBuilder();
        for (byte x : MessageDigest.getInstance("SHA-256").digest(request))
            hex.append(String.format("%02x", x & 255));
        if (request.length != 76 ||
                !"bf387e7a174e82abf34fc3f43cfdc28616e35183dc5f2427234dd04148f2c144".contentEquals(hex))
            throw new AssertionError("Channel 5 request");
        Class<?> common = cl.loadClass("vt");
        byte[] evaluated = (byte[])common.getMethod("a", byte[].class)
                .invoke(common.getConstructor().newInstance(), (Object)body);
        if (!Arrays.equals(evaluated, (byte[])join.invoke(null, channel, media)))
            throw new AssertionError("Common capability processing");
        return request;
    }

    static String check(Context ctx, ClassLoader cl) throws Exception {
        String result = "honor_ccmp" + versions(ctx, cl) + "_subnet_" + subnet(cl);
        offer(cl);
        return result;
    }
}
