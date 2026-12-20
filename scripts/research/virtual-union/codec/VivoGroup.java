// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.bluetooth.le.ScanResult;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import java.util.Map;
import org.json.JSONObject;

/** PD2224 lab fixtures only. The APK supplies the public crypto methods.
 * The JSON mapping normally lives in the private BluetoothLeService callbacks. */
final class VivoGroup {
    private static VivoGroup pending;
    private final Class<?> codec;
    private final Map<?, ?> session;

    private VivoGroup(ClassLoader cl) throws Exception {
        codec = cl.loadClass("com.vivo.share.connect.ble.a");
        check(codec.getClassLoader() == cl);
        session = (Map<?, ?>)codec.getMethod("f").invoke(null);
        check(session != null);
    }

    private static void check(boolean ok) {
        if (!ok) throw new IllegalArgumentException("Invalid vivo lab group");
    }

    // Invoke only the pinned APK's in-process cache on the fixed NetSim
    // ScanResult. The probe holds no Bluetooth permissions or OEM services.
    static void checkScan(ClassLoader sender, ScanResult scan) throws Exception {
        check(scan != null && scan.getDevice() != null && scan.getScanRecord() != null);
        Class<?> type = sender.loadClass("com.vivo.share.connect.ble.DeviceCache");
        Class<?> listener = sender.loadClass(type.getName() + "$a");
        Class<?> device = sender.loadClass("com.vivo.share.connect.Device");
        check(type.getClassLoader() == sender && listener.getClassLoader() == sender);
        Object cache = type.getConstructor().newInstance();
        Method subscribe = type.getDeclaredMethod("s", listener);
        Method observe = type.getDeclaredMethod("o", ScanResult.class);
        Method band = type.getDeclaredMethod("c", String.class);
        Method encryption = type.getDeclaredMethod("k", String.class);
        for (Method method : new Method[]{subscribe, observe, band, encryption}) method.setAccessible(true);
        Object[] found = new Object[1];
        Object callback = Proxy.newProxyInstance(sender, new Class<?>[]{listener}, (p, event, values) -> {
            if ("a".equals(event.getName())) {
                check(found[0] == null);
                found[0] = values[0];
            }
            return null;
        });
        subscribe.invoke(cache, callback);
        observe.invoke(cache, scan);
        check(device.isInstance(found[0]));
        String id = "1234567890abcd12";
        check(id.equals(device.getMethod("i").invoke(found[0])));
        check("anDrop-ABCD".equals(device.getMethod("j").invoke(found[0])));
        check(Integer.valueOf(0).equals(band.invoke(cache, id)));
        check(Boolean.TRUE.equals(encryption.invoke(cache, id)));
    }

    private static String string(JSONObject json, String name) {
        Object value = json.opt(name);
        check(value instanceof String && !((String)value).isEmpty());
        return (String)value;
    }

    // K0 obtains a fresh sender pair on the receiver's curve. R0 encrypts
    // each field separately. The lab maps only the seven common JSON fields,
    // omitting the service's name, count and optional vivo-specific metadata.
    static String encode(ClassLoader sender, JSONObject validatedGroup, String receiverKey)
            throws Exception {
        check(receiverKey != null && receiverKey.length() == 124
                && receiverKey.startsWith("MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE"));
        byte[] peer = Base64.getDecoder().decode(receiverKey);
        check(peer.length == 91 && receiverKey.equals(Base64.getEncoder().encodeToString(peer)));
        Class<?> writer = sender.loadClass("com.vivo.share.connect.ble.a");
        check(writer.getClassLoader() == sender);
        Method derive = writer.getMethod("c", byte[].class, byte[].class);
        Method encrypt = writer.getMethod("b", byte[].class, byte[].class);
        Map<?, ?> pair = (Map<?, ?>)writer.getMethod("g", byte[].class).invoke(null, peer);
        check(pair != null);
        byte[] local = null, shared = null;
        try {
            byte[] key = (byte[])writer.getMethod("e", Map.class).invoke(null, pair);
            check(key != null && key.length == 91 && !Arrays.equals(key, peer));
            local = (byte[])writer.getMethod("d", Map.class).invoke(null, pair);
            check(local != null);
            shared = (byte[])derive.invoke(null, peer, local);
            check(shared != null && shared.length == 32);
            JSONObject wire = new JSONObject().put("id", string(validatedGroup, "id"));
            for (String field : new String[]{"ssid", "psk", "mac"}) {
                byte[] plain = string(validatedGroup, field).getBytes(StandardCharsets.UTF_8);
                try {
                    byte[] cipher = (byte[])encrypt.invoke(null, plain, shared);
                    check(cipher != null && cipher.length == plain.length && !Arrays.equals(cipher, plain));
                    wire.put(field, Base64.getEncoder().encodeToString(cipher));
                } finally {
                    Arrays.fill(plain, (byte)0);
                }
            }
            wire.put("freq", validatedGroup.getInt("freq")).put("port", validatedGroup.getInt("port"))
                    .put("key", Base64.getEncoder().encodeToString(key));
            String result = wire.toString();
            check(result != null && result.getBytes(StandardCharsets.UTF_8).length <= 512);
            return result;
        } finally {
            pair.clear();
            if (local != null) Arrays.fill(local, (byte)0);
            if (shared != null) Arrays.fill(shared, (byte)0);
        }
    }

    // Q0 creates a fresh pair for 9954. Only its public SPKI leaves this process.
    static synchronized String prepare(ClassLoader cl) throws Exception {
        pending = null;
        VivoGroup next = new VivoGroup(cl);
        byte[] publicKey = (byte[])next.codec.getMethod("e", Map.class).invoke(null, next.session);
        check(publicKey != null && publicKey.length == 91);
        pending = next;
        return Base64.getEncoder().encodeToString(publicKey);
    }

    static synchronized JSONObject consume(String wire) throws Exception {
        VivoGroup current = pending;
        pending = null;
        check(current != null);
        try {
            return current.read(wire);
        } finally {
            current.session.clear();
        }
    }

    private JSONObject read(String wire) throws Exception {
        check(wire != null && wire.length() <= 512 && wire.getBytes(StandardCharsets.UTF_8).length <= 512);
        JSONObject input = new JSONObject(wire);
        check(input.length() == 7 && input.opt("port") instanceof Integer && input.opt("freq") instanceof Integer);
        String id = string(input, "id");
        int port = input.getInt("port"), freq = input.getInt("freq");
        check(id.matches("[0-9a-f]{16}") && port >= 1024 && port <= 65535 && freq >= 0 && freq <= 7100);
        byte[] sender = Base64.getDecoder().decode(string(input, "key"));
        check(sender.length == 91);
        JSONObject group = new JSONObject().put("id", id).put("port", port).put("freq", freq);

        // L0 derives one session secret and decodes each of the three fields
        // separately. Use only the transient key pair generated above.
        Method derive = codec.getMethod("c", byte[].class, byte[].class);
        Method decode = codec.getMethod("a", byte[].class, byte[].class);
        byte[] local = (byte[])codec.getMethod("d", Map.class).invoke(null, session);
        byte[] shared = null;
        try {
            shared = (byte[])derive.invoke(null, sender, local);
            check(shared != null && shared.length == 32);
            for (String field : new String[]{"ssid", "psk", "mac"}) {
                byte[] encoded = Base64.getDecoder().decode(string(input, field));
                byte[] bytes = (byte[])decode.invoke(null, encoded, shared);
                check(bytes != null);
                try {
                    group.put(field, StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes)).toString());
                } finally {
                    Arrays.fill(bytes, (byte)0);
                }
            }
        } finally {
            if (local != null) Arrays.fill(local, (byte)0);
            if (shared != null) Arrays.fill(shared, (byte)0);
        }

        // CTR alone has no authentication. Join separately checks the commitment
        // supplied by the local harness before attempting a virtual connection.
        String mac = string(group, "mac"), ssid = string(group, "ssid"), psk = string(group, "psk");
        check(("02:00:00:00:00:43".equals(mac) && ssid.matches("DIRECT-AB-[0-9a-f]{10}")
                && psk.matches("[0-9a-f]{24}"))
                || ("02:00:00:00:00:42".equals(mac) && "DIRECT-AB-fixture".equals(ssid)
                && "fixture-only".equals(psk)));
        return group;
    }
}
