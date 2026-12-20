// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.app.Instrumentation;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Handler;
import android.provider.MediaStore;
import java.io.File;
import java.lang.reflect.Field;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.zip.CRC32;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import org.json.JSONArray;
import org.json.JSONObject;

/** Offline VivoShare 5.0.60000.1 PC ZIP fixture. Only the guest's own synthetic files are read. */
final class X300Archive {
    private static final String STREAM = "com.vivo.share.transfer.chunkedstream.";
    private static final String ZIP = "x300.zip";
    private static final byte[] MEDIA = "anDropFixture".getBytes(StandardCharsets.US_ASCII);
    private static final String BEAN = "com.vivo.share.transfer.bean.";
    private static final String WS = "com.vivo.share.transfer.websocket.";

    // Only the source files and device values are synthetic. The channel
    // records the phone's text frames without opening a socket in the guest.
    private static JSONArray control(ClassLoader loader, Object data) throws Exception {
        JSONArray frames = new JSONArray();
        Class<?> ctx = VivoPair.checked(loader, "io.netty.channel.ChannelHandlerContext");
        Class<?> base = VivoPair.checked(loader, WS + "BaseWebSocket");
        Class<?> server = VivoPair.checked(loader, WS + "WebSocketServer");
        Object socket = server.getMethod("fromChannel", ctx).invoke(null, VivoPc.channel(loader, frames));
        Class<?> version = VivoPair.checked(loader, BEAN + "VersionNegotiation");
        Object hello = version.getConstructor().newInstance();
        Field supported = base.getDeclaredField("SUPPORT_VERSIONS");
        supported.setAccessible(true);
        version.getField("supportedVersions").set(hello, Arrays.asList((Integer[])supported.get(null)));
        var action = base.getMethod("sendAction", String.class, Object.class,
                VivoPair.checked(loader, WS + "ActionListener"));
        Field field = base.getDeclaredField("MAIN_HANDLER");
        field.setAccessible(true);
        Handler handler = (Handler)field.get(socket);
        try {
            action.invoke(socket, "versionNegotiation", hello, null);
            action.invoke(socket, "sendRequest", data, null);
        } finally {
            handler.removeCallbacksAndMessages(null);
        }
        if (frames.length() != 2) throw new AssertionError();
        return frames;
    }

    static String offer(Context context) throws Exception {
        ClassLoader loader = RomDiscovery.share(context);
        JSONObject report = new JSONObject(check(context, loader));
        JSONArray files = report.getJSONArray("files");
        Class<?> task = VivoPair.checked(loader, BEAN + "TaskInfo");
        Class<?> item = VivoPair.checked(loader, BEAN + "TaskInfo$FileItem");
        Object data = task.getMethod("createEmptyTask").invoke(null);
        ArrayList<Object> items = new ArrayList<>();
        long total = 0;
        for (int i = 0; i < files.length(); i++) {
            JSONObject file = files.getJSONObject(i);
            Object entry = item.getConstructor().newInstance();
            item.getField("name").set(entry, file.getString("name"));
            item.getField("size").setLong(entry, file.getLong("size"));
            item.getField("mimeType").set(entry, i == 0 ? "application/octet-stream" : "text/plain");
            items.add(entry);
            total += file.getLong("size");
        }
        task.getField("files").set(data, items);
        task.getField("fileCount").setInt(data, files.length());
        task.getField("totalSize").setLong(data, total);
        task.getField("fileName").set(data, files.getJSONObject(0).getString("name"));
        task.getField("mimeType").set(data, "*/*");
        task.getField("senderId").set(data, "abcdef123456");
        task.getField("senderName").set(data, "Lab");
        report.put("frames", control(loader, data));
        report.put("task", task.getField("id").get(data));
        try (var out = context.openFileOutput("x300.json", Context.MODE_PRIVATE)) {
            out.write(report.toString().getBytes(StandardCharsets.UTF_8));
        }
        return "x300_archive";
    }

    static String status(Context context, String fixture) throws Exception {
        ClassLoader loader = RomDiscovery.share(context);
        Class<?> status = VivoPair.checked(loader, BEAN + "Status");
        Class<?> gson = VivoPair.checked(loader, "com.google.gson.Gson");
        var parse = gson.getMethod("fromJson", String.class, Class.class);
        Object codec = gson.getConstructor().newInstance();
        JSONArray replies = new JSONArray(new String(Base64.getUrlDecoder().decode(fixture), StandardCharsets.UTF_8));
        byte[] saved = Files.readAllBytes(context.getFileStreamPath("x300.json").toPath());
        JSONObject report = new JSONObject(new String(saved, StandardCharsets.UTF_8));
        String id = report.getString("task");
        if (replies.length() != 3) throw new AssertionError();
        for (int i = 0; i < 3; i++) {
            Object reply = parse.invoke(codec, replies.getJSONObject(i).toString(), status);
            if (status.getField("type").getInt(reply) != 3 - i
                    || !id.equals(status.getField("taskId").get(reply))
                    || (i == 0 && !"user refuse".equals(status.getField("reason").get(reply))))
                throw new AssertionError();
        }
        return "x300_status";
    }

    static String check(Context context, ClassLoader loader) throws Exception {
        Context app = context.getApplicationContext();
        app.deleteFile(ZIP);
        File root = app.getExternalFilesDir(null);
        if (root == null) root = app.getFilesDir();
        var dir = Files.createTempDirectory(root.toPath(), "x300-");
        var normal = dir.resolve("送信.bin");
        // Span the writer's 409600-byte read buffer and force multiple Netty chunks.
        byte[] data = new byte[409613];
        for (int i = 0; i < data.length; i++) data[i] = (byte)i;
        try {
            Files.write(normal, data);
            return exercise(app, loader, normal.toFile(), data).toString();
        } finally {
            Files.deleteIfExists(normal);
            Files.deleteIfExists(dir);
        }
    }

    private static JSONObject exercise(Context app, ClassLoader loader, File file, byte[] data)
            throws Exception {
        var resolver = app.getContentResolver();
        Uri row = null;
        Field holder = null;
        String stage = "context";
        String mediaError;
        try {
            // ChunkedFile obtains a resolver through App.I(). Attach the fixture's
            // context only, without calling onCreate or starting vendor services.
            Field slot = loader.loadClass("com.vivo.share.App$k").getDeclaredField("a");
            slot.setAccessible(true);
            if (slot.get(null) != null) throw new IllegalStateException();
            slot.set(null, Instrumentation.newApplication(loader.loadClass("com.vivo.share.App"), app));
            holder = slot;
            stage = "store";
            var values = new ContentValues();
            values.put(MediaStore.MediaColumns.DISPLAY_NAME, "anDrop媒体.txt");
            values.put(MediaStore.MediaColumns.MIME_TYPE, "text/plain");
            values.put(MediaStore.MediaColumns.IS_PENDING, 1);
            row = resolver.insert(MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values);
            if (row == null || !row.toString().matches("content://media/external(_primary)?/downloads/[1-9][0-9]*"))
                throw new IllegalStateException();
            try (var out = resolver.openOutputStream(row)) { out.write(MEDIA); }
            values.clear();
            values.put(MediaStore.MediaColumns.IS_PENDING, 0);
            if (resolver.update(row, values, null, null) != 1) throw new IllegalStateException();
            String display;
            try (var cursor = resolver.query(row, new String[]{"_display_name", "_size"}, null, null, null)) {
                if (cursor == null || !cursor.moveToFirst() || cursor.getLong(1) != MEDIA.length)
                    throw new IllegalStateException();
                display = cursor.getString(0);
            }
            stage = "archive";
            write(app, loader, file, row);
            stage = "verify";
            return verify(app, file, data, row, display);
        } catch (Exception | LinkageError | AssertionError failure) {
            Throwable cause = failure;
            while (cause.getCause() != null && cause.getCause() != cause) cause = cause.getCause();
            mediaError = stage + "_" + cause.getClass().getSimpleName();
        } finally {
            try {
                if (holder != null) holder.set(null, null);
            } finally {
                if (row != null && resolver.delete(row, null, null) != 1) throw new IllegalStateException();
            }
        }
        // Keep the ordinary-file result independently observable on guests lacking MediaStore.
        write(app, loader, file, null);
        return verify(app, file, data, null, null).put("mediaError", mediaError);
    }

    private static void write(Context app, ClassLoader loader, File file, Uri row) throws Exception {
        var queue = new ConcurrentLinkedQueue<String>();
        queue.add(file.getAbsolutePath());
        if (row != null) queue.add(row.toString());
        Class<?> ctx = loader.loadClass("io.netty.channel.ChannelHandlerContext");
        Object allocator = loader.loadClass("io.netty.buffer.UnpooledByteBufAllocator")
                .getConstructor(boolean.class).newInstance(false);
        Object channel = Proxy.newProxyInstance(loader, new Class<?>[]{ctx}, (obj, method, args) -> {
            if (method.getName().equals("alloc")) return allocator;
            throw new AssertionError();
        });
        Class<?> writer = loader.loadClass(STREAM + "ChunkedCompressFilesPC");
        Class<?> buf = loader.loadClass("io.netty.buffer.ByteBuf");
        var read = writer.getMethod("readChunk", ctx);
        var end = writer.getMethod("isEndOfInput");
        var close = writer.getMethod("close");
        var size = buf.getMethod("readableBytes");
        var copy = buf.getMethod("readBytes", byte[].class);
        var release = buf.getMethod("release");
        // The phone sets isPcTime when the download request has vtime=true.
        Object stream = writer.getConstructor(loader.loadClass(STREAM + "ChunkHandler$Progress"),
                ConcurrentLinkedQueue.class, boolean.class).newInstance(null, queue, true);
        int total = 0;
        try (var out = app.openFileOutput(ZIP, Context.MODE_PRIVATE)) {
            while (!(boolean)end.invoke(stream)) {
                Object chunk = read.invoke(stream, channel);
                try {
                    int n = (int)size.invoke(chunk);
                    if (n <= 0 || n > (1 << 20) - total) throw new AssertionError();
                    byte[] bytes = new byte[n];
                    copy.invoke(chunk, bytes);
                    out.write(bytes);
                    total += n;
                } finally { release.invoke(chunk); }
            }
        } finally { close.invoke(stream); }
    }

    private static JSONObject verify(Context app, File file, byte[] data, Uri row, String display)
            throws Exception {
        File archive = app.getFileStreamPath(ZIP);
        var files = new JSONArray();
        try (var zip = new ZipFile(archive)) {
            var entries = zip.entries();
            files.put(entry(zip, entries.nextElement(), file.getAbsolutePath().substring(1), file.getName(), data));
            if (row != null)
                files.put(entry(zip, entries.nextElement(), Uri.decode(row.toString()) + "/" + display, display, MEDIA));
            if (entries.hasMoreElements()) throw new AssertionError();
        }
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(archive.toPath()));
        return new JSONObject().put("bytes", archive.length())
                .put("sha256", Base64.getEncoder().encodeToString(digest))
                .put("mediaUri", row != null).put("files", files);
    }

    private static JSONObject entry(ZipFile zip, ZipEntry item, String label, String name, byte[] expected)
            throws Exception {
        var crc = new CRC32();
        crc.update(expected);
        if (!label.equals(item.getName()) || item.getMethod() != ZipEntry.STORED
                || item.getSize() != expected.length || item.getCrc() != crc.getValue())
            throw new AssertionError();
        try (var in = zip.getInputStream(item)) {
            if (!Arrays.equals(in.readNBytes(expected.length + 1), expected)) throw new AssertionError();
        }
        return new JSONObject().put("name", name).put("size", expected.length);
    }
}
