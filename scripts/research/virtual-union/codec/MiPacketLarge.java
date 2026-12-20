// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.Base64;

/** Reuse the host's 100 MiB vector, never a user-selected path or data. */
final class MiPacketLarge {
    static final int SIZE = 100 << 20, STOP = 32 << 20, BLOCK = 64 << 10;
    static final String HASH = "06cbdec499146797c3f68760a97e87a1db7f53057cc34ffdbf6706c1a1ede1c3";
    static final String SEED_HASH = "5a37fd418511612c6b5044c96157e50cbd7ea9bf4add2aa4aaefe984feaae8a8";
    static final String NAME = "anDropFixture.bin";

    private static void verify(byte[] digest, String expected) {
        for (int i = 0; i < digest.length; i++)
            if ((digest[i] & 255) != Integer.parseInt(expected.substring(i * 2, i * 2 + 2), 16))
                throw new AssertionError();
    }

    private static void generate(Context ctx) throws Exception {
        byte[] block;
        try (var seed = ctx.openFileInput("mi-packet-seed")) {
            block = Base64.getDecoder().decode(seed.readNBytes(87385));
        }
        if (block.length != BLOCK) throw new AssertionError();
        verify(MessageDigest.getInstance("SHA-256").digest(block), SEED_HASH);
        ByteBuffer index = ByteBuffer.wrap(block);
        try (var out = ctx.openFileOutput("mi-packet-source", Context.MODE_PRIVATE)) {
            for (long offset = 0; offset < SIZE; offset += BLOCK) {
                index.putLong(0, offset);
                out.write(block);
            }
        }
    }

    private static void copy(InputStream in, OutputStream out, int size) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        byte[] buffer = new byte[BLOCK];
        for (int count = 0; count < size;) {
            int n = in.read(buffer, 0, Math.min(BLOCK, size - count));
            if (n <= 0) throw new AssertionError();
            if (out != null) out.write(buffer, 0, n);
            digest.update(buffer, 0, n);
            count += n;
        }
        if (size == SIZE) {
            if (in.read() != -1) throw new AssertionError();
            verify(digest.digest(), HASH);
        }
    }

    static String check(Context ctx, MiPacket sdk) throws Exception {
        File saved = ctx.getFileStreamPath(NAME);
        if (saved.exists()) throw new AssertionError();
        boolean done = false;
        try {
            generate(ctx);
            String first = "00000000-0000-4000-8000-000000000004";
            String retry = "00000000-0000-4000-8000-000000000006";
            try (var src = ctx.openFileInput("mi-packet-source")) {
                Object item = sdk.fromStream(src, NAME, first);
                try (var in = sdk.read(item); var out = new FileOutputStream(saved)) {
                    copy(in, out, STOP);
                    sdk.discard(item);
                }
            }
            if (saved.length() != STOP) throw new AssertionError();
            Files.delete(saved.toPath());
            try (var src = ctx.openFileInput("mi-packet-source");
                 var in = sdk.read(sdk.fromStream(src, NAME, retry));
                 var out = new FileOutputStream(saved)) {
                copy(in, out, SIZE);
                out.getFD().sync();
            }
            if (saved.length() != SIZE) throw new AssertionError();
            Object file = sdk.fromFile(saved, retry);
            try (var in = sdk.read(file)) {
                copy(in, null, SIZE);
            }
            sdk.discard(file);
            done = true;
            return "mi_packet_32_discard_100_retry_reread";
        } finally {
            Files.deleteIfExists(ctx.getFileStreamPath("mi-packet-source").toPath());
            Files.deleteIfExists(ctx.getFileStreamPath("mi-packet-seed").toPath());
            if (!done) Files.deleteIfExists(saved.toPath());
        }
    }
}
