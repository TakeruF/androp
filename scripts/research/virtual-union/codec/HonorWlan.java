// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.content.ContextWrapper;
import android.content.res.Resources;
import android.os.Handler;
import android.util.Base64;
import java.io.ByteArrayOutputStream;
import java.io.OutputStream;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;

/** Channel 8 on a fresh offline guest. The clear opening goes to an in-memory
 * receiver. Only report the requested mode and whether a reply was written. */
final class HonorWlan {
    // Produce only the public DeviceId record for the disposable fake radio.
    // Neither the account nor a real scan result is used for this comparison.
    private static byte[] discoveryRecord(ClassLoader loader, Object local) throws Exception {
        String pkg = "com.hihonor.nearby.ble.advstack.";
        Class<?> base = loader.loadClass(pkg + "BleAdvertiser");
        Class<?> field = loader.loadClass(pkg + "BleAdvertiser$f");
        Object writer = loader.loadClass(pkg + "DiscoverAdvertiser").getConstructor().newInstance();
        byte[] device = (byte[])local.getClass().getMethod("C").invoke(local);
        byte[] record = (byte[])base.getMethod("c", field, byte[].class)
                .invoke(writer, field.getField("DeviceId").get(null), device);
        if (record.length != 7 || record[0] != 6) throw new AssertionError();
        return record;
    }

    private static Object channel(ClassLoader loader, Object device, OutputStream sink) throws Exception {
        Class<?> iface = loader.loadClass("x61");
        Object link = Proxy.newProxyInstance(loader, new Class<?>[]{iface}, (proxy, method, args) -> {
            switch (method.getName()) {
                case "getChannel": return 8;
                case "getOutputStream": return sink;
                case "getRemoteNearbyDevice": return device;
                default: throw new AssertionError();
            }
        });
        return loader.loadClass("yx2").getConstructor(iface).newInstance(link);
    }

    // Observe the outer protocol mode only. Discard every byte immediately.
    // Never export or reuse an OEM response or access any security material.
    private static final class ReplyMode extends OutputStream {
        int count, mode = -1;
        boolean control = true;
        @Override public void write(int value) {
            int octet = value & 255;
            if (count == 0) control &= octet == 0x7f;
            if (count == 1) control &= octet == 0x80;
            if (count == 2 && control) mode = octet;
            count++;
        }
    }

    private static String firstReply(ClassLoader loader, byte[] frame, boolean observeDispatch) throws Exception {
        Class<?> dev = loader.loadClass("com.hihonor.nearby.controller.InnerNearbyDevice");
        Object remote = dev.getMethod("buildInnerNearbyDevice", String.class).invoke(null, "020000000043");
        dev.getMethod("setDevType", int.class).invoke(remote, 7);
        ReplyMode sink = new ReplyMode();
        Object receiver = channel(loader, remote, sink);
        Class<?> type = receiver.getClass();
        int[] mode = {-1};
        if (observeDispatch) {
            // A separate, rejecting transport counts the requested mode even
            // on a guest without an OEM provider. Never examine byte arrays.
            Class<?> writer = loader.loadClass("zj");
            Object observer = Proxy.newProxyInstance(loader, new Class<?>[]{writer}, (proxy, method, args) -> {
                if (method.getName().equals("getChannel")) return 8;
                if (!method.getName().equals("a") || (int)args[0] != 0 || mode[0] != -1)
                    throw new AssertionError();
                mode[0] = (int)args[1];
                return false;
            });
            type.getMethod("u", writer).invoke(receiver, observer);
        }
        Class<?> holder = loader.loadClass("b43");
        Object message = holder.getConstructor().newInstance();
        int used = (int)loader.loadClass("yj").getMethod("m", byte[].class, holder, byte[].class)
                .invoke(null, frame, message, null);
        if (used != frame.length || (int)holder.getMethod("b").invoke(message) != 0)
            return "bad_request";
        Object session = type.getField("c").get(receiver);
        try {
            type.getMethod("v", boolean.class).invoke(receiver, true);
            if (sink.count != 0 || mode[0] != -1) return "unsolicited";
            try {
                type.getMethod("s", holder).invoke(receiver, message);
            } catch (java.lang.reflect.InvocationTargetException ex) {
                if (observeDispatch || sink.count != 0) throw ex;
                Throwable root = ex;
                while (root.getCause() != null && root.getCause() != root) root = root.getCause();
                if (root instanceof Resources.NotFoundException) return "missing_resource";
                if (root instanceof ClassNotFoundException) {
                    // Only a short class label, never the error text, paths or arguments.
                    var match = java.util.regex.Pattern.compile(
                            "(?:[A-Za-z][A-Za-z0-9_]*[./]){2,}([A-Za-z][A-Za-z0-9_]{0,18})\\b")
                            .matcher(String.valueOf(root.getMessage()));
                    return "missing_" + (match.find() ? match.group(1) : "class");
                }
                throw ex;
            }
            if ((boolean)session.getClass().getMethod("n").invoke(session))
                throw new AssertionError();
            if (observeDispatch) return mode[0] == 1 ? "mode1" : "unexpected";
            if (sink.count == 0) return "no_reply";
            if (sink.mode == 0x81) return "protected";
            return sink.mode == 0x80 ? "clear" : "other";
        } finally {
            Class<?> hello = session.getClass();
            ((Handler)hello.getField("g").get(session)).removeCallbacks(
                    (Runnable)hello.getField("h").get(session));
        }
    }

    static String open(Context ctx, ClassLoader loader, String hex, String phone, String mac,
                       String summary) {
        String stage = "setup";
        try {
            // Resolve the installed APK's packaged resources normally. Keep
            // permissions, services and storage scoped to our offline probe.
            Resources resources = ctx.getPackageManager().getResourcesForApplication("com.hihonor.nearby");
            Context fixture = new ContextWrapper(ctx.getApplicationContext()) {
                @Override public Resources getResources() { return resources; }
                @Override public Context getApplicationContext() { return this; }
            };
            loader.loadClass("z83").getMethod("j1", Context.class).invoke(null, fixture);
            Class<?> local = loader.loadClass("od");
            Object radio = local.getMethod("z").invoke(null);
            local.getField("o").set(radio, "02:00:00:00:00:42");
            stage = "publish";
            Object device = HonorDispatch.pc(loader, hex, phone, mac, summary);
            stage = "picker";
            boolean picker = java.util.Arrays.asList(ctx.getAssets().list("")).contains("honor-picker.bin");
            if (picker) HonorPicker.check(ctx, loader, device);
            stage = "route";
            Class<?> selector = loader.loadClass("uj");
            Object route = selector.getMethod("f", java.util.List.class).invoke(
                    selector.getMethod("b").invoke(null),
                    device.getClass().getMethod("getDiscoveryInfoList").invoke(device));
            if (route == null || !phone.equals(route.getClass().getMethod("e").invoke(route)) ||
                    !mac.equals(route.getClass().getMethod("g").invoke(route)))
                return "honor_wlan_wrong_route";
            Class<?> channel = loader.loadClass("yx2");
            Class<?> hello = loader.loadClass("lk");
            StringBuilder result = new StringBuilder();
            stage = "discovery";
            result.append(Base64.encodeToString(discoveryRecord(loader, radio), Base64.NO_WRAP)).append('\n');
            String reply = "none";
            for (boolean extended : new boolean[]{false, true}) {
                stage = extended ? "extended" : "basic";
                ByteArrayOutputStream sink = new ByteArrayOutputStream();
                Object sender = channel(loader, device, sink);
                channel.getMethod("p", boolean.class).invoke(sender, true);
                Object session = channel.getField("c").get(sender);
                try {
                    // dw.v starts the protocol without starting yx2's reader thread.
                    // For a PC (type 7) the real dispatcher selects true.
                    channel.getMethod("v", boolean.class).invoke(sender, extended);
                } finally {
                    ((Handler)hello.getField("g").get(session)).removeCallbacks(
                            (Runnable)hello.getField("h").get(session));
                }
                byte[] frame = sink.toByteArray();
                if (frame.length < 7 || frame.length > 4096 || frame[0] != 0x7f ||
                        frame[1] != -128 || frame[2] != -128 || frame[3] != -128)
                    return "honor_wlan_unexpected";
                result.append(Base64.encodeToString(frame, Base64.NO_WRAP)).append('\n');
                if (extended) {
                    stage = "dispatch";
                    reply = firstReply(loader, frame, true);
                    if (!reply.equals("mode1")) return "honor_wlan_unexpected_dispatch";
                    stage = "reply";
                    reply += "_" + firstReply(loader, frame, false);
                }
            }
            try (var file = ctx.openFileOutput("wlan-openings", Context.MODE_PRIVATE)) {
                file.write(result.toString().getBytes(StandardCharsets.US_ASCII));
            }
            return (picker ? "picker_" : "") + "honor_pc_wlan_" + reply;
        } catch (Exception | LinkageError | AssertionError error) {
            Throwable cause = error;
            while (cause.getCause() != null && cause.getCause() != cause) cause = cause.getCause();
            String where = "";
            for (StackTraceElement item : cause.getStackTrace()) {
                String file = item.getClassName().replaceFirst(".*[.]", "");
                if (file.matches("lk|yx2|dw|P2pManager|WifiApi|HonorWlan|HonorPicker")) {
                    where = "_" + file + "_" + Math.max(item.getLineNumber(), 0);
                    break;
                }
            }
            if (stage.equals("publish")) stage += "_" + HonorDispatch.stage;
            return "wlan_" + stage + where + "_" + cause.getClass().getSimpleName();
        }
    }
}
