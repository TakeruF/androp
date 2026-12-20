// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.app.Instrumentation;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Parcel;
import android.os.Parcelable;
import android.provider.MediaStore;
import dalvik.system.InMemoryDexClassLoader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Proxy;
import java.net.InetSocketAddress;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.DigestOutputStream;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONObject;

/** Independent offline checks. No network, account, vendor service or special grants. */
final class VivoPc {
    private static final String ROOT = "com.vivo.connbase.";
    private static final String SHARE = "com.vivo.share.CONNECT_PC";
    private static final String BASE = "com.vivo.share.connect.connectbase.";
    private static final String ADDRESS = "192.0.2.8";
    private static final String PHONE = "abc123";
    private static final int SIZE = 100 << 20;
    private final Context app;
    private final ClassLoader vivo;
    private final HandlerThread worker = new HandlerThread("pc-fixture");
    private final JSONObject report = new JSONObject();
    private String stage = "begin";

    private VivoPc(Context context, ClassLoader vivo) {
        this.app = context.getApplicationContext();
        this.vivo = vivo;
    }

    static String run(Context context, Intent input, ClassLoader vivo) throws Exception {
        VivoPc instance = new VivoPc(context, vivo);
        String response = input.getStringExtra("response");
        String pcReply = input.getStringExtra("pcReply");
        if (response == null || response.length() > 400) throw new IllegalArgumentException();
        context.deleteFile("pc-result");
        instance.worker.setUncaughtExceptionHandler((thread, failure) -> instance.fail(failure));
        instance.worker.start();
        new Handler(instance.worker.getLooper()).post(() -> {
            try {
                // Preserve independent evidence if one path fails.
                try { instance.formats(); }
                catch (Exception | LinkageError | AssertionError e) {
                    instance.report.put("formatError", instance.failure(e));
                }
                try { instance.send(); }
                catch (Exception | LinkageError | AssertionError e) {
                    instance.report.put("senderError", instance.failure(e));
                }
                instance.discover(response, pcReply);
            } catch (Throwable e) { instance.fail(e); }
        });
        return "vivo_pc_started";
    }

    private void finish(String report) throws Exception {
        try (var out = app.openFileOutput("pc-result-new", Context.MODE_PRIVATE)) {
            out.write(report.getBytes(StandardCharsets.UTF_8));
        }
        if (!app.getFileStreamPath("pc-result-new").renameTo(app.getFileStreamPath("pc-result")))
            throw new IllegalStateException();
        worker.quit();
    }

    private String failure(Throwable e) {
        while (e.getCause() != null && e.getCause() != e) e = e.getCause();
        String code = stage + "_" + e.getClass().getSimpleName();
        for (StackTraceElement frame : e.getStackTrace()) {
            if (frame.getClassName().equals(VivoPc.class.getName()))
                return code + "_" + frame.getLineNumber();
        }
        return code;
    }

    private void fail(Throwable e) {
        try { finish(report.put("error", failure(e)).toString()); }
        catch (Exception ignored) { worker.quit(); }
    }

    private static void check(boolean passed) {
        if (!passed) throw new AssertionError();
    }

    private static Field field(Class<?> owner, String key) throws Exception {
        Field f = owner.getDeclaredField(key);
        f.setAccessible(true);
        return f;
    }

    private static Object get(Object obj, String method) throws Exception {
        return obj.getClass().getMethod(method).invoke(obj);
    }

    private static Object proxy(Class<?> type, java.lang.reflect.InvocationHandler action) {
        return Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[]{type}, (obj, m, args) -> {
            switch (m.getName()) {
                case "toString": return "Fixture";
                case "equals": return obj == args[0];
                case "hashCode": return System.identityHashCode(obj);
                default: return action.invoke(obj, m, args);
            }
        });
    }

    private void discover(String response, String pcReply) throws Exception {
        stage = "response";
        var cl = new InMemoryDexClassLoader(new ByteBuffer[]{
            ByteBuffer.wrap(FormatFixture.read(app, "connect.bin", 6270944,
                    "7987b671f5df1f94c9b7dabcb788e2da3c338a1af9a7d5f1ccf075c92e9b025a")),
            ByteBuffer.wrap(FormatFixture.read(app, "connect2.bin", 8511424,
                    "e244490b588148686464f2c0be2823e62e7b54d0e7099f43da425a7aa5e155fb"))
        }, app.getClassLoader());
        Class<?> search = cl.loadClass(ROOT + "n0.d.d");
        Object query = search.getConstructor().newInstance();
        search.getMethod("a", String.class).invoke(query, PHONE);
        search.getMethod("b", String.class).invoke(query, "");
        search.getMethod("c", String.class).invoke(query, SHARE);
        report.put("query", get(query, "a"));
        String json = new String(Base64.getDecoder().decode(response), StandardCharsets.UTF_8);
        Class<?> codec = cl.loadClass(ROOT + "e0.g.d");
        stage = "pc_connbase_response";
        check(pcReply != null && pcReply.length() <= 1024);
        byte[] wire = Base64.getDecoder().decode(pcReply);
        check(wire.length > 14 && new String(wire, 0, 10, StandardCharsets.US_ASCII).equals("PAY_LOAD_1")
                && ByteBuffer.wrap(wire, 10, 4).getInt() == wire.length - 14);
        Object decision = codec.getMethod("a", String.class, Class.class).invoke(null,
                new String(wire, 14, wire.length - 14, StandardCharsets.UTF_8), cl.loadClass(ROOT + "l0.d.b"));
        check(get(decision, "h").equals(87654321L) && get(decision, "l").equals(1)
                && Arrays.equals((byte[])get(decision, "a"), new byte[]{3})
                && SHARE.equals(get(decision, "j")) && "02aabbccddee".equals(get(decision, "k"))
                && "Lab".equals(get(decision, "f")) && "".equals(get(decision, "i"))
                && "".equals(get(decision, "d")) && get(decision, "g") == null);
        report.put("replyDecoded", true);
        stage = "response";
        Object pc = codec.getMethod("a", String.class, Class.class).invoke(null, json,
                cl.loadClass(ROOT + "n0.d.c"));
        check("pc".equals(get(pc, "g")) && "02aabbccddee".equals(get(pc, "h"))
                && "Lab".equals(get(pc, "f")) && SHARE.equals(get(pc, "n"))
                && "".equals(get(pc, "k")) && "".equals(get(pc, "b")));
        stage = "policy";
        Class<?> options = cl.loadClass(ROOT + "h0.c.l");
        var gate = cl.loadClass(ROOT + "h0.c.g$a").getDeclaredMethod("a",
                String.class, options, boolean.class);
        gate.setAccessible(true);
        Object allowed = null;
        for (boolean require : new boolean[]{true, false}) {
            Object builder = cl.loadClass(ROOT + "h0.c.l$b").getConstructor().newInstance();
            builder.getClass().getMethod("a", boolean.class).invoke(builder, require);
            Object request = get(builder, "a");
            check((boolean)gate.invoke(null, SHARE, request, false) == !require);
            if (!require) allowed = request;
        }
        stage = "session";
        Class<?> scan = cl.loadClass(ROOT + "IScanCallback");
        Class<?> session = cl.loadClass(ROOT + "h0.c.g");
        String name = app.getPackageName();
        var sender = session.getConstructor(int.class, String.class, String.class, String.class)
                .newInstance(android.os.Process.myUid(), name, name, SHARE);
        List<String[]> found = new ArrayList<>();
        Object callback = proxy(scan, (obj, method, args) -> {
            if (!method.getName().equals("onFound")) throw new AssertionError();
            found.add(new String[]{(String)args[0], (String)args[1]});
            return null;
        });
        check((boolean)session.getMethod("a", String.class, options, scan)
                .invoke(sender, SHARE, allowed, callback));
        // The UDP dispatcher requires the vendor Application's device ID. Start
        // at its ScanInfo builder with a fixed documentation source IP.
        stage = "onFound";
        Class<?> builder = cl.loadClass(ROOT + "h0.c.k$a");
        var dispatch = session.getMethod("a", cl.loadClass(ROOT + "h0.c.k"));
        for (String id : new String[]{"abc123", (String)get(pc, "h"), (String)get(pc, "h")}) {
            Object info = builder.getConstructor().newInstance();
            builder.getMethod("j", String.class).invoke(info, get(pc, "n"));
            builder.getMethod("a", int.class).invoke(info, 4);
            builder.getMethod("c", String.class).invoke(info, get(pc, "f"));
            builder.getMethod("b", String.class).invoke(info, id);
            builder.getMethod("e", String.class).invoke(info, get(pc, "k"));
            builder.getMethod("a", String.class).invoke(info, get(pc, "b"));
            builder.getMethod("a", boolean.class).invoke(info, false);
            builder.getMethod("g", String.class).invoke(info, ADDRESS);
            int before = found.size();
            try {
                dispatch.invoke(sender, get(info, "a"));
            } catch (InvocationTargetException failure) {
                // This overload invokes a separate wake-up helper *after*
                // delivering onFound. Its BLE manager is absent offline.
                Throwable error = failure.getCause();
                if (found.size() != before + 1 || !(error instanceof NullPointerException)
                        || error.getStackTrace().length == 0
                        || !(ROOT + "e0.g.m").equals(error.getStackTrace()[0].getClassName())
                        || cl.loadClass("com.vivo.finddevice.DeviceScanManager")
                            .getMethod("getInstance").invoke(null) != null) throw failure;
                report.put("wakeUpUnavailable", true);
            }
        }
        check(found.size() == 3);
        stage = "cache";
        Class<?> service = vivo.loadClass(BASE + "ConnectBaseService");
        Object target = service.getConstructor().newInstance();
        Object cache = vivo.loadClass(BASE + "DeviceCache").getConstructor().newInstance();
        field(service, "n").set(target, cache);
        var init = vivo.loadClass(BASE + "ConnectBaseService$c").getDeclaredConstructor(service);
        init.setAccessible(true);
        Object listener = init.newInstance(target);
        List<Object> matches = new ArrayList<>();
        var observer = proxy(vivo.loadClass(BASE + "a"), (obj, method, args) -> {
            if (!method.getName().equals("onDeviceMatch")) throw new AssertionError();
            matches.add(args[0]);
            return null;
        });
        @SuppressWarnings("unchecked")
        List<Object> observers = (List<Object>)field(service, "i").get(target);
        observers.add(observer);
        stage = "register";
        // In-process bridge between the two APK class loaders at the two
        // onFound strings. Use the SDK's own JSON parser and real Handler.
        var parse = vivo.loadClass("com.vivo.connect.sdk.j.b").getMethod("i", String.class);
        var deliver = vivo.loadClass("com.vivo.connect.discovery.ScanCallback").getMethod(
                "onFound", String.class, vivo.loadClass("com.vivo.connect.discovery.ScanInfo"));
        Handler handler = new Handler(worker.getLooper());
        for (int i = 0; i < found.size(); i++) {
            String[] event = found.get(i);
            Object parsed = parse.invoke(null, event[1]);
            check(event[0].equals(get(parsed, "getDeviceId")) && ADDRESS.equals(get(parsed, "getRemoteIp")));
            deliver.invoke(listener, event[0], parsed);
            int expected = i == 0 ? 0 : 1;
            handler.post(() -> check(matches.size() == expected));
        }
        handler.post(() -> {
            try {
                stage = "candidate";
                Object peer = cache.getClass().getMethod("f", String.class).invoke(cache, "02:aa:bb:cc:dd:ee");
                check(peer == matches.get(0) && "Lab".equals(get(peer, "j"))
                        && ADDRESS.equals(get(peer, "k")) && get(peer, "n").equals(4)
                        && get(peer, "p").equals(false));
                report.put("found", found.size()).put("matches", matches.size());
                select(cl, target, peer);
                finish(report.toString());
            } catch (Throwable e) { fail(e); }
        });
    }

    private void select(ClassLoader conn, Object target, Object peer) throws Exception {
        stage = "select";
        // This is an in-process observer at the SDK transport boundary. There
        // is no Binder transaction, service registration or connection result.
        Object sdk = vivo.loadClass("com.vivo.connect.ConnectBase")
                .getMethod("getConnectionClient", Context.class).invoke(null, target);
        Class<?> client = sdk.getClass();
        var calls = new ConcurrentLinkedQueue<String[]>();
        Object sink = proxy(vivo.loadClass(ROOT + "IClient"), (obj, method, args) -> {
            check(method.getName().equals("connect") && args.length == 5 && args[4] != null);
            calls.add(new String[]{(String)args[1], (String)args[2], (String)args[3]});
            return null;
        });
        Field output = client.getField("c");
        check(output.get(sdk) == null);
        output.set(sdk, sink);
        try {
            // Same arguments used at the VivoShareServicePool → ShareLink
            // boundary. The fourth argument is the initiator role.
            Object service = target.getClass().getMethod("onBind", Intent.class)
                    .invoke(target, new Intent());
            var request = vivo.loadClass(BASE + "b").getMethod("pcConnectByConnectBase",
                    String.class, String.class, String.class, boolean.class, int.class);
            request.invoke(service, get(peer, "j"), get(peer, "i"), "", true, get(peer, "n"));
            var drained = new java.util.concurrent.CountDownLatch(1);
            check(((Handler)client.getField("f").get(sdk)).post(drained::countDown));
            check(drained.await(5, TimeUnit.SECONDS) && calls.size() == 1);
        } finally {
            output.set(sdk, null);
            ((HandlerThread)client.getField("e").get(sdk)).quitSafely();
            ((HandlerThread)client.getField("g").get(sdk)).quitSafely();
        }
        stage = "pending";
        String[] call = calls.remove();
        Object pending = field(target.getClass(), "o").get(target);
        check(call[0].equals(get(peer, "j")) && "02aabbccddee".equals(call[1])
                && pending.getClass().getField("a").get(pending).equals(call[1])
                && !pending.getClass().getField("b").getBoolean(pending)
                && pending.getClass().getField("c").getInt(pending) == 1);

        stage = "options";
        Class<?> codec = conn.loadClass(ROOT + "e0.g.d");
        Object options = codec.getMethod("g", String.class).invoke(null, call[2]);
        JSONObject extra = new JSONObject((String)get(options, "d"));
        check(SHARE.equals(get(options, "e")) && get(options, "a").equals(10000L)
                && get(options, "b").equals(1) && get(options, "c").equals(0)
                && get(options, "f").equals(0) && !((boolean)get(options, "g"))
                && extra.length() == 1 && ADDRESS.equals(extra.getString("ipAddress")));
        report.put("options", new JSONObject(call[2]));
        stage = "pc_request";
        report.put("connection", Base64.getEncoder().encodeToString(
                requestFrame(conn, codec, (String)get(options, "e"), call[1])));
    }

    // Reproduce only the data operations in ConnBase 1155 z4.e. The full
    // method reads account and device state, so use empty account fields and
    // fixture identities here. ConnectOptions.extra_info is not copied.
    private byte[] requestFrame(ClassLoader conn, Class<?> codec, String service, String pc)
            throws Exception {
        Class<?> payload = conn.loadClass(ROOT + "l0.d.b");
        var id = field(conn.loadClass(ROOT + "h0.d.z4"), "A").getLong(null);
        check(SHARE.equals(service) && id == 87654321L);
        Object draft = payload.getMethod("b", byte[].class).invoke(null, (Object)new byte[]{0});
        payload.getMethod("e", String.class).invoke(draft, service);
        payload.getMethod("f", String.class).invoke(draft, pc);
        payload.getMethod("a", String.class).invoke(draft, "");
        payload.getMethod("d", String.class).invoke(draft, "");
        payload.getMethod("b", String.class).invoke(draft, "携帯");
        payload.getMethod("a", long.class).invoke(draft, id);
        payload.getMethod("a", int.class).invoke(draft, 1);
        check(get(draft, "g") == null && get(draft, "k").equals(pc));
        // l0.f.c.run copies the payload and puts the sender ID in target_id.
        Object outbound = payload.getMethod("a", payload).invoke(null, draft);
        payload.getMethod("f", String.class).invoke(outbound, PHONE);
        String body = (String)codec.getMethod("a", payload).invoke(null, outbound);
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        var output = new ByteArrayOutputStream();
        output.write(("PAY_LOAD_" + get(outbound, "l")).getBytes(StandardCharsets.US_ASCII));
        output.write((byte[])conn.loadClass(ROOT + "e0.g.b").getMethod("a", int.class)
                .invoke(null, bytes.length));
        output.write(bytes);
        return output.toByteArray();
    }

    // Only the transport boundary is local. The pinned APK writes the
    // TextWebSocketFrame payloads and allocates each PC ZIP ByteBuf.
    static Object channel(ClassLoader vivo, JSONArray frames) throws Exception {
        Class<?> channel = vivo.loadClass("io.netty.channel.Channel");
        Class<?> future = vivo.loadClass("io.netty.channel.ChannelFuture");
        Class<?> frame = vivo.loadClass("io.netty.handler.codec.http.websocketx.TextWebSocketFrame");
        Object remote = proxy(channel, (obj, method, args) -> {
            if (!method.getName().equals("remoteAddress")) throw new AssertionError();
            return new InetSocketAddress(ADDRESS, 10191);
        });
        Object sink = proxy(future, (obj, method, args) -> {
            if (!method.getName().startsWith("addListener")) throw new AssertionError();
            return obj;
        });
        Object allocator = vivo.loadClass("io.netty.buffer.UnpooledByteBufAllocator")
                .getConstructor(boolean.class).newInstance(false);
        return proxy(vivo.loadClass("io.netty.channel.ChannelHandlerContext"), (obj, method, args) -> {
            switch (method.getName()) {
                case "channel": return remote;
                case "alloc": return allocator;
                case "writeAndFlush":
                    try { frames.put(frame.getMethod("text").invoke(args[0])); }
                    finally { frame.getMethod("release").invoke(args[0]); }
                    return sink;
                default: throw new AssertionError();
            }
        });
    }

    // Android's c6.b.b also reads local account/settings and an OEM framework.
    // Exercise just the file, MIME and parcel operations it delegates to. The
    // host supplies fixed, non-personal samples and the proposed TaskInfo JSON.
    private void formats() throws Exception {
        stage = "format_input";
        byte[] raw;
        try (var input = app.openFileInput("pc-formats.json")) { raw = input.readNBytes(65537); }
        check(raw.length <= 65536);
        JSONArray cases = new JSONArray(new String(raw, StandardCharsets.UTF_8));
        check(cases.length() >= 4 && cases.length() <= 8);
        Class<?> task = vivo.loadClass("com.vivo.share.transfer.bean.TaskInfo");
        Class<?> item = vivo.loadClass(task.getName() + "$FileItem");
        Class<?> source = vivo.loadClass("c6.a");
        Class<?> mime = vivo.loadClass("com.vivo.share.utils.o");
        Class<?> gson = vivo.loadClass("com.google.gson.Gson");
        Object json = gson.getConstructor().newInstance();
        String[] tests = {"l", "p", "i", "k"};
        String[] kinds = {"image", "video", "audio", "document", "others"};
        for (int c = 0; c < cases.length(); c++) {
            stage = "format_parse_" + c;
            JSONObject body = cases.getJSONObject(c).getJSONObject("offer");
            JSONArray bytes = cases.getJSONObject(c).getJSONArray("data");
            Parcelable parsed = (Parcelable)gson.getMethod("fromJson", String.class, Class.class)
                .invoke(json, body.toString(), task);
            Parcel parcel = Parcel.obtain();
            Object copy;
            try {
                parsed.writeToParcel(parcel, 0);
                parcel.setDataPosition(0);
                copy = ((Parcelable.Creator<?>)task.getField("CREATOR").get(null)).createFromParcel(parcel);
                check(parcel.dataAvail() == 0);
            } finally { parcel.recycle(); }
            List<?> items = (List<?>)task.getField("k").get(copy);
            check(items.size() == bytes.length() && items.size() == task.getField("f").getInt(copy));
            int[] counts = new int[5];
            long[] sizes = new long[5];
            for (int j = 0; j < items.size(); j++) {
                stage = "format_file_" + c + "_" + j;
                Object posted = items.get(j);
                String name = (String)item.getField("a").get(posted);
                check(name.matches("anDropFixture[.]txt|anDrop[.](pdf|jpg|png|mp4|mp3|zip|heic|webp|bmp|ts|m4a|wav|csv)"));
                File file = app.getFileStreamPath(name);
                try (var output = app.openFileOutput(name, Context.MODE_PRIVATE)) {
                    output.write(Base64.getDecoder().decode(bytes.getString(j)));
                }
                try {
                    Object data = source.getMethod("b", File.class).invoke(null, file);
                    Object actual = item.getMethod("d", source).invoke(null, data);
                    for (String key : new String[]{"a", "b", "c"})
                        check(item.getField(key).get(actual).equals(item.getField(key).get(posted)));
                    String type = (String)mime.getMethod("h", File.class).invoke(null, file);
                    int category = 0;
                    while (category < tests.length && !Boolean.TRUE.equals(
                            mime.getMethod(tests[category], String.class).invoke(null, type))) category++;
                    counts[category]++;
                    sizes[category] += file.length();
                } finally { app.deleteFile(name); }
            }
            stage = "format_summary_" + c;
            Object summary = task.getField("l").get(copy);
            String aggregate = "application/octet-stream";
            for (int j = 0; j < kinds.length; j++) {
                check(summary.getClass().getField(String.valueOf((char)('a' + 2*j))).getInt(summary) == counts[j]);
                check(summary.getClass().getField(String.valueOf((char)('b' + 2*j))).getLong(summary) == sizes[j]);
                if (j < tests.length && counts[j] == items.size()) aggregate = kinds[j] + "/*";
            }
            check(aggregate.equals(task.getField("e").get(copy)));
            check(Arrays.stream(sizes).sum() == task.getField("g").getLong(copy));
            if (body.has("thumbnail")) {
                check(("/thumbnail?taskId=" + task.getField("a").get(copy)).equals(task.getField("h").get(copy)));
                check(body.getLong("thumbnail_width") == task.getField("i").getLong(copy));
                check(body.getLong("thumbnail_height") == task.getField("j").getLong(copy));
            }
        }
        report.put("formats", cases.length());
    }

    private void send() throws Exception {
        stage = "media_context";
        // The stock e6.e opens content URIs via App.D(). Attach just the
        // guest's own context without starting any vendor application services.
        Field holder = field(vivo.loadClass("com.vivo.share.App$h"), "a");
        check(holder.get(null) == null);
        var attached = Instrumentation.newApplication(vivo.loadClass("com.vivo.share.App"), app);
        stage = "media_insert";
        var resolver = app.getContentResolver();
        var values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, "media.txt");
        values.put(MediaStore.MediaColumns.MIME_TYPE, "text/plain");
        values.put(MediaStore.MediaColumns.IS_PENDING, 1);
        Uri uri = resolver.insert(MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values);
        check(uri != null);
        try {
            check(uri.toString().matches("content://media/external(_primary)?/downloads/[1-9][0-9]*"));
            byte[] body = "anDropFixture".getBytes(StandardCharsets.US_ASCII);
            try (var out = resolver.openOutputStream(uri)) { out.write(body); }
            values.clear();
            values.put(MediaStore.MediaColumns.IS_PENDING, 0);
            check(resolver.update(uri, values, null, null) == 1);
            holder.set(null, attached);
            sendFiles(uri, body.length);
            report.put("mediaUri", true);
        } finally {
            holder.set(null, null);
            resolver.delete(uri, null, null);
        }
    }

    private void sendFiles(Uri uri, int mediaSize) throws Exception {
        stage = "fixture";
        File dir = app.getExternalFilesDir(null);
        check(dir != null && dir.getUsableSpace() > 3L * SIZE);
        File data = new File(dir, "送信.bin"), empty = new File(dir, "empty.txt");
        byte[] block = new byte[65536];
        for (int i = 0; i < block.length; i++) block[i] = (byte)i;
        try (var out = new FileOutputStream(data)) {
            for (int offset = 0; offset < SIZE; offset += block.length) {
                ByteBuffer.wrap(block).putLong(offset);
                out.write(block);
            }
        }
        try (var out = new FileOutputStream(empty)) { out.flush(); }

        stage = "task";
        Class<?> task = vivo.loadClass("com.vivo.share.transfer.bean.TaskInfo");
        Class<?> item = vivo.loadClass(task.getName() + "$FileItem");
        Class<?> source = vivo.loadClass("c6.a");
        Object request = task.getMethod("d").invoke(null);
        ArrayList<Object> files = new ArrayList<>();
        var paths = new ConcurrentLinkedQueue<String>();
        for (File file : new File[]{data, empty}) {
            Object meta = source.getMethod("b", File.class).invoke(null, file);
            files.add(item.getMethod("d", source).invoke(null, meta));
            paths.add(file.getAbsolutePath());
        }
        // Exercise the URI fallback even if this guest can resolve its own
        // Downloads row to a real path. Only query the row created above.
        stage = "media_metadata";
        try (var row = app.getContentResolver().query(uri,
                new String[]{"_display_name", "_size", "mime_type"}, null, null, null)) {
            check(row != null && row.moveToFirst() && "media.txt".equals(row.getString(0))
                    && row.getLong(1) == mediaSize && "text/plain".equals(row.getString(2)));
            Object meta = source.getConstructor().newInstance();
            source.getField("a").set(meta, uri.toString());
            source.getField("c").set(meta, row.getString(2));
            source.getField("d").set(meta, row.getString(0));
            source.getField("e").setLong(meta, row.getLong(1));
            files.add(item.getMethod("d", source).invoke(null, meta));
            paths.add(uri.toString());
        }
        stage = "task";
        task.getField("b").set(request, "abcdef123456");
        task.getField("c").set(request, "Lab");
        task.getField("d").set(request, data.getName());
        task.getField("e").set(request, item.getField("b").get(files.get(0)));
        task.getField("f").setInt(request, files.size());
        task.getField("g").setLong(request, data.length() + empty.length() + mediaSize);
        task.getField("k").set(request, files);

        stage = "channel";
        JSONArray frames = new JSONArray();
        Class<?> ctx = vivo.loadClass("io.netty.channel.ChannelHandlerContext");
        Object channel = channel(vivo, frames);
        stage = "control";
        Class<?> server = vivo.loadClass("h6.e");
        Class<?> wire = vivo.loadClass("h6.b");
        Object socket = server.getMethod("j", ctx).invoke(null, channel);
        Class<?> versions = vivo.loadClass("d6.b");
        Object hello = versions.getConstructor().newInstance();
        versions.getField("a").set(hello, Arrays.asList((Integer[])field(wire, "f").get(null)));
        var action = wire.getMethod("g", String.class, Object.class, vivo.loadClass("h6.a"));
        try {
            action.invoke(socket, "versionNegotiation", hello, null);
            action.invoke(socket, "sendRequest", request, null);
        } finally {
            // No connected socket in this guest. Discard the two pending
            // WebSocket timeouts after capturing their outbound frames.
            ((Handler)field(wire, "d").get(socket)).removeCallbacksAndMessages(null);
        }
        check(frames.length() == 2);
        report.put("frames", frames);

        stage = "pc_zip";
        Class<?> writer = vivo.loadClass("e6.d");
        Object stream = writer.getConstructor(vivo.loadClass("e6.b"), ConcurrentLinkedQueue.class)
                .newInstance(null, paths);
        Class<?> api = vivo.loadClass("io.netty.handler.stream.ChunkedInput");
        Class<?> buffer = vivo.loadClass("io.netty.buffer.ByteBuf");
        var read = api.getMethod("readChunk", ctx);
        var size = buffer.getMethod("readableBytes");
        var copy = buffer.getMethod("readBytes", byte[].class, int.class, int.class);
        var release = buffer.getMethod("release");
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        long total = 0;
        try (var out = new DigestOutputStream(app.openFileOutput("pc.zip", Context.MODE_PRIVATE), digest)) {
            while (!(boolean)get(stream, "isEndOfInput")) {
                Object buf = read.invoke(stream, channel);
                try {
                    int remain = (int)size.invoke(buf);
                    total += remain;
                    check(remain > 0 && remain <= 1 << 20 && total <= SIZE + 4096);
                    while (remain > 0) {
                        int bytes = Math.min(block.length, remain);
                        copy.invoke(buf, block, 0, bytes);
                        out.write(block, 0, bytes);
                        remain -= bytes;
                    }
                } finally { release.invoke(buf); }
            }
        } finally { writer.getMethod("close").invoke(stream); }
        report.put("bytes", total).put("sha256", Base64.getEncoder().encodeToString(digest.digest()));
    }
}
