// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import dalvik.system.InMemoryDexClassLoader;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.InputStream;
import java.lang.reflect.Array;
import java.lang.reflect.Proxy;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import org.json.JSONObject;

/** Feed one prechecked synthetic TAR to PC Suite's own Netty handler. */
final class VivoTar {
    private static final String UPLOAD = "com.vivo.castsdk.source.httpServer.controller.upload.";
    private static final String MODEL = "com.vivo.castsdk.sdk.common.gson.";
    private static final String NETTY = "io.netty.";
    private static final String HTTP = NETTY + "handler.codec.http.";
    private static final String LARGE_NAME = "androp-large.bin";
    private static final long LARGE_SIZE = 100L << 20;
    private static final long CUT = 2L << 20;

    private static Map<String, byte[]> files(int count) {
        Map<String, byte[]> entries = new LinkedHashMap<>();
        entries.put("test.txt", "anDropFixture".getBytes(StandardCharsets.US_ASCII));
        if (count == 5) {
            entries.put("日本語.txt", "日本語の試験\n".getBytes(StandardCharsets.UTF_8));
            entries.put("中文.txt", "你好，世界\n".getBytes(StandardCharsets.UTF_8));
            entries.put("空.txt", new byte[0]);
            byte[] binary = new byte[513];
            for (int i = 0; i < 512; ++i) binary[i] = (byte)i;
            binary[512] = (byte)255;
            entries.put("block.bin", binary);
        }
        if (entries.size() != count) throw new AssertionError();
        return entries;
    }

    private static Class<?> type(ClassLoader pc, String name) throws Exception {
        return VivoPair.checked(pc, name);
    }

    private static void readArchive(ClassLoader pc, byte[] raw, Map<String, byte[]> entries)
            throws Exception {
        Class<?> reader = type(pc, "R5.d");
        Class<?> member = type(pc, "Q5.a");
        try (InputStream stream = (InputStream)reader.getConstructor(InputStream.class)
                .newInstance(new ByteArrayInputStream(raw))) {
            var next = reader.getMethod("i");
            for (var expected : entries.entrySet()) {
                Object file = next.invoke(stream);
                if (file == null || !expected.getKey().equals(member.getMethod("getName").invoke(file))
                        || !Boolean.FALSE.equals(member.getMethod("isDirectory").invoke(file))
                        || !Long.valueOf(expected.getValue().length).equals(member.getMethod("getSize").invoke(file))
                        || !Arrays.equals(expected.getValue(), stream.readNBytes(1024)))
                    throw new AssertionError();
            }
            if (next.invoke(stream) != null) throw new AssertionError();
        }
    }

    private static Object path(Context context, ClassLoader pc, File dir, Set<String> names)
            throws Exception {
        try (var stream = context.getAssets().open("vivo-output.bin")) {
            byte[] adapter = stream.readNBytes(8193);
            if (adapter.length > 8192) throw new IllegalStateException();
            ClassLoader child = new InMemoryDexClassLoader(ByteBuffer.wrap(adapter), pc);
            return type(child, "local.androp.fixture.VivoOutputPath").getConstructor(File.class, Set.class)
                    .newInstance(dir, names);
        }
    }

    private static long save(ClassLoader pc, Object path, File dir, InputStream raw, long length,
                             Map<String, Long> sizes, boolean cut) throws Exception {
        Class<?> callback = type(pc, UPLOAD + "FileManagerChunk");
        ArrayList<String> started = new ArrayList<>(), finished = new ArrayList<>();
        CountDownLatch end = new CountDownLatch(1);
        CountDownLatch delivered = new CountDownLatch(1);
        AtomicLong progress = new AtomicLong();
        boolean[] state = {false, false};
        Object sink = Proxy.newProxyInstance(pc, new Class<?>[]{callback}, (target, method, args) -> {
            switch (method.getName()) {
                case "onStart": state[0] = true; break;
                case "onEntryStart": started.add((String)args[0]); break;
                case "onEntryFinish":
                    String name = (String)args[0];
                    File output = (File)args[1];
                    if (!sizes.containsKey(name) || !output.equals(new File(dir, name))
                            || !sizes.get(name).equals(args[2]))
                        throw new IllegalStateException();
                    finished.add(name);
                    break;
                case "onEnd":
                    state[1] = Boolean.TRUE.equals(args[0]);
                    end.countDown();
                    break;
                case "onProgress":
                    if (progress.addAndGet(((Number)args[0]).longValue()) >= CUT)
                        delivered.countDown();
                    break;
                case "toString": return "fixture";
                case "hashCode": return System.identityHashCode(target);
                case "equals": return target == args[0];
                default: throw new AssertionError();
            }
            return null;
        });
        Object handler = type(pc, UPLOAD + "FileManagerHttpUploadHandler")
                .getConstructor(callback, type(pc, UPLOAD + "CacheAbsPath"), String.class)
                .newInstance(sink, path, "tar");
        Object pipeline = Array.newInstance(type(pc, NETTY + "channel.ChannelHandler"), 1);
        Array.set(pipeline, 0, handler);
        Class<?> embedded = type(pc, NETTY + "channel.embedded.EmbeddedChannel");
        Object channel = embedded.getConstructor(pipeline.getClass()).newInstance(pipeline);
        try {
            var wrap = type(pc, NETTY + "buffer.Unpooled").getMethod("wrappedBuffer", byte[].class);
            var buffer = type(pc, NETTY + "buffer.ByteBuf");
            var part = type(pc, HTTP + "DefaultHttpContent").getConstructor(buffer);
            var last = type(pc, HTTP + "DefaultLastHttpContent").getConstructor(buffer);
            var write = embedded.getMethod("writeInbound", Object[].class);
            while (length > 0) {
                int n = (int)Math.min(65536, length);
                byte[] block = raw.readNBytes(n);
                if (block.length != n) throw new IllegalArgumentException();
                length -= n;
                Object content = (!cut && length == 0 ? last : part).newInstance(wrap.invoke(null, block));
                write.invoke(channel, (Object)new Object[]{content});
            }
            if (raw.read() != -1) throw new IllegalStateException();
            if (cut) {
                // Close mid-entry. Do not send LastHttpContent or fake the callback.
                if (!delivered.await(5, TimeUnit.SECONDS)) throw new java.io.InterruptedIOException();
                embedded.getMethod("close").invoke(channel);
            }
            if (!end.await(5, TimeUnit.SECONDS)) throw new java.util.concurrent.TimeoutException();
            if (!state[0] || state[1] == cut) throw new IllegalStateException();
            if (!started.equals(new ArrayList<>(sizes.keySet()))
                    || (cut ? !finished.isEmpty() : !finished.equals(started))) throw new AssertionError();
            return progress.get();
        } finally {
            embedded.getMethod("finishAndReleaseAll").invoke(channel);
        }
    }

    /** Use PC Suite's response writer after the saved data has been checked. */
    private static JSONObject receipt(ClassLoader pc, Object task) throws Exception {
        Object rely = type(pc, MODEL + "Rely").getConstructor(int.class, String.class, Object.class)
                .newInstance(0, "success", task);
        Object pipeline = Array.newInstance(type(pc, NETTY + "channel.ChannelHandler"), 1);
        Array.set(pipeline, 0, type(pc, NETTY + "channel.ChannelInboundHandlerAdapter")
                .getConstructor().newInstance());
        Class<?> embedded = type(pc, NETTY + "channel.embedded.EmbeddedChannel");
        Object channel = embedded.getConstructor(pipeline.getClass()).newInstance(pipeline);
        try {
            Object chain = embedded.getMethod("pipeline").invoke(channel);
            Object ctx = type(pc, NETTY + "channel.ChannelPipeline").getMethod("firstContext").invoke(chain);
            Class<?> version = type(pc, HTTP + "HttpVersion");
            Class<?> method = type(pc, HTTP + "HttpMethod");
            String path = "/upload/drop_file_to_phone";
            Object request = type(pc, HTTP + "DefaultHttpRequest")
                    .getConstructor(version, method, String.class)
                    .newInstance(version.getField("HTTP_1_1").get(null), method.getField("POST").get(null), path);
            Class<?> routed = type(pc, HTTP + "router.Routed");
            Object route = routed.getConstructor(Object.class, boolean.class, type(pc, HTTP + "HttpRequest"),
                    String.class, Map.class, Map.class).newInstance(null, false, request, path, Map.of(), Map.of());
            type(pc, "com.vivo.castsdk.source.httpServer.http.reponse.HttpResponseUtils")
                    .getMethod("responseSuccessObject", type(pc, NETTY + "channel.ChannelHandlerContext"),
                            Object.class, routed).invoke(null, ctx, rely, route);
            embedded.getMethod("runPendingTasks").invoke(channel);
            Object response = embedded.getMethod("readOutbound").invoke(channel);
            try {
                Object status = type(pc, HTTP + "HttpResponse").getMethod("getStatus").invoke(response);
                if (!Integer.valueOf(200).equals(type(pc, HTTP + "HttpResponseStatus")
                        .getMethod("code").invoke(status))) throw new AssertionError();
                Object content = type(pc, HTTP + "DefaultFullHttpResponse").getMethod("content").invoke(response);
                String json = (String)type(pc, NETTY + "buffer.ByteBuf").getMethod("toString",
                        java.nio.charset.Charset.class).invoke(content, StandardCharsets.UTF_8);
                return new JSONObject(json);
            } finally {
                if (response != null) type(pc, NETTY + "util.ReferenceCounted")
                        .getMethod("release").invoke(response);
            }
        } finally {
            embedded.getMethod("finishAndReleaseAll").invoke(channel);
        }
    }

    private static Object metadata(ClassLoader pc, JSONObject offer, int count) throws Exception {
        Class<?> gson = type(pc, "com.google.gson.Gson");
        Object codec = gson.getConstructor().newInstance();
        Class<?> info = type(pc, MODEL + "DropUploadFilesInfo");
        Object task = gson.getMethod("fromJson", String.class, Class.class)
                .invoke(codec, offer.toString(), info);
        if (!offer.getString("id").equals(info.getMethod("getId").invoke(task))
                || !Integer.valueOf(count).equals(info.getMethod("getTotalCount").invoke(task))
                || !Long.valueOf(offer.getLong("totalSize")).equals(info.getMethod("getTotalSize").invoke(task)))
            throw new AssertionError();
        return task;
    }

    static String stream(Context context) {
        String stage = "input";
        try (var input = context.openFileInput("vivo-stream.json");
             var raw = context.openFileInput("vivo-stream.tar")) {
            byte[] encoded = input.readNBytes(8193);
            if (encoded.length > 8192) throw new IllegalArgumentException();
            JSONObject data = new JSONObject(new String(encoded, StandardCharsets.UTF_8));
            JSONObject offer = data.getJSONObject("offer");
            boolean cut = data.getBoolean("cut");
            long length = cut ? CUT + 512 : LARGE_SIZE + 1536;
            if (raw.getChannel().size() != length || offer.getLong("totalSize") != LARGE_SIZE
                    || !LARGE_NAME.equals(offer.getJSONArray("dropFileItems").getJSONObject(0)
                                         .getString("fileName"))) throw new IllegalArgumentException();
            ClassLoader pc = VivoPair.pcLoader(context, true);
            stage = "metadata";
            Object task = metadata(pc, offer, 1);
            File dir = Files.createTempDirectory(context.getFilesDir().toPath(), "stream-").toFile();
            Map<String, Long> sizes = Map.of(LARGE_NAME, LARGE_SIZE);
            Object path = path(context, pc, dir, sizes.keySet());
            stage = cut ? "cut" : "save";
            long progress = save(pc, path, dir, raw, length, sizes, cut);
            stage = "verify";
            File output = new File(dir, LARGE_NAME);
            JSONObject report = new JSONObject().put("id", offer.getString("id"))
                    .put("complete", !cut).put("progress", progress);
            if (cut) {
                if (progress != CUT || output.length() > CUT) throw new AssertionError();
                return report.put("partialExists", output.exists())
                        .put("partialBytes", output.length()).toString();
            }
            if (dir.list().length != 1 || output.length() != LARGE_SIZE || progress != LARGE_SIZE)
                throw new AssertionError();
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (var stored = Files.newInputStream(output.toPath())) {
                byte[] block = new byte[65536];
                int n;
                while ((n = stored.read(block)) > 0) digest.update(block, 0, n);
            }
            report.put("sha256", Base64.getEncoder().encodeToString(digest.digest()));
            stage = "receipt";
            return report.put("receipt", receipt(pc, task)).toString();
        } catch (Throwable t) {
            while (t.getCause() != null && t.getCause() != t) t = t.getCause();
            return "tar_" + stage + "_" + t.getClass().getSimpleName();
        }
    }

    static String check(Context context) {
        String stage = "input";
        try {
            byte[] encoded;
            try (var input = context.openFileInput("vivo-tar.json")) {
                encoded = input.readNBytes(16385);
            }
            if (encoded.length > 16384) throw new IllegalArgumentException();
            JSONObject data = new JSONObject(new String(encoded, StandardCharsets.UTF_8));
            JSONObject offer = data.getJSONObject("offer");
            Map<String, byte[]> entries = files(offer.getInt("totalCount"));
            byte[] raw = Base64.getDecoder().decode(data.getString("body"));
            if (raw.length > 8192) throw new IllegalArgumentException();
            ClassLoader pc = VivoPair.pcLoader(context, true);
            stage = "metadata";
            Object task = metadata(pc, offer, entries.size());
            stage = "archive";
            readArchive(pc, raw, entries);
            stage = "path";
            File dir = Files.createTempDirectory(context.getFilesDir().toPath(), "received-").toFile();
            Object path = path(context, pc, dir, entries.keySet());
            stage = "handler";
            Map<String, Long> sizes = new LinkedHashMap<>();
            entries.forEach((name, bytes) -> sizes.put(name, (long)bytes.length));
            save(pc, path, dir, new ByteArrayInputStream(raw), raw.length, sizes, false);
            stage = "stored";
            JSONObject hashes = new JSONObject();
            if (dir.list().length != entries.size()) throw new AssertionError();
            for (var expected : entries.entrySet()) {
                File file = new File(dir, expected.getKey());
                byte[] bytes = Files.readAllBytes(file.toPath());
                if (!Arrays.equals(bytes, expected.getValue())) throw new AssertionError();
                byte[] digest = MessageDigest.getInstance("SHA-256").digest(bytes);
                hashes.put(expected.getKey(), Base64.getEncoder().encodeToString(digest));
            }
            stage = "receipt";
            JSONObject report = new JSONObject().put("hashes", hashes).put("receipt", receipt(pc, task));
            try (var out = context.openFileOutput("vivo-receipt.json", Context.MODE_PRIVATE)) {
                out.write(report.toString().getBytes(StandardCharsets.UTF_8));
            }
            return "vivo_tar_http200_" + entries.size();
        } catch (Throwable t) {
            while (t.getCause() != null && t.getCause() != t) t = t.getCause();
            return "tar_" + stage + "_" + t.getClass().getSimpleName();
        }
    }
}
