// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.bluetooth.le.ScanResult;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Offline synthetic handoffs with the pinned Mi Share APK. */
final class MiGroup {
    private static ClassLoader pending;

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private static String string(JSONObject obj, String key) {
        Object value = obj.opt(key);
        check(value instanceof String && !((String)value).isEmpty());
        return (String)value;
    }

    static void checkScan(ClassLoader sender, ScanResult scan) throws Exception {
        check(scan != null && scan.getDevice() != null && scan.getScanRecord() != null
                && scan.getScanRecord().getBytes().length >= 62);
        Class<?> model = sender.loadClass("com.miui.mishare.connectivity.ble.central.MiBleDevice");
        check(model.getClassLoader() == sender);
        Object parsed = model.getMethod("fromScanResult", ScanResult.class).invoke(null, scan);
        check(parsed != null && "Virtual Fixture".equals(model.getMethod("getNickName").invoke(parsed)));
    }

    static String encode(ClassLoader sender, JSONObject validatedGroup, String receiverKey)
            throws Exception {
        check(receiverKey != null && !receiverKey.isEmpty());
        Class<?> model = sender.loadClass("com.miui.mishare.connectivity.P2pInfo");
        Class<?> producer = sender.loadClass("h1.d");
        check(model.getClassLoader() == sender && producer.getClassLoader() == sender);
        byte[] input = validatedGroup.toString().getBytes(StandardCharsets.UTF_8);
        Object packet = model.getConstructor(byte[].class).newInstance((Object)input);
        // Same producer as ble.central.g.z. Preserve its extra fields and omissions.
        byte[] bytes = (byte[])producer.getMethod("b", model, String.class)
            .invoke(null, packet, receiverKey);
        check(bytes != null && bytes.length > 0 && bytes.length <= 512);
        String wire = new String(bytes, StandardCharsets.UTF_8);
        JSONObject encoded = new JSONObject(wire);
        check(!receiverKey.equals(string(encoded, "key")));
        for (String field : new String[]{"mac", "ssid", "psk"})
            check(!string(validatedGroup, field).equals(string(encoded, field)));
        return wire;
    }

    /** Feed anDrop's actual 9954 read to DeviceStatus. Use the constructor
     * called by ConnectivityService, including UnionShare's BLE/P2P options,
     * rather than relying on defaults applied when decoding an incoming offer. */
    static byte[] direct(ClassLoader cl, byte[] status, JSONObject sample) throws Exception {
        String pkg = "com.miui.mishare.";
        Class<?> read = cl.loadClass(pkg + "connectivity.DeviceStatus");
        Class<?> model = cl.loadClass(pkg + "connectivity.P2pInfo");
        Class<?> config = cl.loadClass(pkg + "ConnectionConfig");
        Class<?> builder = cl.loadClass(pkg + "ConnectionConfig$Builder");
        Class<?> producer = cl.loadClass("h1.d");
        for (Class<?> type : new Class<?>[]{read, model, config, builder, producer})
            check(type.getClassLoader() == cl);
        Object peer = read.getConstructor(byte[].class).newInstance((Object)status);
        JSONObject value = new JSONObject(new String(status, StandardCharsets.UTF_8));
        String key = string(value, "key");
        check(key.equals(read.getField("publicKey").get(peer)) && read.getField("state").getInt(peer) == 0
                && string(value, "mac").equals(read.getField("p2pMacAddress").get(peer)));
        Object options = builder.getConstructor().newInstance();
        builder.getMethod("setGuidingNetworkType", int.class).invoke(options, 1);
        builder.getMethod("setMainNetworkType", int.class).invoke(options, 1);
        builder.getMethod("setProtocolType", int.class).invoke(options, 2);
        Object packet = model.getConstructor(String.class, String.class, int.class, int.class,
                config, String.class, String.class, int.class)
            .newInstance("af01", string(sample, "mac"), sample.getInt("port"), sample.getInt("freq"),
                builder.getMethod("build").invoke(options), string(sample, "ssid"), string(sample, "psk"), 0);
        return (byte[])producer.getMethod("b", model, String.class).invoke(null, packet, key);
    }

    /** Use MiShare's own ZIP writer. D1.m supplies each numbered display
     * name and byte count. No ContentResolver or network service is needed. */
    static byte[] archive(ClassLoader cl, int count) throws Exception {
        Class<?> archive = cl.loadClass("D1.a");
        Class<?> type = cl.loadClass("D1.a$e");
        Class<?> output = cl.loadClass("D1.a$d");
        check(archive.getClassLoader() == cl && type.getClassLoader() == cl && output.getClassLoader() == cl);
        // Public methods on package-private types in the pinned APK.
        var format = archive.getMethod("a", String.class);
        var init = output.getConstructor(java.io.OutputStream.class, type);
        var entry = output.getMethod("e", String.class, long.class);
        var write = output.getMethod("write", byte[].class, int.class, int.class);
        var finish = output.getMethod("c");
        for (var method : new java.lang.reflect.Method[]{format, entry, write, finish}) method.setAccessible(true);
        init.setAccessible(true);
        String[] names = {"受信確認 中文.pdf", "補足.txt"};
        // One blank page with a complete cross-reference table.
        String pdf = "%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
                + "2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
                + "3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] /Resources << >> >>\nendobj\n"
                + "xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
                + "trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n201\n%%EOF\n";
        byte[][] files = {pdf.getBytes(StandardCharsets.US_ASCII), "確認\n".getBytes(StandardCharsets.UTF_8)};
        var bytes = new java.io.ByteArrayOutputStream();
        try (var writer = (java.io.Closeable)init.newInstance(bytes, format.invoke(null, "application/zip"))) {
            for (int i = 0; i < count; ++i) {
                entry.invoke(writer, i + "/" + names[i], (long)files[i].length);
                write.invoke(writer, files[i], 0, files[i].length);
                finish.invoke(writer);
            }
        }
        check(bytes.size() > 0 && bytes.size() <= 4096);
        return bytes.toByteArray();
    }

    static synchronized String prepare(ClassLoader cl) throws Exception {
        pending = null;
        // DeviceStatus obtains its public key from this class. The pair is
        // initialized once per loader, so each trial needs a fresh loader.
        Class<?> security = cl.loadClass("j1.b");
        check(security.getClassLoader() == cl);
        String key = (String)security.getMethod("h").invoke(null);
        check(key != null && !key.isEmpty());
        pending = cl;
        return key;
    }

    static synchronized JSONObject consume(String wire) throws Exception {
        ClassLoader cl = pending;
        pending = null;
        check(cl != null && wire != null && wire.length() <= 512);
        byte[] bytes = wire.getBytes(StandardCharsets.UTF_8);
        check(bytes.length <= 512);
        JSONObject encoded = new JSONObject(wire);
        check(encoded.length() == 7 && encoded.opt("port") instanceof Integer
                && encoded.opt("freq") instanceof Integer);
        for (String field : new String[]{"key", "mac", "ssid", "psk", "id"})
            string(encoded, field);

        // Match i1.a$c's receive path, stopping before dispatch to the service.
        Class<?> model = cl.loadClass("com.miui.mishare.connectivity.P2pInfo");
        Object packet = model.getConstructor(byte[].class).newInstance((Object)bytes);
        Object decoded = cl.loadClass("h1.d").getMethod("a", model, String.class)
            .invoke(null, packet, encoded.getString("key"));
        check(Boolean.TRUE.equals(model.getMethod("l").invoke(decoded)));
        JSONObject result = new JSONObject()
            .put("id", model.getMethod("d").invoke(decoded))
            .put("mac", model.getMethod("f").invoke(decoded))
            .put("port", model.getMethod("g").invoke(decoded))
            .put("freq", model.getMethod("e").invoke(decoded))
            .put("ssid", model.getMethod("j").invoke(decoded))
            .put("psk", model.getMethod("i").invoke(decoded));
        for (String field : new String[]{"id", "port", "freq"})
            check(encoded.get(field).equals(result.opt(field)));
        // The vendor helper can return its input unchanged on key setup failure.
        for (String field : new String[]{"mac", "ssid", "psk"})
            check(!encoded.get(field).equals(string(result, field)));
        return result;
    }
}
