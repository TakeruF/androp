// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.content.Intent;
import android.util.Base64;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/** Only fixed synthetic values in the offline guest. No GATT, sessions or files from a user. */
final class HonorChannel {
    private static final String INFO = "com.hihonor.nearbysdk.DTCP.fileinfo.";

    private static String encode(byte[] data) {
        return Base64.encodeToString(data, Base64.NO_WRAP);
    }

    private static JSONArray frames(ClassLoader cl) throws Exception {
        Class<?> codec = cl.loadClass("yj");
        Class<?> holder = cl.loadClass("b43");
        if (codec.getClassLoader() != cl || holder.getClassLoader() != cl) throw new AssertionError();
        var tlv = codec.getMethod("k", int.class, byte[].class);
        var pack = codec.getMethod("j", Integer.class, Integer.class, byte[].class, byte[].class);
        var unpack = codec.getMethod("m", byte[].class, holder, byte[].class);
        JSONArray results = new JSONArray();
        for (int[] test : new int[][]{{0,5,1},{1,127,127},{128,128,128},{16384,241,257},{2097152,1,16384}}) {
            byte[] value = new byte[test[2]];
            for (int i = 0; i < value.length; ++i) value[i] = (byte)(i + 2);
            byte[] data = (byte[])tlv.invoke(null, test[1], value);
            byte[] wire = (byte[])pack.invoke(null, test[0], 0, data, null);
            Object out = holder.getConstructor().newInstance();
            if ((int)unpack.invoke(null, wire, out, null) != wire.length
                    || (int)holder.getMethod("b").invoke(out) != test[0]
                    || !Arrays.equals((byte[])holder.getMethod("a").invoke(out), data))
                throw new AssertionError();
            results.put(encode(wire));
        }
        return results;
    }

    // Fixed identities for the in-memory AVD link. Never send the APK's
    // generated summary or a real device's data to the other endpoint.
    static void opening(ClassLoader cl, Intent reply) throws Exception {
        Class<?> codec = cl.loadClass("yj");
        var field = codec.getMethod("k", int.class, byte[].class);
        var pack = codec.getMethod("j", Integer.class, Integer.class, byte[].class, byte[].class);
        for (int offset = 0; offset < 2; offset++) {
            ByteArrayOutputStream body = new ByteArrayOutputStream();
            body.write((byte[])field.invoke(null, 1+offset, new byte[]{4}));
            body.write((byte[])field.invoke(null, 3+offset,
                    (offset == 0 ? "010203040506" : "0A0B0C0D0E0F").getBytes(StandardCharsets.US_ASCII)));
            body.write((byte[])field.invoke(null, 5+offset, new byte[]{2}));
            byte[] wire = (byte[])pack.invoke(null, 0, 0, body.toByteArray(), null);
            reply.putExtra(offset == 0 ? "write" : "expect", wire);
        }
    }

    static void addTestVectors(ClassLoader cl, Intent reply, boolean negotiate) throws Exception {
        JSONArray all = frames(cl);
        reply.putExtra("write", Base64.decode(all.getString(negotiate ? 4 : 1), Base64.NO_WRAP));
        reply.putExtra("expect", Base64.decode(all.getString(negotiate ? 3 : 2), Base64.NO_WRAP));
    }

    private static byte[] preview(ClassLoader cl) throws Exception {
        String name = "anDropFixture.txt";
        String mime = "text/plain";
        Class<?> preview = cl.loadClass(INFO + "FilePreviewInfo");
        Class<?> item = cl.loadClass(INFO + "FileShareInfo$FileShareInfoItem");
        Class<?> share = cl.loadClass(INFO + "FileShareInfo");
        Object info = preview.getConstructor(String.class, String.class, String.class, long.class,
                int.class, String.class, String.class).newInstance("Lab", mime, name, 13L, 1, "", "");
        Object entry = item.getConstructor().newInstance();
        item.getMethod("setFileNameStr", String.class).invoke(entry, name);
        item.getMethod("setFileSize", long.class).invoke(entry, 13L);
        item.getMethod("setMimeType", String.class).invoke(entry, mime);
        Object offer = share.getConstructor(List.class, cl.loadClass(INFO + "BasePreviewInfo"))
                .newInstance(Collections.singletonList(entry), info);
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        try (DataOutputStream output = new DataOutputStream(bytes)) {
            output.writeLong(13L);
            output.writeInt(6);
            share.getMethod("writeToDTCPStream", DataOutputStream.class, int.class)
                    .invoke(offer, output, 700);
        }
        return bytes.toByteArray();
    }

    static String readOffer(ClassLoader cl, String encoded) throws Exception {
        if (encoded == null || encoded.length() != 208) throw new IllegalArgumentException();
        byte[] data = Base64.decode(encoded, Base64.NO_WRAP);
        StringBuilder hash = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(data))
            hash.append(String.format("%02x", b & 255));
        if (!"fbbf2c84117370f5becadb85a3eaa1eaddb4f06fd6f467ab0418628765655a35".contentEquals(hash))
            throw new IllegalArgumentException();
        Class<?> share = cl.loadClass(INFO + "FileShareInfo");
        Object input = share.getConstructor().newInstance();
        try (DataInputStream in = new DataInputStream(new ByteArrayInputStream(data))) {
            if (in.readLong() != 13L || in.readInt() != 6) throw new AssertionError();
            share.getMethod("readFromDTCPStream", DataInputStream.class, int.class).invoke(input, in, 700);
            if (in.read() != -1) throw new AssertionError();
        }
        List<?> files = (List<?>)share.getMethod("getFileItemList").invoke(input);
        if (files.size() != 1 || (long)share.getMethod("getFileSize").invoke(input) != 13L)
            throw new AssertionError();
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        try (DataOutputStream out = new DataOutputStream(bytes)) {
            share.getMethod("writeToDTCPStream", DataOutputStream.class, int.class).invoke(input, out, 700);
        }
        if (!Arrays.equals(data, 12, data.length, bytes.toByteArray(), 0, bytes.size()))
            throw new AssertionError();
        return "honor_156_roundtrip";
    }

    static String check(Context context, ClassLoader cl) throws Exception {
        JSONObject result = new JSONObject().put("frames", frames(cl));
        result.put("preview", encode(preview(cl)));
        result.put("formats", new HonorFormats(cl).check());
        try (var out = context.openFileOutput("honor.json", Context.MODE_PRIVATE)) {
            out.write(result.toString().getBytes(StandardCharsets.US_ASCII));
        }
        return "honor_channel_fixture";
    }
}
