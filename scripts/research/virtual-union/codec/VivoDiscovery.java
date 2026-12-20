// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import java.io.ByteArrayOutputStream;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import org.json.JSONArray;
import org.json.JSONObject;

/** Offline. Reconstruct the socket framing, then use the ConnBase 3080 or 3111 readers. */
final class VivoDiscovery {
    private static final String CRLF = "\r\n";
    private static final String ROOT = "com.vivo.handoff.core.";
    private static final String SHARE = "com.vivo.share.CONNECT_PC";
    private static final String ONLY_SCAN = "ONLY_SCAN_EXPOSEDMSG";
    private static final String PHONE = "abc123";

    // RxWlanImpl uses index + 1, not + 2. Its JSON reader gets a leading LF
    // in the first field name. Keep that detail in the test.
    private static Object query(Method parser, Class<?> type, String packet) throws Exception {
        String frame = packet.trim();
        if (!frame.startsWith("M-SEARCH * HTTP/1.1")) throw new AssertionError();
        String json = "{\"" + frame.substring(frame.indexOf(CRLF) + 1)
                .replace(":", "\":\"").replace(CRLF, "\",\"") + "\"}";
        return parser.invoke(null, json, type);
    }

    private static String response(Method parser, Class<?> type, String packet,
                                 String name, String service, String exposed, int port) throws Exception {
        String field = CRLF + "compatGsonStr:";
        if (!packet.startsWith("RESPONSE * HTTP/1.1" + CRLF) || !packet.contains(field))
            throw new AssertionError();
        String encoded = packet.substring(packet.indexOf(field) + field.length()).trim();
        String json = new String(Base64.getDecoder().decode(encoded), StandardCharsets.UTF_8);
        Object item = parser.invoke(null, json, type);
        if (!VivoPair.ID.equals(type.getMethod("getDeviceid").invoke(item))
                || !"pc".equals(type.getMethod("getDevice_type").invoke(item))
                || !name.equals(type.getMethod("getDevice_name").invoke(item))
                || !service.equals(type.getMethod("getService").invoke(item))
                || !"".equals(type.getMethod("getOpenid").invoke(item))
                || !"".equals(type.getMethod("getAccount").invoke(item))
                || !exposed.equals(type.getMethod("getExposed").invoke(item))
                || !Integer.valueOf(port).equals(type.getMethod("getPort").invoke(item)))
            throw new AssertionError("PC fields");
        return json;
    }

    // Only public payload and JSON codecs. No socket, service or device-state
    // methods. The test assembles the prefix and concatenates the three parts.
    private static void openings(Context context, ClassLoader conn, String pcReply, boolean x300) throws Exception {
        Class<?> type = VivoPair.checked(conn, ROOT + (x300 ? "s6.c" : "z6.c"));
        Class<?> json = VivoPair.checked(conn, ROOT + (x300 ? "w4.h" : "t4.h"));
        Class<?> sizes = VivoPair.checked(conn, ROOT + (x300 ? "w4.c" : "t4.c"));
        Method parse = json.getMethod("j0", String.class);
        Method encode = json.getMethod("z", type);
        byte[] prefix = "PAY_LOAD_1".getBytes(StandardCharsets.US_ASCII);
        byte[] frame = Base64.getDecoder().decode(pcReply);
        if (frame.length <= 14 || !Arrays.equals(prefix, Arrays.copyOf(frame, 10))
                || !Integer.valueOf(frame.length - 14).equals(sizes.getMethod("b", byte[].class)
                    .invoke(null, (Object) Arrays.copyOfRange(frame, 10, 14))))
            throw new AssertionError("PC reply framing");
        Object pc = parse.invoke(null, new String(frame, 14, frame.length - 14, StandardCharsets.UTF_8));
        // m2.w0 checks data byte 3 and q0 correlates the PC ID and service.
        // Channel m is transient in this version and is not read from JSON.
        if (!Arrays.equals((byte[]) type.getMethod("a").invoke(pc), new byte[]{3})
                || !Long.valueOf(87654321L).equals(type.getMethod("p").invoke(pc))
                || !Integer.valueOf(1).equals(type.getMethod("v").invoke(pc))
                || !VivoPair.ID.equals(type.getMethod("u").invoke(pc))
                || !SHARE.equals(type.getMethod("s").invoke(pc))
                || !"anDrop".equals(type.getMethod("n").invoke(pc))
                || !Integer.valueOf(0).equals(type.getMethod("m").invoke(pc)))
            throw new AssertionError("PC reply fields");

        JSONArray requests = new JSONArray();
        for (int port : new int[]{0, 8080, 8081, 8084, 8085}) {
            // m2.j0 with synthetic metadata. Zero denotes an omitted port.
            JSONObject extra = new JSONObject().put("deviceType", 0).put("ipArr", new JSONArray());
            // X300 Pro passes a LAN address to ConnBase. The receiver must
            // continue using the actual, selected sender, never this hint.
            if (x300) extra.put("ipAddress", "192.0.2.8");
            if (port != 0) extra.put("port", Integer.toString(port));
            Object item = type.getMethod("e", byte[].class).invoke(null, (Object) new byte[]{0});
            type.getMethod("I", String.class).invoke(item, SHARE);
            type.getMethod("K", String.class).invoke(item, VivoPair.ID);
            type.getMethod("D", String.class).invoke(item, extra.toString());
            type.getMethod("C", String.class).invoke(item, "送信テスト");
            type.getMethod("E", long.class).invoke(item, 87654321L);
            type.getMethod("B", int.class).invoke(item, 1);
            // b7.c copies and substitutes the sender ID immediately before encoding.
            Object copy = type.getMethod("d", type).invoke(null, item);
            type.getMethod("K", String.class).invoke(copy, PHONE);
            type.getMethod("F", boolean.class).invoke(copy, type.getMethod("x").invoke(item));
            byte[] body = ((String) encode.invoke(null, copy)).getBytes(StandardCharsets.UTF_8);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            out.write(prefix);
            out.write((byte[]) sizes.getMethod("d", int.class).invoke(null, body.length));
            out.write(body);
            requests.put(Base64.getEncoder().encodeToString(out.toByteArray()));
        }
        try (var out = context.openFileOutput("vivo-openings.json", Context.MODE_PRIVATE)) {
            out.write(requests.toString().getBytes(StandardCharsets.US_ASCII));
        }
    }

    static String check(Context context, String fixture, boolean x300) throws Exception {
        if (fixture == null || fixture.length() > 8192) throw new IllegalArgumentException();
        JSONArray frames = new JSONArray(new String(Base64.getUrlDecoder().decode(fixture),
                StandardCharsets.UTF_8));
        if (frames.length() != 5) throw new AssertionError();
        ClassLoader conn = x300 ? RomDiscovery.x300(context) : VivoPair.connLoader(context);
        Class<?> search = VivoPair.checked(conn, ROOT + (x300 ? "e7.b" : "l7.b"));
        Class<?> reply = VivoPair.checked(conn, "com.vivo.connbase.wlan.ssdp.SSDPResponseMsg");
        Method parser = VivoPair.checked(conn, ROOT + (x300 ? "w4.h" : "t4.h")).getMethod("h0", String.class, Class.class);
        String services = VivoPair.SUITE + "--" + SHARE;
        Object shortForm = query(parser, search, frames.getString(0));
        if (!VivoPair.ID.equals(search.getMethod("b").invoke(shortForm))
                || !services.equals(search.getMethod("d").invoke(shortForm))
                || !frames.getString(0).equals(search.getMethod("a").invoke(shortForm)))
            throw new AssertionError("query round trip");
        String control;
        try {
            Object longForm = query(parser, search, frames.getString(1));
            if (services.equals(search.getMethod("d").invoke(longForm)))
                throw new AssertionError("unexpected service match");
            control = "unmatched";
        } catch (InvocationTargetException error) {
            if (!"com.google.gson.JsonSyntaxException".equals(error.getCause().getClass().getName()))
                throw error;
            control = "syntax";
        }
        String pc = response(parser, reply, frames.getString(2), "anDrop", SHARE, "", 10191);
        String scan = response(parser, reply, frames.getString(3), "anDrop", ONLY_SCAN, "exposed", 0);
        openings(context, conn, frames.getString(4), x300);
        if (x300) {
            VivoFirstContact.check(conn, RomDiscovery.pc(context), pc, scan);
            VivoShareCandidate.check(RomDiscovery.share(context), pc);
            Object request = search.getConstructor().newInstance();
            search.getMethod("e", String.class).invoke(request, PHONE);
            search.getMethod("g", String.class).invoke(request, SHARE);
            String packet = (String)search.getMethod("a").invoke(request);
            try (var out = context.openFileOutput("x300-query", Context.MODE_PRIVATE)) {
                out.write(Base64.getEncoder().encode(packet.getBytes(StandardCharsets.US_ASCII)));
            }
        }
        VivoPair.discovery(context, conn);
        return (x300 ? "vivo_cn_notice_cache_" : "vivo_queries_pc_scan_") + control;
    }
}
