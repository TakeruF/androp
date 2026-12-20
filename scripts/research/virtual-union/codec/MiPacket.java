// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.app.Activity;
import android.content.Context;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;
import static local.androp.codec.MiFileSend.*;

/** Pinned MiShare SDK, outbound Packet objects only. No channel or account.
 * All input is a fixed fixture and all output stays in the disposable app. */
final class MiPacket {
    private final Class<?> api;

    private MiPacket(ClassLoader apk) throws Exception {
        api = apk.loadClass("com.xiaomi.continuity.channel.Packet");
    }

    private static void require(boolean condition) {
        if (!condition) throw new AssertionError();
    }

    private void check(Object item, int type, long size) throws Exception {
        require(item != null && (int)api.getMethod("getPacketType").invoke(item) == type);
        require((long)api.getMethod("getContentLength").invoke(item) == size);
        require(!(boolean)api.getMethod("isReceived").invoke(item));
        require(!(boolean)api.getMethod("isDiscarded").invoke(item));
    }

    byte[] control(byte[] bytes) throws Exception {
        require(bytes.length > 0 && bytes.length <= 8192);
        Object item = api.getMethod("fromBytes", byte[].class).invoke(null, (Object)bytes);
        check(item, 1, bytes.length);
        byte[] output = (byte[])api.getMethod("asBytes").invoke(item);
        require(Arrays.equals(output, bytes));
        return output;
    }

    Object fromStream(InputStream source, String name, String id) throws Exception {
        Object item = api.getMethod("fromFileStream", InputStream.class, String.class, String.class)
                .invoke(null, source, name, id);
        return filePacket(item, name, id, -1L);
    }

    Object fromFile(File file, String id) throws Exception {
        Object item = api.getMethod("fromFile", File.class, String.class).invoke(null, file, id);
        return filePacket(item, file.getName(), id, file.length());
    }

    private Object filePacket(Object item, String name, String id, long size) throws Exception {
        check(item, 2, size);
        require(name.equals(api.getMethod("getFilename").invoke(item)));
        require(id.equals(api.getMethod("getTag").invoke(item)));
        return item;
    }

    InputStream read(Object item) throws Exception {
        return (InputStream)api.getMethod("asInputStream").invoke(item);
    }

    void discard(Object item) throws Exception {
        api.getMethod("discard").invoke(item);
        require((boolean)api.getMethod("isDiscarded").invoke(item));
        require(!(boolean)api.getMethod("isReceived").invoke(item));
    }

    byte[] stream(int i, byte[] bytes) throws Exception {
        try (var source = new ByteArrayInputStream(bytes);
             var in = read(fromStream(source, names[i], ids[i]))) {
            byte[] output = in.readNBytes(sizes[i] + 1);
            require(Arrays.equals(bytes, output));
            return output;
        }
    }

    byte[] reopen(Context ctx, int i) throws Exception {
        try (var in = read(fromFile(ctx.getFileStreamPath(names[i]), ids[i]))) {
            return in.readNBytes(sizes[i] + 1);
        }
    }

    // The send-side SDK permits stream readback. Observe the separate
    // receive-side APIs for a bounded interval, without simulating a receiver.
    private String boundary(Context ctx) throws Exception {
        byte[] data = "送信テスト".getBytes(StandardCharsets.UTF_8);
        File saved = ctx.getFileStreamPath("mi-packet-saved");
        require(!saved.exists());
        var direct = fromStream(new ByteArrayInputStream(data), names[0], ids[0]);
        var output = fromStream(new ByteArrayInputStream(data), names[0], ids[0]);
        try {
            var bytes = new ByteArrayOutputStream();
            api.getMethod("asFile", File.class).invoke(direct, saved);
            api.getMethod("asOutput", OutputStream.class).invoke(output, bytes);
            Thread.sleep(1000);
            require(!saved.exists() && bytes.size() == 0);
            discard(direct);
            discard(output);
            return "mi_packet_sender_no_output_1s_discarded";
        } finally {
            Files.deleteIfExists(saved.toPath());
        }
    }

    static String check(Activity ctx, ClassLoader apk) throws Exception {
        var packets = new MiPacket(apk);
        String phase = ctx.getIntent().getStringExtra("phase");
        if ("receive".equals(phase)) return MiReceive.check(ctx, apk, packets);
        if ("large".equals(phase)) return MiPacketLarge.check(ctx, packets);
        if ("boundary".equals(phase)) return packets.boundary(ctx);
        if (phase != null && phase.startsWith("batch_"))
            return MiBatch.run(ctx, ctx.getIntent(), apk, phase, packets);
        return "mi_packet_invalid";
    }
}
