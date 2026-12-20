// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import org.json.JSONObject;

/** X300 Pro, ConnBase 3111. Decode one synthetic frame, without service dispatch. */
final class WlanRequest {
    private static final String ROOT = "com.vivo.handoff.core.";
    private static final byte[] HEADER = "PAY_LOAD_1".getBytes(StandardCharsets.US_ASCII);

    private static Class<?> original(ClassLoader conn, String name) throws Exception {
        Class<?> type = conn.loadClass(name);
        if (type.getClassLoader() != conn) throw new AssertionError("unexpected fixture class");
        return type;
    }

    static boolean matches(ClassLoader conn, String fixture, String peer, String service) throws Exception {
        if (fixture == null || fixture.length() > 4096) throw new IllegalArgumentException();
        byte[] frame = Base64.getUrlDecoder().decode(fixture);
        // Supply the framing normally handled by the socket reader. Read the
        // size and the message body with the phone's own codecs.
        if (frame.length <= 14 || !Arrays.equals(HEADER, Arrays.copyOf(frame, HEADER.length)))
            return false;
        Class<?> sizes = original(conn, ROOT + "w4.c");
        int length = (int) sizes.getMethod("b", byte[].class)
                .invoke(null, (Object) Arrays.copyOfRange(frame, 10, 14));
        if (length != frame.length - 14) return false;
        String json = new String(frame, 14, length, StandardCharsets.UTF_8);
        Class<?> codec = original(conn, ROOT + "w4.h");
        Class<?> type = original(conn, ROOT + "s6.c");
        Object request = codec.getMethod("j0", String.class).invoke(null, json);
        if (!type.isInstance(request)) throw new AssertionError("payload");
        String id = (String) type.getMethod("s").invoke(request);
        Class<?> classifier = original(conn, "com.vivo.connbase.PCDiscoveryManager");
        Object manager = classifier.getMethod("get").invoke(null);
        boolean suite = (boolean) classifier.getMethod("isPcSuiteConnect", String.class).invoke(manager, id);
        // The host separately checks the Mac's numeric channel=0. On this
        // ROM m() returns a transient field, not the JSON channel value.
        // Header, sender correlation and manual-only metadata are fixture
        // assertions. They do not stand in for any on-device trust decision.
        return suite && service.equals(id)
                && Arrays.equals((byte[]) type.getMethod("a").invoke(request), new byte[]{0})
                && Long.valueOf(87654321L).equals(type.getMethod("p").invoke(request))
                && Integer.valueOf(1).equals(type.getMethod("v").invoke(request))
                && peer.equals(type.getMethod("u").invoke(request))
                && "anDrop".equals(type.getMethod("n").invoke(request))
                && "".equals(type.getMethod("q").invoke(request))
                && "".equals(type.getMethod("l").invoke(request))
                && new JSONObject((String) type.getMethod("o").invoke(request)).length() == 0;
    }
}
