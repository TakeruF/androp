// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import org.json.JSONArray;

/** Only synthetic SSDP data, in a private guest without network permissions. */
final class VivoLan {
    private static final String ROOT = "com.vivo.connbase.";
    private static final String SHARE = "com.vivo.share.CONNECT_PC";
    private static final String SUITE = "com.vivo.pcsuite.SERVICE";

    static String check(Context context) throws Exception {
        ClassLoader loader = FormatFixture.load(context, 6270944,
                "7987b671f5df1f94c9b7dabcb788e2da3c338a1af9a7d5f1ccf075c92e9b025a");
        Class<?> query = loader.loadClass(ROOT + "n0.d.d");
        Class<?> response = loader.loadClass(ROOT + "n0.d.c");
        Class<?> codec = loader.loadClass(ROOT + "e0.g.d");
        JSONArray frames = new JSONArray();
        for (String open : new String[]{"", "synthetic"}) {
            for (String services : new String[]{SHARE, SHARE + "--" + SUITE, SUITE + "--" + SHARE, SUITE}) {
                Object item = query.getConstructor().newInstance();
                query.getMethod("a", String.class).invoke(item, "abc123");
                query.getMethod("b", String.class).invoke(item, open);
                query.getMethod("c", String.class).invoke(item, services);
                frames.put(query.getMethod("a").invoke(item));
            }
        }
        // Feed the decoded compatGsonStr to the same JSON reader as n0.b.
        // No service startup, account or network connection.
        String json = "{\"deviceType\":\"pc\",\"deviceId\":\"02aabbccddee\",\"deviceName\":\"Lab\","
                + "\"serviceRecord\":\"" + SHARE + "\",\"openId\":\"\",\"account\":\"\",\"port\":10191}";
        Object pc = codec.getMethod("a", String.class, Class.class).invoke(null, json, response);
        if (!"pc".equals(response.getMethod("g").invoke(pc))
                || !"02aabbccddee".equals(response.getMethod("h").invoke(pc))
                || !"Lab".equals(response.getMethod("f").invoke(pc))
                || !SHARE.equals(response.getMethod("n").invoke(pc))
                || !"".equals(response.getMethod("k").invoke(pc))
                || !"".equals(response.getMethod("b").invoke(pc))
                || !Integer.valueOf(10191).equals(response.getMethod("m").invoke(pc)))
            throw new AssertionError();
        frames.put(Base64.getEncoder().encodeToString(json.getBytes(StandardCharsets.UTF_8)));
        frames.put(response.getMethod("a").invoke(pc));
        try (var file = context.openFileOutput("synthetic.json", Context.MODE_PRIVATE)) {
            file.write(frames.toString().getBytes(StandardCharsets.UTF_8));
        }
        return "vivo_lan_frames";
    }
}
