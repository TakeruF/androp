// SPDX-License-Identifier: GPL-3.0-only
package local.androp.honorframework;

import android.app.Activity;
import android.app.Application;
import android.app.Instrumentation;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Looper;
import dalvik.system.InMemoryDexClassLoader;
import dalvik.system.PathClassLoader;
import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.lang.reflect.Proxy;
import java.nio.ByteBuffer;
import java.security.MessageDigest;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** One synthetic channel-8 request to the original receiver in an empty AVD. */
public final class Probe extends Instrumentation {
    private static final String PACKAGE = "com.hihonor.nearby";
    private static final String EFS = "com.hihonor.android.efs.";
    private final Result output = new Result();

    private static void check(boolean condition) {
        if (!condition) throw new AssertionError();
    }

    private void stage(String name) {
        Bundle bundle = new Bundle();
        bundle.putString("stage", name);
        sendStatus(1, bundle);
    }

    private static void verify(InputStream stream, DataInputStream pins) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        byte[] buffer = new byte[65536];
        try (InputStream input = stream) {
            for (int n; (n = input.read(buffer)) != -1;) digest.update(buffer, 0, n);
        }
        check(MessageDigest.isEqual(digest.digest(), pins.readNBytes(32)));
    }

    private ClassLoader loader(Context ctx) throws Exception {
        stage("integrity");
        PackageManager pm = ctx.getPackageManager();
        var app = pm.getApplicationInfo(PACKAGE, 0);
        String libs = ctx.getApplicationInfo().nativeLibraryDir;
        byte[] jar;
        try (var pins = new DataInputStream(ctx.getAssets().open("digests.bin"));
             var data = ctx.getAssets().open("framework-magic.jar")) {
            verify(new FileInputStream(app.sourceDir), pins);
            check(pm.hasSigningCertificate(PACKAGE, pins.readNBytes(32), PackageManager.CERT_INPUT_SHA256));
            jar = data.readAllBytes();
            verify(new ByteArrayInputStream(jar), pins);
            for (String name : new String[]{"libefs_jni.so", "libc_secshared.so", "libcrypto.so", "libc++.so"})
                verify(new FileInputStream(new File(libs, name)), pins);
            check(pins.read() == -1);
        }
        stage("framework");
        ByteBuffer[] dex = new ByteBuffer[2];
        try (var zip = new ZipInputStream(new ByteArrayInputStream(jar))) {
            for (ZipEntry entry; (entry = zip.getNextEntry()) != null;) {
                if (entry.getName().equals("classes.dex")) dex[0] = ByteBuffer.wrap(zip.readAllBytes());
                if (entry.getName().equals("classes2.dex")) dex[1] = ByteBuffer.wrap(zip.readAllBytes());
            }
        }
        check(dex[0] != null && dex[1] != null);
        // The framework owns its private JNI path. HnNearby keeps its own
        // packaged libraries, including its different copies of like-named .so files.
        ClassLoader framework = new InMemoryDexClassLoader(dex, libs, ctx.getClassLoader());
        ClassLoader nearby = new PathClassLoader(app.sourceDir,
                app.nativeLibraryDir + ":" + app.sourceDir + "!/lib/arm64-v8a", framework);
        stage("resolve");
        for (String name : new String[]{"EfsException", "EfsContentChannel"})
            check(Class.forName(EFS + name, false, nearby).getClassLoader() == framework);
        check(nearby.loadClass("yx2").getClassLoader() == nearby);
        return nearby;
    }

    private String receive(Application app) throws Exception {
        Context target = getTargetContext();
        ClassLoader loader = loader(target);
        stage("context");
        // NearbyService passes the process Application. A foreign resource
        // context need not have one, and ze dereferences it during initialization.
        check(Looper.myLooper() == Looper.getMainLooper());
        check(app != null && target.getApplicationContext() == app && app.getApplicationContext() == app);
        Class<?> util = loader.loadClass("z83");
        check(util.getClassLoader() == loader);
        util.getMethod("j1", Context.class).invoke(null, app);
        check(util.getMethod("M").invoke(null) == app);

        stage("device_lookup");
        Class<?> device = loader.loadClass("com.hihonor.nearby.controller.InnerNearbyDevice");
        check(device.getClassLoader() == loader);
        var buildDevice = device.getMethod("buildInnerNearbyDevice", String.class);
        stage("device_create");
        Object pc = buildDevice.invoke(null, "020000000042");
        check(device.isInstance(pc));
        stage("device_type");
        device.getMethod("setDevType", int.class).invoke(pc, 7);
        // This constructor takes a transport. Provide only an in-memory peer
        // and a discard stream, leaving the session and writer untouched.
        stage("transport_lookup");
        Class<?> transport = loader.loadClass("x61");
        check(transport.getClassLoader() == loader && transport.isInterface());
        stage("transport_proxy");
        Object link = Proxy.newProxyInstance(loader, new Class<?>[]{transport}, (p, method, args) -> {
            switch (method.getName()) {
                case "getChannel": return 8;
                case "getRemoteNearbyDevice": return pc;
                case "getOutputStream": return output;
                default: throw new AssertionError();
            }
        });
        stage("channel_lookup");
        Class<?> type = loader.loadClass("yx2");
        var constructor = type.getConstructor(transport);
        stage("channel_create");
        Object receiver = constructor.newInstance(link);
        stage("parse");
        byte[] frame;
        try (var input = target.getAssets().open("opening.bin")) {
            frame = input.readAllBytes();
        }
        check(frame.length >= 7 && frame.length <= 4096);
        Class<?> holder = loader.loadClass("b43");
        Object message = holder.getConstructor().newInstance();
        int used = (int)loader.loadClass("yj").getMethod("m", byte[].class, holder, byte[].class)
                .invoke(null, frame, message, null);
        check(used == frame.length && (int)holder.getMethod("b").invoke(message) == 0);
        stage("start");
        type.getMethod("v", boolean.class).invoke(receiver, true);
        if (output.written()) return "unsolicited 1";
        var receive = type.getMethod("s", holder);
        stage("receive");
        receive.invoke(receiver, message);
        return output.written() ? "written 1" : "no_reply 0";
    }

    @Override public void callApplicationOnCreate(Application app) {
        // Instrumentation.onCreate runs before the target Application.onCreate.
        super.callApplicationOnCreate(app);
        Bundle report = new Bundle();
        try {
            report.putString("honor", receive(app));
        } catch (Throwable e) {
            report.putString("honor", output.failure(e));
        }
        // RESULT_OK means a report was produced. The host checks its status.
        finish(Activity.RESULT_OK, report);
    }
}
