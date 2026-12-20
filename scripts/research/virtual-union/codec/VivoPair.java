// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import dalvik.system.InMemoryDexClassLoader;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Objects;
import org.json.JSONArray;
import org.json.JSONObject;

/** Synthetic discovery and ScanInfo. No connection service, Intent or user account. */
final class VivoPair {
    static final String SUITE = "com.vivo.pcsuite.SERVICE";
    private static final String SHARE = "com.vivo.share.CONNECT_PC";
    static final String ID = "02aabbccddee";
    private static final String GSON = "com.google.gson.Gson";
    private static final String FIXTURE = "anDrop offline SRP fixture v1";

    static Class<?> checked(ClassLoader loader, String name) throws Exception {
        Class<?> type = loader.loadClass(name);
        if (type.getClassLoader() != loader) throw new SecurityException();
        return type;
    }

    static void discovery(Context context, ClassLoader conn) throws Exception {
        Class<?> type = checked(conn, "com.vivo.connbase.wlan.ssdp.SSDPResponseMsg");
        JSONArray replies = new JSONArray();
        for (String kind : new String[]{"mobile", "pad"}) {
            for (String services : new String[]{SUITE, SUITE + "--" + SHARE, SHARE}) {
                Object item = type.getConstructor().newInstance();
                type.getMethod("setDeviceid", String.class).invoke(item, "abc123");
                type.getMethod("setDevice_name", String.class).invoke(item, "anDrop Lab");
                type.getMethod("setDevice_type", String.class).invoke(item, kind);
                type.getMethod("setService", String.class).invoke(item, services);
                type.getMethod("setPort", int.class).invoke(item, 10179);
                type.getMethod("setVersion", int.class).invoke(item, 4);
                replies.put(type.getMethod("build").invoke(item));
            }
        }
        try (var out = context.openFileOutput("vivo-discovery.json", Context.MODE_PRIVATE)) {
            out.write(replies.toString().getBytes(StandardCharsets.UTF_8));
        }
    }

    // Separate namespaces preserve each package's Gson version and annotations.
    static ClassLoader connLoader(Context context) throws Exception {
        return new InMemoryDexClassLoader(new ByteBuffer[]{
                ByteBuffer.wrap(FormatFixture.read(context, "conn-gson.bin", 8496604,
                        "dc4af7e6c20657038dbb857f5cd59159ee86d4f37f508e60eee6cf92bca5fafb")),
                ByteBuffer.wrap(FormatFixture.read(context, "conn-scan.bin", 9639944,
                        "b18dd9601dddc4489e1ecef323fd823c5cd5701485ca21f103f93593d36a2059"))
        }, context.getClassLoader());
    }

    static ClassLoader pcLoader(Context context) throws Exception {
        return pcLoader(context, false);
    }

    static ClassLoader pcLoader(Context context, boolean tar) throws Exception {
        ByteBuffer[] code = new ByteBuffer[tar ? 3 : 2];
        code[0] = ByteBuffer.wrap(FormatFixture.read(context, "pc-gson.bin", 8504720,
                "ae089f85dd9977508e16dc3fc0eaa63fab8aef73e49fcc7dc35022dab57652d4"));
        code[1] = ByteBuffer.wrap(FormatFixture.read(context, "srp.bin", 8611788,
                "49709d025631f55de5fa49ce375f5942512f6d69447c2d1d595ee9d64fb8a2a1"));
        if (tar) code[2] = ByteBuffer.wrap(FormatFixture.read(context, "pc-tar.bin", 5265096,
                "4e792fb8477cf43ffd8a79d78fe67880b885cb05fc088cb417b46908233e1edf"));
        return new InMemoryDexClassLoader(code, context.getClassLoader());
    }

    static String scan(ClassLoader conn, ClassLoader pc, String service, String id, byte[] extra,
                       String synthetic) throws Exception {
        Class<?> builder = checked(conn, "com.vivo.handoff.core.n5.p$a");
        Class<?> info = checked(pc, "com.vivo.connect.discovery.ScanInfo");
        Object writer = checked(conn, GSON).getConstructor().newInstance();
        Object reader = checked(pc, GSON).getConstructor().newInstance();
        var serialize = writer.getClass().getMethod("toJson", Object.class);
        var parse = reader.getClass().getMethod("fromJson", String.class, Class.class);
        Object item = builder.getConstructor().newInstance();
        builder.getMethod("q", String.class).invoke(item, service);
        builder.getMethod("g", int.class).invoke(item, 4);
        builder.getMethod("e", String.class).invoke(item, id);
        builder.getMethod("d", byte[].class).invoke(item, extra);
        if (synthetic != null) builder.getMethod("r", String.class).invoke(item, synthetic);
        Object scan = builder.getMethod("a").invoke(item);
        String encoded = (String)serialize.invoke(writer, scan);
        if (new JSONObject(encoded).has("pc_token") != (synthetic != null))
            throw new AssertionError();
        Object parsed = parse.invoke(reader, encoded, info);
        String received = (String)info.getMethod("getToken").invoke(parsed);
        if (!service.equals(info.getMethod("getServiceId").invoke(parsed))
                || !id.equals(info.getMethod("getDeviceId").invoke(parsed))
                || !Integer.valueOf(4).equals(info.getMethod("getDeviceType").invoke(parsed))
                || !Arrays.equals(extra, (byte[])info.getMethod("getCustomizedData").invoke(parsed))
                || !Objects.equals(synthetic, received))
            throw new AssertionError();
        return received;
    }

    static String check(Context context) throws Exception {
        ClassLoader conn = connLoader(context);
        ClassLoader pc = pcLoader(context);
        byte[] extra = "{\"businessName\":\"pcsuiteTransfer\"}".getBytes(StandardCharsets.UTF_8);
        for (String synthetic : new String[]{null, FIXTURE})
            scan(conn, pc, SUITE, ID, extra, synthetic);
        discovery(context, conn);
        return "vivo_pair_fixture";
    }
}
