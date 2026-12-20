// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.os.Handler;
import android.os.Looper;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONObject;

/** Test X300 VivoShare's callback and cache in process, without starting any services. */
final class VivoShareCandidate {
    private static final String BASE = "com.vivo.share.connect.";
    private static final String SDK = "com.vivo.connect.discovery.";

    static void check(ClassLoader share, String validatedResponse) throws Exception {
        JSONObject response = new JSONObject(validatedResponse);
        String id = response.getString("deviceId");
        String name = response.getString("deviceName");
        String ip = "192.0.2.8";
        if (!VivoPair.ID.equals(id) || !"anDrop".equals(name)
                || !"com.vivo.share.CONNECT_PC".equals(response.getString("serviceRecord")))
            throw new AssertionError("unexpected PC fixture");

        // Simulate the SDK boundary, with no account match. The radio, scanner
        // and Binder would have to deliver this event on a physical phone.
        Class<?> info = VivoPair.checked(share, SDK + "ScanInfo");
        Class<?> builder = VivoPair.checked(share, SDK + "ScanInfo$a");
        Object item = builder.getConstructor().newInstance();
        builder.getMethod("c", String.class).invoke(item, name);
        builder.getMethod("g", String.class).invoke(item, ip);
        builder.getMethod("b", String.class).invoke(item, id);
        builder.getMethod("k", String.class).invoke(item, response.getString("serviceRecord"));
        builder.getMethod("b", boolean.class).invoke(item, false);
        Object scan = builder.getMethod("a").invoke(item);
        if (!Boolean.FALSE.equals(info.getMethod("isSameOpenId").invoke(scan)))
            throw new AssertionError("unexpected owner");

        Class<?> service = VivoPair.checked(share, BASE + "connectbase.ConnectBaseService");
        Object target = service.getConstructor().newInstance();
        var init = VivoPair.checked(share, service.getName() + "$b").getDeclaredConstructor(service);
        init.setAccessible(true);
        Object callback = init.newInstance(target);
        var deliver = VivoPair.checked(share, SDK + "ScanCallback").getMethod("onFound", String.class, info);
        Class<?> device = VivoPair.checked(share, BASE + "Device");
        Class<?> cache = VivoPair.checked(share, BASE + "c");
        Object store = cache.getConstructor(Handler.class).newInstance(new Handler(Looper.getMainLooper()));
        List<Object> events = new ArrayList<>();
        // The two calls mirror ShareLinkService's in-process handoff. No IPC.
        Class<?> listener = VivoPair.checked(share, BASE + "c$b");
        cache.getMethod("r", listener).invoke(store, Proxy.newProxyInstance(share, new Class<?>[]{listener},
                (obj, method, args) -> {
                    if (!"onDeviceMatch".equals(method.getName())) throw new AssertionError();
                    events.add(args[0]);
                    return null;
                }));
        Class<?> observer = VivoPair.checked(share, BASE + "connectbase.a");
        service.getMethod("g0", observer).invoke(target, Proxy.newProxyInstance(share, new Class<?>[]{observer},
                (obj, method, args) -> {
                    if (!"onDeviceMatch".equals(method.getName())) throw new AssertionError();
                    cache.getMethod("o", device).invoke(store, args[0]);
                    return null;
                }));
        deliver.invoke(callback, id.substring(0, 11), scan);
        if (!events.isEmpty()) throw new AssertionError("short PC ID");
        deliver.invoke(callback, id, scan);
        deliver.invoke(callback, id, scan);
        String normalized = "02:aa:bb:cc:dd:ee";
        Object peer = cache.getMethod("f", String.class).invoke(store, normalized);
        if (events.size() != 1 || peer == null || events.get(0) != peer
                || !name.equals(device.getMethod("F").invoke(peer))
                || !normalized.equals(device.getMethod("D").invoke(peer))
                || !ip.equals(device.getMethod("G").invoke(peer))
                || !Integer.valueOf(4).equals(device.getMethod("K").invoke(peer))
                || !Boolean.FALSE.equals(device.getMethod("R").invoke(peer)))
            throw new AssertionError("PC candidate");
        for (int feature : new int[]{0, 3}) {
            List<?> peers = (List<?>) cache.getMethod("h", int.class).invoke(store, feature);
            if (peers.size() != 1 || peers.get(0) != peer) throw new AssertionError("feature list");
        }
    }
}
