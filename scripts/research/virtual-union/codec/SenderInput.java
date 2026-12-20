// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.util.JsonReader;
import android.util.JsonToken;
import java.io.StringReader;
import java.security.KeyFactory;
import java.security.spec.X509EncodedKeySpec;
import java.util.Arrays;
import java.util.Base64;
import org.json.JSONObject;

/** Strict input shared by the three offline group producers. */
final class SenderInput {
    private static void check(boolean valid) {
        if (!valid) throw new IllegalArgumentException();
    }

    private static String string(JSONObject group, String key) {
        Object value = group.opt(key);
        check(value instanceof String);
        return (String)value;
    }

    // JSONObject(String) alone accepts duplicate members and trailing input.
    static JSONObject parse(String input, String receiverKey) throws Exception {
        check(input != null && input.length() <= 512);
        JSONObject group = new JSONObject();
        try (JsonReader reader = new JsonReader(new StringReader(input))) {
            reader.beginObject();
            while (reader.hasNext()) {
                String name = reader.nextName();
                check(!group.has(name));
                if ("port".equals(name) || "freq".equals(name)) {
                    check(reader.peek() == JsonToken.NUMBER);
                    String number = reader.nextString();
                    check(number.matches("0|[1-9][0-9]{0,4}"));
                    group.put(name, Integer.parseInt(number));
                } else {
                    check(reader.peek() == JsonToken.STRING);
                    group.put(name, reader.nextString());
                }
            }
            reader.endObject();
            check(reader.peek() == JsonToken.END_DOCUMENT);
        }
        check(group.length() == 6 && Integer.valueOf(38627).equals(group.opt("port"))
                && group.opt("freq") instanceof Integer
                && group.getInt("freq") >= 0 && group.getInt("freq") <= 7100
                && string(group, "id").matches("[0-9a-f]{16}")
                && string(group, "mac").equals("02:00:00:00:00:43")
                && string(group, "ssid").matches("DIRECT-AB-[0-9a-f]{10}")
                && string(group, "psk").matches("[0-9a-f]{24}"));
        // Canonical DER SubjectPublicKeyInfo for an uncompressed P-256 point.
        check(receiverKey != null && receiverKey.length() == 124
                && receiverKey.startsWith("MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE"));
        byte[] der = Base64.getDecoder().decode(receiverKey);
        check(der.length == 91 && receiverKey.equals(Base64.getEncoder().encodeToString(der)));
        check(Arrays.equals(der, KeyFactory.getInstance("EC")
                .generatePublic(new X509EncodedKeySpec(der)).getEncoded()));
        return group;
    }
}
