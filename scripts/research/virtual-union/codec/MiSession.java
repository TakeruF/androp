// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import java.lang.reflect.Proxy;
import java.util.Arrays;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/**
 * Drive MiShare 5.5.0's OneHop receive session through its listener.
 * This runs in the offline codec probe only. No service is started, and the
 * real app's transport and UI are replaced with the same local fixtures as
 * the S1.j test. All session transitions, including release, belong to Q1.f0.
 */
final class MiSession implements AutoCloseable {
    interface UI {
        Object notify(String method, Object[] args) throws Exception;
    }

    private final ClassLoader apk;
    private final Class<?> manager;
    private final Object host;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private Object inbound;
    private int empty, released;

    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    MiSession(ClassLoader apk, UI ui) throws Exception {
        this.apk = apk;
        manager = apk.loadClass("Q1.f0");
        // Client connection profile, receive session. The job supplies a context and log label.
        Object job = apk.loadClass("S1.n").getConstructor(String.class, int.class)
                .newInstance("fixture", 45);
        Class<?> task = apk.loadClass("s1.l"), options = apk.loadClass("Q1.K0$i");
        Class<?> channels = apk.loadClass("R1.b");
        Class<?> request = apk.loadClass("com.miui.mishare.MiShareTask");
        Object data = task.getConstructor(request, boolean.class, apk.loadClass("s1.l$a"))
                .newInstance(request.getConstructor().newInstance(), false, null);
        Object config = options.getConstructor(String.class, task, boolean.class, boolean.class,
                boolean.class, boolean.class).newInstance("fixture", data, true, false, false, false);
        Object shared = channels.getConstructor(boolean.class, boolean.class).newInstance(false, false);
        host = manager.getConstructor(apk.loadClass("O1.o"), options, channels, ExecutorService.class)
                .newInstance(job, config, shared, worker);
        Object observer = Proxy.newProxyInstance(apk, new Class<?>[]{apk.loadClass("Q1.c")},
                (o, method, args) -> {
                    switch (method.getName()) {
                        case "onConnected": return null;
                        case "n": case "q": case "x":
                            require((int)args[0] == 45);
                            String event = method.getName();
                            return ui.notify(event.equals("n") ? "i" : event.equals("q") ? "b" : "g",
                                    Arrays.copyOfRange(args, 1, args.length));
                        case "onSessionChanged":
                            require((int)args[0] == 0 && (int)args[1] == 0);
                            empty++;
                            return null;
                        case "m":
                            released++;
                            return null;
                        default: throw new AssertionError();
                    }
                });
        manager.getMethod("x", apk.loadClass("P1.b")).invoke(host, observer);
    }

    void connected(Object channel) throws Exception {
        // Read the installed callback. Do not mutate fields, bind a service
        // or start the native radio channel.
        var callback = apk.loadClass("P1.m").getDeclaredField("h");
        callback.setAccessible(true);
        apk.loadClass("I1.h").getMethod("b", apk.loadClass("I1.l"),
                apk.loadClass("com.miui.mishare.RemoteDevice")).invoke(callback.get(host), channel, null);
        require(inbound != null && !finished());
    }

    boolean register(Object listener) {
        if (inbound != null) return false;
        require(listener.getClass().getName().equals("Q1.c0"));
        inbound = listener;
        return true;
    }

    void accept() throws Exception {
        manager.getMethod("B1", boolean.class).invoke(host, true);
        worker.submit(() -> {}).get(1, TimeUnit.SECONDS);
    }

    void receive(Object packet) throws Exception {
        // A retained listener can replay a message already queued at the time
        // of release. Let the manager decide whether to dispatch it.
        apk.loadClass("I1.m").getMethod("b", Object.class).invoke(inbound, packet);
    }

    void control(byte[] bytes) throws Exception {
        receive(apk.loadClass("com.xiaomi.continuity.channel.Packet")
                .getMethod("fromBytes", byte[].class).invoke(null, (Object)bytes));
    }

    boolean finished() throws Exception {
        boolean closed = (boolean)manager.getMethod("E").invoke(host);
        require(empty == (closed ? 1 : 0) && released == empty);
        return closed;
    }

    @Override public void close() {
        worker.shutdownNow();
    }
}
