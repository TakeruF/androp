// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.os.Handler;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Observe the first commands in memory, without a Bluetooth connection or user identity. */
final class HonorHello {
    private static void check(boolean valid) {
        if (!valid) throw new AssertionError();
    }

    static List<byte[]> values(ClassLoader loader, byte[] body, int... tags) throws Exception {
        Class<?> tlv = loader.loadClass("b43");
        var parse = loader.loadClass("yj").getMethod("o", byte[].class, tlv);
        List<byte[]> result = new ArrayList<>();
        for (int tag : tags) {
            Object field = tlv.getConstructor().newInstance();
            int n = (int)parse.invoke(null, body, field);
            check(n > 0 && n <= body.length && (int)tlv.getMethod("b").invoke(field) == tag);
            result.add((byte[])tlv.getMethod("a").invoke(field));
            body = Arrays.copyOfRange(body, n, body.length);
        }
        check(body.length == 0);
        return result;
    }

    // R() queries a vendor Wi-Fi Direct manager unavailable to this guest.
    // Use Q() for capabilities and a synthetic, offline AirLink block for 243.
    private static byte[] extendedFixture(ClassLoader loader, Object sender) throws Exception {
        var codec = loader.loadClass("yj");
        var tlv = codec.getMethod("k", int.class, byte[].class);
        var integer = codec.getMethod("a", int.class);
        var airlink = new java.io.ByteArrayOutputStream();
        airlink.write((byte[])tlv.invoke(null, 1, "11.0.0.4".getBytes(java.nio.charset.StandardCharsets.US_ASCII)));
        airlink.write((byte[])tlv.invoke(null, 2, integer.invoke(null, 1472)));
        airlink.write((byte[])tlv.invoke(null, 3, integer.invoke(null, 0)));
        var body = new java.io.ByteArrayOutputStream();
        body.write((byte[])tlv.invoke(null, 1, new byte[]{4}));
        body.write((byte[])tlv.invoke(null, 3, sender.getClass().getField("c").get(sender)));
        body.write((byte[])tlv.invoke(null, 240, sender.getClass().getMethod("Q").invoke(sender)));
        body.write((byte[])tlv.invoke(null, 243, airlink.toByteArray()));
        body.write((byte[])tlv.invoke(null, 5, new byte[]{2}));
        return body.toByteArray();
    }

    static String run(android.content.Context ctx, ClassLoader loader) {
        String stage = "setup";
        try {
            loader.loadClass("z83").getMethod("j1", android.content.Context.class)
                    .invoke(null, ctx.getApplicationContext());
            // Supply a local test address to the disposable SDK instance.
            // No OS address lookup and no real radio connection.
            Class<?> local = loader.loadClass("od");
            Object info = local.getMethod("z").invoke(null);
            local.getField("o").set(info, "02:00:00:00:00:42");
            Class<?> link = loader.loadClass("ew");
            Class<?> session = loader.loadClass("lk");
            Class<?> device = loader.loadClass("com.hihonor.nearby.controller.InnerNearbyDevice");
            Object candidate = device.getMethod("buildInnerNearbyDevice", String.class).invoke(null, "Lab");
            List<byte[]> sent = new ArrayList<>();
            Object channel = Proxy.newProxyInstance(loader, new Class<?>[]{link}, (proxy, method, args) -> {
                switch (method.getName()) {
                    case "getChannel": return 1;
                    case "getDevice": return candidate;
                    case "o": return true;
                    case "b":
                        check((int)args[0] == 0 && (int)args[1] == 0);
                        sent.add((byte[])args[2]);
                        return true;
                    case "j": check((boolean)args[0]); return null;
                    case "k": return null;
                    default: throw new AssertionError();
                }
            });
            StringBuilder openings = new StringBuilder();
            var pack = loader.loadClass("yj").getMethod("j", Integer.class, Integer.class,
                    byte[].class, byte[].class);
            for (boolean extended : new boolean[]{false,true}) {
                stage = extended ? "extended" : "basic";
                Object sender = session.getConstructor(link).newInstance(channel);
                stage += "_start";
                sent.clear();
                try {
                    if (extended) sent.add(extendedFixture(loader, sender));
                    else session.getMethod("r", boolean.class).invoke(sender, false);
                } finally {
                    ((Handler)session.getField("g").get(sender))
                            .removeCallbacks((Runnable)session.getField("h").get(sender));
                }
                check(sent.size() == 1);
                stage += "_fields";
                List<byte[]> fields = values(loader, sent.get(0),
                        extended ? new int[]{1,3,240,243,5} : new int[]{1,3,5});
                check(Arrays.equals(fields.get(0), new byte[]{4}));
                check(fields.get(1).length == 12 && Arrays.equals(fields.get(1), (byte[])session.getField("c").get(sender)));
                check(Arrays.equals(fields.get(fields.size()-1), new byte[]{2}));
                // Only the synthetic SDK radio address is used, the access
                // point is inactive, and the fixture has no account. Keep
                // generated frames in this disposable guest until comparison.
                byte[] frame = (byte[])pack.invoke(null, 0, 0, sent.get(0), null);
                openings.append(android.util.Base64.encodeToString(frame, android.util.Base64.NO_WRAP))
                        .append('\n');
                if (extended) {
                    check(fields.get(2).length > 0 && fields.get(3).length > 0);
                } else {
                    stage = "reply";
                    Object responder = session.getConstructor(link).newInstance(channel);
                    var parse = session.getMethod("x", byte[].class);
                    byte[] reply = (byte[])parse.invoke(responder, (Object)sent.get(0));
                    List<byte[]> answer = values(loader, reply, 2, 4, 6);
                    check(Arrays.equals(answer.get(0), new byte[]{4}));
                    check(Arrays.equals(answer.get(1), (byte[])session.getField("c").get(responder)));
                    check(Arrays.equals(answer.get(2), new byte[]{2}));
                    stage = "versions";
                    byte[] more = (byte[])parse.invoke(sender, (Object)reply);
                    check(Arrays.equals(values(loader, more, 11).get(0), new byte[]{1,2,3,4,6}));
                    check(!session.getField("j").getBoolean(sender) && !session.getField("j").getBoolean(responder));
                }
            }
            try (var file = ctx.openFileOutput("openings", android.content.Context.MODE_PRIVATE)) {
                file.write(openings.toString().getBytes(java.nio.charset.StandardCharsets.US_ASCII));
            }
            return "hello_basic_reply_versions_airlink_fixture";
        } catch (Exception | LinkageError | AssertionError failure) {
            Throwable root = failure;
            while (root.getCause() != null && root.getCause() != root) root = root.getCause();
            String label = root.getClass().getSimpleName();
            if (root instanceof ClassNotFoundException && root.getMessage() != null) {
                var symbol = java.util.regex.Pattern.compile("com[.]hihonor[.][a-zA-Z0-9.]+").matcher(root.getMessage());
                if (symbol.find()) label = "missing_" + symbol.group().substring(symbol.group().lastIndexOf('.') + 1);
            }
            String where = "";
            for (Throwable t = failure; t != null; t = t.getCause()) {
                for (StackTraceElement f : t.getStackTrace()) {
                    if (f.getClassName().matches("lk|od|wb|z83|.*WifiApi|.*P2pManager")) {
                        where = "_" + f.getClassName().replaceFirst(".*[.]", "") + "_" + Math.max(f.getLineNumber(),0);
                        break;
                    }
                }
            }
            return "failed_" + stage + where + "_" + label;
        }
    }
}
