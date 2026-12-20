// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import dalvik.system.InMemoryDexClassLoader;
import java.nio.ByteBuffer;
import java.security.MessageDigest;

final class FormatFixture {
    // Only a pinned DEX in the private AVD. No native libraries, installed
    // system component or vendor application context are required by the parser.
    static ClassLoader load(Context context, int size, String expected) throws Exception {
        return load(context, "connect.bin", size, expected);
    }

    static ClassLoader load(Context context, String asset, int size, String expected) throws Exception {
        return new InMemoryDexClassLoader(ByteBuffer.wrap(read(context, asset, size, expected)),
                context.getClassLoader());
    }

    static byte[] read(Context context, String asset, int size, String expected) throws Exception {
        byte[] bytes = new byte[size];
        try (var file = new java.io.DataInputStream(context.getAssets().open(asset))) {
            file.readFully(bytes);
            if (file.read() != -1) throw new SecurityException();
        }
        byte[] hash = MessageDigest.getInstance("SHA-256").digest(bytes);
        StringBuilder hex = new StringBuilder();
        for (byte b : hash) hex.append(String.format("%02x", b & 255));
        if (!expected.contentEquals(hex))
            throw new SecurityException();
        return bytes;
    }
}
