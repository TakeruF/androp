// SPDX-License-Identifier: GPL-3.0-only
package local.androp.osharetest;

import android.util.Base64;
import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;
import org.json.JSONObject;

/** Original OShare message and JSON codecs only. No transports or application state. */
final class Frames {
    private final Class<?> frame, types, json, offer, versions;

    Frames(ClassLoader loader) throws Exception {
        frame = loader.loadClass("ib.e");
        types = loader.loadClass("ib.b");
        json = loader.loadClass("db.c");
        offer = loader.loadClass("ib.d");
        versions = loader.loadClass("eb.a");
        for (Class<?> c : new Class<?>[]{frame, types, json, offer, versions})
            check(c.getClassLoader() == loader);
    }

    private static void check(boolean value) {
        if (!value) throw new AssertionError();
    }

    private JSONObject read(BufferedReader in, String predicate, int index) throws Exception {
        Object parsed = frame.getConstructor(String.class).newInstance(in.readLine());
        check(Boolean.TRUE.equals(types.getMethod(predicate, frame).invoke(null, parsed)));
        check(Integer.valueOf(index).equals(frame.getMethod("b").invoke(parsed)));
        return (JSONObject) frame.getMethod("c").invoke(parsed);
    }

    void parse(InputStream input) throws Exception {
        var in = new BufferedReader(new InputStreamReader(input, StandardCharsets.UTF_8));
        JSONObject version = read(in, "i", 0);
        check(version.getInt("version") == 1 && version.getInt("threadLimit") == 1);
        check(read(in, "f", 0) == null); // Bodyless sendRequest ACK.
        for (int type : new int[]{1, 3}) {
            JSONObject status = read(in, "n", type == 1 ? 100 : 101);
            check("test-42".equals(status.getString("taskId")) && status.getInt("type") == type);
            check((type == 1 ? "ok" : "declined").equals(status.getString("reason")));
        }
        check(in.readLine() == null);
    }

    private String encode(String command, int index, JSONObject body) throws Exception {
        Object message = frame.getConstructor(int.class, String.class, JSONObject.class)
                .newInstance(index, command, body);
        frame.getMethod("g", String.class).invoke(message, "action");
        return (String) frame.getMethod("f").invoke(message);
    }

    String generate() throws Exception {
        Object numbers = versions.getField("a").get(null);
        JSONObject version = (JSONObject) json.getMethod("p", int[].class).invoke(null, numbers);
        Class<?> s = String.class;
        Object task = offer.getConstructor(s, s, s, s, s, int.class, long.class)
                .newInstance("test-42", "sender-42", "Lab", "資料?.txt", "text/plain", 1, 13L);
        JSONObject request = (JSONObject) offer.getMethod("b").invoke(task);
        var status = json.getMethod("l", s, int.class, s);
        JSONArray frames = new JSONArray();
        frames.put(encode("versionNegotiation", 0, version));
        frames.put(encode("sendRequest", 0, request));
        frames.put(encode("status", 100, (JSONObject) status.invoke(null, "test-42", 1, "ok")));
        frames.put(encode("status", 101, (JSONObject) status.invoke(null, "test-42", 3, "user refuse")));
        return Base64.encodeToString(frames.toString().getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
    }
}
