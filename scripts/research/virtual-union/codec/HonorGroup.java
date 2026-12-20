// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.bluetooth.BluetoothDevice;
import android.bluetooth.le.ScanRecord;
import android.bluetooth.le.ScanResult;
import android.os.ParcelUuid;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;
import java.util.Map;
import org.json.JSONObject;

/** Synthetic advertisements and group data only, using the pinned HnNearby APK. */
final class HonorGroup {
    private static final String MODEL = "com.hihonor.nearby.channel.p2p.a";
    private static Class<?> pending;

    static void checkScan(ClassLoader sender, ScanResult scan) throws Exception {
        check(scan != null && scan.isConnectable() && scan.getDevice() != null);
        ScanRecord record = scan.getScanRecord();
        ParcelUuid union = ParcelUuid.fromString("00003331-0000-1000-8000-008123456789");
        check(record != null && Collections.singletonList(union).equals(record.getServiceUuids()));
        Map<ParcelUuid, byte[]> data = record.getServiceData();
        ParcelUuid primary = ParcelUuid.fromString("000002ff-0000-1000-8000-00805f9b34fb");
        ParcelUuid response = ParcelUuid.fromString("0000ffff-0000-1000-8000-00805f9b34fb");
        byte[] label = Arrays.copyOf("7890abcd12anDrop-ABCD".getBytes(StandardCharsets.US_ASCII), 27);
        label[26] = 1;
        check(data != null && data.size() == 2
                && Arrays.equals(data.get(primary), "123456".getBytes(StandardCharsets.US_ASCII))
                && Arrays.equals(data.get(response), label));

        // h2.q normally checks the service UUID before h2.t selects the two
        // entries and calls kx0.T. Use the original map without starting discovery.
        Class<?> parser = sender.loadClass("h2");
        Class<?> model = sender.loadClass("kx0");
        check(parser.getClassLoader() == sender && model.getClassLoader() == sender);
        Object parsed = parser.getMethod("t", BluetoothDevice.class, Map.class)
            .invoke(null, scan.getDevice(), data);
        check(model.isInstance(parsed) && "MTA".equals(model.getMethod("A").invoke(parsed)));
        check(model.getField("q").getInt(parsed) == 0xff
                && !model.getField("g").getBoolean(parsed)  // 2.4 GHz only
                && model.getField("s").getBoolean(parsed)); // encrypted handoff
        check(Integer.valueOf(0xffff).equals(model.getMethod("p").invoke(parsed))
                && Integer.valueOf(1).equals(model.getMethod("k").invoke(parsed)));
        check(Arrays.equals("1234567890abcd12".getBytes(StandardCharsets.US_ASCII),
                            (byte[])model.getMethod("n").invoke(parsed)));
        // HnNearby retains all 16 name bytes, including the five padding bytes.
        check("anDrop-ABCD\0\0\0\0\0".equals(model.getMethod("m").invoke(parsed)));
    }

    // One in-memory session. If Android reclaims the process the offer must fail.
    static String prepare(ClassLoader receiver) throws Exception {
        pending = receiver.loadClass(MODEL);
        return (String)pending.getMethod("c").invoke(null);
    }

    static JSONObject consume(String wire) throws Exception {
        Class<?> reader = pending;
        pending = null;
        check(reader != null && wire.length() <= 512);
        JSONObject encoded = new JSONObject(wire);
        check(encoded.length() == 7 && encoded.opt("port") instanceof Integer
                && encoded.opt("freq") instanceof Integer);
        for (String field : new String[]{"key", "mac", "ssid", "psk", "id"}) string(encoded, field);
        JSONObject result = read(reader, wire);
        for (String field : new String[]{"id", "port", "freq"})
            check(result.get(field).equals(encoded.get(field)));
        return result;
    }

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private static String string(JSONObject obj, String name) {
        Object value = obj.opt(name);
        check(value instanceof String && !((String)value).isEmpty());
        return (String)value;
    }

    static String encode(ClassLoader sender, JSONObject group, String receiverKey) throws Exception {
        Class<?> writer = sender.loadClass(MODEL);
        check(writer.getClassLoader() == sender);
        return produce(writer, group, receiverKey);
    }

    private static String produce(Class<?> writer, JSONObject group, String receiverKey)
            throws Exception {
        return (String)writer.getMethod("b", boolean.class, String.class, String.class,
                int.class, int.class, String.class, String.class, String.class)
            .invoke(null, true, string(group, "id"), string(group, "mac"), group.getInt("port"),
                    group.getInt("freq"), string(group, "ssid"), string(group, "psk"), receiverKey);
    }

    static JSONObject decode(ClassLoader sender, ClassLoader receiver, JSONObject group)
            throws Exception {
        Class<?> writer = sender.loadClass(MODEL);
        Class<?> reader = receiver.loadClass(MODEL);
        // Each side maintains its own ephemeral state in static fields.
        check(writer != reader && writer.getClassLoader() == sender
                && reader.getClassLoader() == receiver);
        check(group.length() == 6 && group.opt("port") instanceof Integer
                && group.opt("freq") instanceof Integer);
        String receiverKey = (String)reader.getMethod("c").invoke(null);
        check(receiverKey != null && !receiverKey.isEmpty());
        String wire = produce(writer, group, receiverKey);
        check(wire != null && !wire.isEmpty());
        JSONObject encoded = new JSONObject(wire);
        check(encoded.length() == 7 && !receiverKey.equals(string(encoded, "key")));
        for (String field : new String[]{"id", "port", "freq"})
            check(group.get(field).equals(encoded.opt(field)));
        for (String field : new String[]{"mac", "ssid", "psk"})
            check(!group.get(field).equals(string(encoded, field)));

        JSONObject result = read(reader, wire);
        for (String field : new String[]{"id", "mac", "port", "freq", "ssid", "psk"})
            check(group.get(field).equals(result.opt(field)));
        return result;
    }

    private static JSONObject read(Class<?> reader, String wire) throws Exception {
        // Pass the original serialized handoff to the receiver, without rewriting it.
        String output = (String)reader.getMethod("a", String.class).invoke(null, wire);
        check(output != null && !output.isEmpty());
        JSONObject join = new JSONObject(output);
        return new JSONObject()
            .put("id", reader.getMethod("g").invoke(null))
            .put("mac", string(join, "goMac"))
            .put("port", reader.getMethod("h").invoke(null))
            .put("freq", reader.getMethod("e").invoke(null))
            .put("ssid", string(join, "ssid"))
            .put("psk", string(join, "password"));
    }
}
