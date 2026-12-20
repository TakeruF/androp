// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import dalvik.system.InMemoryDexClassLoader;
import java.nio.ByteBuffer;

/** Local, isolated format checks. No installation or start of the OEM system services. */
final class RomDiscovery {
    // In-process test event, not a packet on the network. The two APKs
    // have separate class loaders and must agree on the serialized form.
    static String x300Notice(ClassLoader conn, String service, String id, String name,
                             String ip, byte[] extra) throws Exception {
        String root = "com.vivo.handoff.core.";
        Class<?> event = conn.loadClass(root + "m5.p");
        Class<?> builder = conn.loadClass(root + "m5.p$a");
        Class<?> codec = conn.loadClass(root + "w4.h");
        if (event.getClassLoader() != conn || builder.getClassLoader() != conn ||
            codec.getClassLoader() != conn) throw new AssertionError();
        Object item = builder.getConstructor().newInstance();
        builder.getMethod("q", String.class).invoke(item, service);
        builder.getMethod("g", int.class).invoke(item, 4);
        builder.getMethod("f", String.class).invoke(item, name);
        builder.getMethod("l", String.class).invoke(item, ip);
        builder.getMethod("e", String.class).invoke(item, id);
        builder.getMethod("n", boolean.class).invoke(item, false);
        builder.getMethod("b", String.class).invoke(item, "");
        builder.getMethod("d", byte[].class).invoke(item, (Object) extra);
        return (String) codec.getMethod("C", event).invoke(null, builder.getMethod("a").invoke(item));
    }

    static ClassLoader x300(Context context) throws Exception {
        return new InMemoryDexClassLoader(new ByteBuffer[]{
                ByteBuffer.wrap(FormatFixture.read(context, "cn3111-classes.dex.bin", 8259196,
                        "40a61c10ca080ad2ef46bbc23700cf21c77db61b3976cc80c3d0e6fa573b444e")),
                ByteBuffer.wrap(FormatFixture.read(context, "cn3111-classes2.dex.bin", 4505872,
                        "927b51fbfb1525a835a628e2cc96f4412c438e67dc8406f9775643b608d8ccac")),
                ByteBuffer.wrap(FormatFixture.read(context, "cn3111-classes3.dex.bin", 9353348,
                        "b95fa0c0db31b7c24e89834dbf90f0676004b4f118e731b3cbabeeca20faf621")),
        }, context.getClassLoader());
    }

    static ClassLoader pc(Context context) throws Exception {
        return new InMemoryDexClassLoader(new ByteBuffer[]{
                ByteBuffer.wrap(FormatFixture.read(context, "cnpc-classes.dex.bin", 8717368,
                        "7987b7d2cbad184c5621fd5cb69cb8d3662449fd447f813291706cc1dceccd0d")),
                ByteBuffer.wrap(FormatFixture.read(context, "cnpc-classes2.dex.bin", 9201320,
                        "fe18975f63e6ab47c65fb6aedf1395d323a4b5501558e41a7158a5209d1d0fa3")),
        }, context.getClassLoader());
    }

    static ClassLoader share(Context context) throws Exception {
        return new InMemoryDexClassLoader(new ByteBuffer[]{
                ByteBuffer.wrap(FormatFixture.read(context, "cnshare-classes.dex.bin", 9097100,
                        "e475c74b4fa1ac80cf15b4a039d4f543f2c4972c442936ddc95d0f590658d021")),
                ByteBuffer.wrap(FormatFixture.read(context, "cnshare-classes2.dex.bin", 5357004,
                        "a791e5aa61b07edc9e4f1af6483c6df56c349bb2295a88232767d59d7561ef63")),
                ByteBuffer.wrap(FormatFixture.read(context, "cnshare-classes3.dex.bin", 6750952,
                        "719fcf99440c1351ab2289fee1adc250753e7ec441d9d3678cf82ca65b1ca224")),
        }, context.getClassLoader());
    }

    static ClassLoader bkq16(Context context) throws Exception {
        return new InMemoryDexClassLoader(new ByteBuffer[]{
                ByteBuffer.wrap(FormatFixture.read(context, "cnbkq-classes.dex.bin", 8281448,
                        "3df828e2ce98c5ae227d07de2aee6161c5642904a62e2b41726fbea7803bb1ab")),
                ByteBuffer.wrap(FormatFixture.read(context, "cnbkq-classes2.dex.bin", 7120216,
                        "ab634f8edd315d18eba5e09be07cbe2b6097f7df80a9fbeb11b548316f4e3b57")),
        }, context.getClassLoader());
    }

    static ClassLoader fap(Context context) throws Exception {
        return new InMemoryDexClassLoader(new ByteBuffer[]{
                ByteBuffer.wrap(FormatFixture.read(context, "cnfap-classes.dex.bin", 8796360,
                        "ea4ae1a052d3887610e4785ffe392a1deff24e2e2b2583ca77c0434b4dcb044c")),
                ByteBuffer.wrap(FormatFixture.read(context, "cnfap-classes2.dex.bin", 9458116,
                        "1ef9f85234b4c1a89bd8b8c334b034f8ce0aeb9b39d872fe6b575d8a454abcd5")),
                ByteBuffer.wrap(FormatFixture.read(context, "cnfap-classes3.dex.bin", 9478860,
                        "89487ef9bc119b7edbcf427baa30a5ccdec17cc341ce86f1f27c7e918ae4a823")),
                ByteBuffer.wrap(FormatFixture.read(context, "cnfap-classes4.dex.bin", 2209604,
                        "3993fc171dab8566c359315f3ec1710721dac1c6682371ac2018a247e437e4c3")),
                ByteBuffer.wrap(FormatFixture.read(context, "cnfap-classes5.dex.bin", 2032656,
                        "6e44e281b44e973f04c1c2291d484e119bb43577c9176c873b2c6c4f0f39b54a")),
                ByteBuffer.wrap(FormatFixture.read(context, "cnfap-classes6.dex.bin", 3415840,
                        "6d7ae8bdddb4f856992f7318c255affdeafe4e278614eb83ace8b6ee5d15a163")),
        }, context.getClassLoader());
    }
}
