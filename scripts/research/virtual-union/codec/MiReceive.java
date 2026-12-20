// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Context;
import android.content.ContextWrapper;
import android.os.Build;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONObject;
import static local.androp.codec.MiFileSend.*;

/** The pinned S1.j receiver and T1.b progress listener run unmodified.
 * Test adapters stand in for I1.l transport, UI and received Packet.asFile.
 * No service registration, radio, login or shared user storage. */
final class MiReceive {
    private final ClassLoader apk;
    private final MiPacket sdk;
    private final File folder;
    private final JSONArray frames = new JSONArray();
    private final JSONArray callbacks = new JSONArray();
    private final Class<?> logic, packet, model;
    private Object receiver, listener, pending;
    private File target;
    private int index, step;
    private String stage = "init";
    private final byte[][] input = new byte[3][];
    private String[] names = MiFileSend.names;
    private int[] sizes = MiFileSend.sizes;
    private MiFormats formats;
    private MiSession session;
    private boolean hold;
    private final java.util.List<Object> replies = new java.util.ArrayList<>();

    private static void require(boolean success) {
        if (!success) throw new AssertionError();
    }

    private MiReceive(ClassLoader apk, MiPacket sdk, File folder) throws Exception {
        this.apk = apk;
        this.sdk = sdk;
        this.folder = folder;
        logic = apk.loadClass("S1.j");
        packet = apk.loadClass("com.xiaomi.continuity.channel.Packet");
        model = apk.loadClass("com.google.protobuf.f0");
    }

    private Object ui(String key, Object[] args) throws Exception {
        switch (key) {
            case "i": // Normal destination selection, scoped to our private guest folder.
                List<?> list = (List<?>)args[0];
                require(list.size() == names.length && (long)args[1] == Arrays.stream(sizes).sum());
                if (formats != null) formats.checkPreview(list, (List<?>)args[2]);
                for (int i = 0; i < list.size(); i++) {
                    Object file = list.get(i);
                    Class<?> type = file.getClass();
                    require(ids[i].equals(type.getField("id").get(file)));
                    require(names[i].equals(type.getField("name").get(file)));
                    require(sizes[i] == type.getField("size").getLong(file));
                    type.getField("directory").set(file, folder.getAbsolutePath());
                }
                callbacks.put("offer");
                break;
            case "b":
                require((int)args[2] == index && (int)args[3] == names.length);
                require((long)args[4] == sizes[index] && (long)args[5] == target.length());
                if (formats != null) formats.checkProgress(apk, index, (String)args[1]);
                callbacks.put((args[4].equals(args[5]) ? "save" : "progress") + index);
                break;
            case "g": callbacks.put("done" + step); break;
            case "f": callbacks.put("end" + args[0]); break;
            case "a": callbacks.put("error" + args[0]); break;
            default: throw new AssertionError();
        }
        return null;
    }

    private Object channel(String key, Object[] args) throws Exception {
        switch (key) {
            case "toString": return "fixture";
            case "b": return false;
            case "e":
                if (session != null && session.register(args[0])) break;
                require(listener == null);
                listener = args[0];
                break;
            case "a": require(listener == args[0]); listener = null; break;
            case "f":
                byte[] bytes = (byte[])packet.getMethod("asBytes").invoke(args[0]);
                frames.put(new JSONArray().put(step).put(Base64.getEncoder().encodeToString(bytes)));
                if (hold && step > 0) replies.add(args[1]);
                else apk.loadClass("I1.k").getMethod("d", int.class).invoke(args[1], 0);
                break;
            default: throw new AssertionError();
        }
        return null;
    }

    private void begin(int i) throws Exception {
        require(pending == null);
        index = i;
        var file = new CompletableFuture<File>();
        pending = Proxy.newProxyInstance(apk, new Class<?>[]{packet}, (proxy, method, args) -> {
            switch (method.getName()) {
                case "getPacketType": return 2;
                case "getTag": return ids[i];
                case "toString": return "fixture";
                case "asFile": file.complete((File)args[0]); return null;
                default: throw new AssertionError();
            }
        });
        if (session != null) session.receive(pending);
        else logic.getMethod("X", packet).invoke(receiver, pending);
        target = file.get(1500, TimeUnit.MILLISECONDS).getCanonicalFile();
        require(target.getParentFile().equals(folder) && !target.exists());
        require(target.getName().equals(names[i])
                || (formats == null && i == 0 && target.getName().equals("日本語(1).txt")));
    }

    private void finish(boolean fail) throws Exception {
        require(pending != null && listener != null);
        try (var source = new ByteArrayInputStream(input[index]);
             var in = sdk.read(sdk.fromStream(source, names[index], ids[index]));
             var out = new FileOutputStream(target)) {
            byte[] bytes = in.readNBytes(sizes[index] + 1);
            require(Arrays.equals(input[index], bytes));
            out.write(bytes, 0, fail ? 1 : bytes.length);
            out.getFD().sync();
        }
        if (!fail) require(Arrays.equals(input[index], Files.readAllBytes(target.toPath())));
        apk.loadClass("I1.m").getMethod("a", Object.class, long.class, long.class, boolean.class, int.class)
                .invoke(listener, pending, target.length(), (long)sizes[index], false, fail ? -2009 : 0);
        require(listener == null);
        if (fail) require(!target.exists());
        else require(Arrays.equals(input[index], Files.readAllBytes(target.toPath())));
        pending = null;
    }

    private void control(Object value) throws Exception {
        Class<?> format = apk.loadClass("P1.d");
        byte[] wire = (byte[])format.getMethod("c", model).invoke(null, value);
        if (session != null) {
            session.control(wire);
            return;
        }
        Object parsed = format.getMethod("b", byte[].class).invoke(null, sdk.control(wire));
        logic.getMethod("G", model).invoke(receiver, parsed);
    }

    private String run(Activity ctx) throws Exception {
        stage = "input";
        String events = ctx.getIntent().getStringExtra("events");
        boolean managed = "onehop".equals(ctx.getIntent().getStringExtra("manager"));
        if (managed) {
            require(!ctx.getIntent().hasExtra("format"));
            require(List.of("0s1sc2sc", "0s0s1sc2sc", "0s1s2scc", "0s1s2swc", "0s1sc2scrc").contains(events));
            hold = events.indexOf('r') >= 0;
        } else if (ctx.getIntent().hasExtra("format")) {
            formats = new MiFormats(ctx);
            names = formats.names;
            sizes = formats.sizes;
            require((names.length == 1 ? "0sc" : "0s1sc").equals(events));
        } else {
            require(List.of("0s1s2ccsc", "0s1s2scc", "c0s1s2sc", "0s0s1sc",
                    "0s1sc2sc", "0s0s1sc2sc", "2s0s1sc", "0s1s2ce").contains(events));
        }
        String payload = ctx.getIntent().getStringExtra("payload");
        require(payload != null && payload.length() < (formats == null ? 1024 : 4096));
        String[] parts = payload.split("[.]");
        require(parts.length == names.length);
        for (int i = 0; i < parts.length; i++) {
            input[i] = Base64.getUrlDecoder().decode(parts[i]);
            if (formats == null) require(MiBatch.matches(i, input[i]));
            else formats.checkData(i, input[i]);
        }
        stage = "context";
        // Attach only the ordinary, non-system test application context. No onCreate.
        Context fixture = ctx.getBaseContext();
        if (managed) {
            // Continuity's own JNI feature query resolves its classes against
            // the supplied Android context. Keep the test app's permissions.
            fixture = new ContextWrapper(fixture) {
                @Override public ClassLoader getClassLoader() { return apk; }
                @Override public Context getApplicationContext() { return this; }
            };
        }
        Instrumentation.newApplication(apk.loadClass("com.miui.mishare.MiShareApplication"), fixture);
        stage = "receiver";
        var cb = apk.loadClass("S1.j$c");
        var transport = apk.loadClass("I1.l");
        Object ui = Proxy.newProxyInstance(apk, new Class<?>[]{cb}, (o,m,args) -> ui(m.getName(), args));
        Object wire = Proxy.newProxyInstance(apk, new Class<?>[]{transport}, (o,m,args) -> channel(m.getName(), args));
        if (managed) {
            stage = "manager";
            session = new MiSession(apk, this::ui);
            stage = "connect";
            session.connected(wire);
        } else {
            receiver = logic.getConstructor(int.class, boolean.class, cb).newInstance(45, false, ui);
            logic.getMethod("V", transport, apk.loadClass("com.miui.mishare.RemoteDevice")).invoke(receiver, wire, null);
        }
        stage = "offer";
        if (formats == null) {
            control(batchOffer(apk, 0, 45, job));
        } else {
            byte[] frame = sdk.control(formats.frame);
            if (formats.older) {
                stage = "old_codecs";
                MiVersions.checkOlderFormats(ctx, formats);
            }
            stage = "typed";
            require(Arrays.equals(frame, formats.frame));
            logic.getMethod("G", model).invoke(receiver, formats.roundTrip(apk, "P1.d"));
        }
        require(callbacks.length() == 1);
        stage = "accept";
        if (managed) session.accept();
        else logic.getMethod("Y", boolean.class).invoke(receiver, true);
        Object done = build(apk, "CompleteOuterClass$FileSendComplete", "setRequestId", 45, "setJobId", job);
        var closed = new JSONArray();
        for (char event : events.toCharArray()) {
            stage = "event" + (++step) + event;
            switch (event) {
                case 'c': control(done); break;
                case 'w':
                    control(build(apk, "CompleteOuterClass$FileSendComplete", "setRequestId", 46, "setJobId", job));
                    break;
                case 'r':
                    require(!replies.isEmpty() && !session.finished());
                    hold = false;
                    for (Object reply : replies)
                        apk.loadClass("I1.k").getMethod("d", int.class).invoke(reply, 0);
                    replies.clear();
                    break;
                case 's': finish(false); break;
                case 'e': finish(true); break;
                default: begin(event - '0');
            }
            if (managed && session.finished()) closed.put(step);
        }
        require(pending == null && replies.isEmpty());
        var result = new JSONObject().put("events", events).put("frames", frames).put("callbacks", callbacks);
        if (managed) result.put("closed", closed);
        if (formats != null) {
            stage = "union";
            formats.checkUnion(ctx, folder);
            result.put("format", formats.report);
        }
        MiExchange.write(ctx, "receive", result.toString().getBytes(StandardCharsets.UTF_8));
        return "mi_receiver";
    }

    static String check(Activity ctx, ClassLoader apk, MiPacket sdk) throws Exception {
        require("ranchu".equals(Build.HARDWARE));
        File folder = Files.createTempDirectory(ctx.getFilesDir().toPath(), "mi-inbound-").toFile().getCanonicalFile();
        var lab = new MiReceive(apk, sdk, folder);
        ctx.deleteFile("mi-receive");
        try {
            return lab.run(ctx);
        } catch (Exception | LinkageError | AssertionError ex) {
            Throwable cause = ex;
            while (cause.getCause() != null && cause.getCause() != cause) cause = cause.getCause();
            String code = "mi_" + lab.stage + "_" + cause.getClass().getSimpleName();
            if (cause.getStackTrace().length > 0)
                code += "_" + cause.getStackTrace()[0].getClassName().replaceAll("[^a-zA-Z0-9]", "_")
                        + "_" + Math.max(0, cause.getStackTrace()[0].getLineNumber());
            return code.substring(0, Math.min(64, code.length())).replaceAll("[^a-zA-Z0-9_]", "_");
        } finally {
            if (lab.session != null) lab.session.close();
            for (File file : folder.listFiles()) Files.delete(file.toPath());
            Files.delete(folder.toPath());
        }
    }
}
