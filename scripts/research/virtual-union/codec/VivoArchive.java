// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.zip.CRC32;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** Offline, single-file fixture for the pinned PD2224 VivoShare APK. */
final class VivoArchive {
    private static final String NAME = "anDropFixture.txt";
    private static final byte[] EXPECTED = "anDropFixture".getBytes(StandardCharsets.US_ASCII);

    static byte[] roundTrip(ClassLoader cl, byte[] archive, String profile) throws Exception {
        byte[] data = new byte[EXPECTED.length];
        CRC32 crc = new CRC32();
        Class<? extends ZipInputStream> reader = cl.loadClass("k2.b").asSubclass(ZipInputStream.class);
        try (ZipInputStream in = reader.getConstructor(InputStream.class)
                .newInstance(new ByteArrayInputStream(archive))) {
            ZipEntry entry = in.getNextEntry();
            if (entry == null || !NAME.equals(entry.getName()) || entry.getSize() != data.length)
                throw new IOException("Unexpected VivoShare fixture entry");
            for (int offset = 0; offset < data.length;) {
                int n = in.read(data, offset, data.length - offset);
                if (n <= 0) throw new IOException("Incomplete VivoShare fixture");
                offset += n;
            }
            crc.update(data);
            if (in.read() != -1 || !Arrays.equals(data, EXPECTED) || crc.getValue() != entry.getCrc()
                    || in.getNextEntry() != null)
                throw new IOException("Unexpected VivoShare fixture contents");
        }
        return write(cl, profile, data, crc.getValue());
    }

    // Sender-only trial. No earlier Mac download is required.
    static byte[] create(ClassLoader cl) throws Exception {
        CRC32 crc = new CRC32();
        crc.update(EXPECTED);
        return write(cl, "vivo", EXPECTED.clone(), crc.getValue());
    }

    private static byte[] write(ClassLoader cl, String profile, byte[] data, long crc) throws Exception {
        // PD2224 e6.c supplies an absolute path or a decoded URI, plus an
        // optional lastModified timestamp for files. These are synthetic labels,
        // never dereferenced. Use the CRC branch for a non-vivo recipient.
        String label = NAME;
        if ("vivo_file".equals(profile)) label = "/storage/emulated/0/Download/" + NAME;
        if ("vivo_uri".equals(profile)) label = "content://media/external/file/42";
        Class<?> item = cl.loadClass("o2.a");
        Object entry = item.getConstructor(String.class, long.class).newInstance(label, (long) data.length);
        if ("vivo_file".equals(profile)) {
            byte[] modified = "1700000000000".getBytes(StandardCharsets.UTF_8);
            item.getMethod("c", byte[].class).invoke(entry, (Object)modified);
        }
        item.getMethod("b", long.class).invoke(entry, crc);
        Class<? extends OutputStream> writer = cl.loadClass("o2.b").asSubclass(OutputStream.class);
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        try (OutputStream out = writer.getConstructor(OutputStream.class).newInstance(bytes)) {
            writer.getMethod("z", item).invoke(out, entry);
            out.write(data, 0, data.length);
            writer.getMethod("d").invoke(out);
        }
        return bytes.toByteArray();
    }
}
