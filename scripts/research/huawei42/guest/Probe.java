// SPDX-License-Identifier: GPL-3.0-only
package local.androp.share42;

import android.app.Activity;
import android.os.Bundle;
import b.a.b.d.c;
import com.huawei.nearby.controller.CoapStore;
import com.huawei.nearbysdk.CandidateCallback;
import java.io.InputStream;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.util.BitSet;
import ohos.softbus.discovery.environment.EnvironmentManager;
import org.json.JSONObject;

public final class Probe extends Activity {
    private final StringBuilder results = new StringBuilder();
    private static final String BASE = "ohos.softbus.discovery.protocol.";

    private void check(String label, JSONObject packet, String extension, boolean localGood,
                       boolean withIp, String expected) throws Exception {
        check(label, packet, extension, localGood, withIp, expected, null);
    }

    private Object check(String label, JSONObject packet, String extension, boolean localGood,
                         boolean withIp, String expected, JSONObject parsedReserved) throws Exception {
        // Reproduce only the native adapter's boundary. The guest has no Wi-Fi or LAN.
        JSONObject info = parsedReserved;
        if (info == null) {
            info = new JSONObject();
            if (withIp) info.put("wifiIpAddr", packet.getString("wlanIp"));
            if (extension != null && extension.getBytes(StandardCharsets.UTF_8).length < 128) {
                info.put("extendServiceData", extension);
            }
        }
        Class<?> fields = Class.forName(BASE + "discstructure.CoapFieldStructure");
        Class<?> base = Class.forName(BASE + "discstructure.DiscStructure");
        Object data = fields.getConstructor(int.class).newInstance(2001);
        fields.getMethod("setReservedInfo", String.class).invoke(data, info.toString());
        fields.getMethod("setDeviceName", String.class).invoke(data, packet.getString("devicename"));
        fields.getMethod("setDeviceId", String.class).invoke(data, packet.getString("deviceId"));
        fields.getMethod("setDeviceType", int.class).invoke(data, packet.getInt("type"));
        Class<?> parser = Class.forName(BASE + "format.product.share.a");
        EnvironmentManager.good = localGood;
        c.failure = "unknown";
        Object device = parser.getMethod("f", base).invoke(parser.getConstructor().newInstance(), data);
        Object peer = null;
        String outcome = c.failure;
        if (device != null) {
            var get = base.getMethod("getString", String.class);
            var getInt = base.getMethod("getInt", String.class);
            // DiscStructure.getString returns "" for absent fields. The next
            // layer actually uses Bundle.getString, which returns null.
            Bundle bundle = (Bundle) base.getMethod("getAllValue").invoke(device);
            String summary = bundle.getString("SUMMARY");
            if (!"COAP".equals(get.invoke(device, "DISCOVERY_TYPE"))
                    || !packet.getString("wlanIp").equals(get.invoke(device, "WIFI_IP_ADDRESS"))
                    || !packet.getString("devicename").equals(get.invoke(device, "DEVICE_NAME"))
                    || !packet.getString("deviceId").equals(get.invoke(device, "DEVICE_ID"))
                    || !Integer.valueOf(9).equals(getInt.invoke(device, "NEARBY_VERSION"))) {
                throw new AssertionError(label + " fields");
            }
            Class<?> model = Class.forName("com.huawei.nearby.m.b");
            Object candidate = model.getConstructor(String.class).newInstance(get.invoke(device, "DEVICE_ID"));
            model.getMethod("o", String.class).invoke(candidate, summary);
            model.getMethod("j", String.class).invoke(candidate, bundle.getString("DEVICE_NAME"));
            model.getMethod("m", int.class).invoke(candidate, bundle.getInt("NEARBY_VERSION"));
            model.getMethod("k", int.class).invoke(candidate, getInt.invoke(device, "DEVICE_TYPE"));
            model.getMethod("p", String.class).invoke(candidate, bundle.getString("WIFI_IP_ADDRESS"));
            if (!Integer.valueOf(3).equals(model.getMethod("e").invoke(candidate))) {
                throw new AssertionError(label + " PC type");
            }
            peer = register(device, model, candidate, summary);
            outcome = peer == null ? "missing-store-key" : "coap-pc";
        }
        if (!expected.equals(outcome)) throw new AssertionError(label + " got " + outcome);
        results.append(label).append(" -> ").append(outcome).append('\n');
        return peer;
    }

    // Same calls as PublishAdapterCallback.transformToCoap. Check the actual
    // DeviceStore map in memory, without calling the surrounding system service.
    private Object register(Object device, Class<?> model, Object candidate, String summary) throws Exception {
        Class<?> inner = Class.forName("com.huawei.nearby.controller.e");
        Class<?> store = Class.forName("com.huawei.nearby.controller.d");
        Object peer;
        try {
            peer = inner.getMethod("a", model).invoke(null, candidate);
        } catch (java.lang.reflect.InvocationTargetException error) {
            Throwable cause = error.getCause();
            if (summary == null && cause instanceof NullPointerException) {
                for (StackTraceElement frame : cause.getStackTrace()) {
                    if (frame.getClassName().equals(store.getName()) && frame.getMethodName().equals("g")) {
                        return null;
                    }
                }
            }
            throw error;
        }
        if (summary == null || !summary.matches("[0-9A-F]{40}")
                || !summary.equals(device.getClass().getMethod("getString", String.class).invoke(device, "Key"))
                || ((byte[]) model.getMethod("a").invoke(candidate)).length != 20) {
            throw new AssertionError("summary shape");
        }
        store.getMethod("a", String.class).invoke(null, summary);
        if (!Boolean.TRUE.equals(store.getMethod("b", inner).invoke(null, peer))
                || store.getMethod("g", String.class).invoke(null, summary) != peer) {
            throw new AssertionError("store");
        }
        return peer;
    }

    private Object lookup(String summary) throws Exception {
        return Class.forName("com.huawei.nearby.controller.d").getMethod("g", String.class)
                .invoke(null, summary);
    }

    private static Object read(Object value, String method) throws Exception {
        return value.getClass().getMethod(method).invoke(value);
    }

    private Object selectedCoapModel(Object row) throws Exception {
        Object displayed = read(row, "getNearbyDevice");
        String summary = (String) read(displayed, "getSummary");
        Class<?> store = Class.forName("com.huawei.nearby.controller.d");
        // Exercise the same CoAP membership and lookup calls as NearbyController.s.
        if (!Boolean.TRUE.equals(store.getMethod("d", String.class).invoke(null, summary))) {
            throw new AssertionError("selected row has no CoAP record");
        }
        return read(lookup(summary), "l");
    }

    private Object deliverCandidate(Object peer, JSONObject found, JSONObject reserved) throws Exception {
        Object stored = read(peer, "l");
        String summary = (String) read(stored, "h");
        BitSet discovery = CoapStore.discoveryType(summary);
        if (!BitSet.valueOf(new byte[]{2}).equals(discovery)) throw new AssertionError("CoAP only");
        Object row = CandidateCallback.deliver(summary, (String) read(stored, "b"),
                (String) read(stored, "c"), (int) read(stored, "e"), (int) read(stored, "f"), discovery);
        // ShareDiscAdapter reads this model's deviceId for HwConnection.connectDevice.
        if (selectedCoapModel(row) != stored
                || !found.getString("deviceId").equals(read(stored, "b"))
                || !found.getString("name").equals(read(row, "getBtName"))
                || !reserved.getString("wifiIpAddr").equals(read(stored, "i"))) {
            throw new AssertionError("CoAP row to stored destination");
        }
        return row;
    }

    private void runCases() throws Exception {
        JSONObject packets;
        try (InputStream in = getAssets().open("packets.json")) {
            packets = new JSONObject(new String(in.readAllBytes(), StandardCharsets.UTF_8));
        }
        JSONObject p = packets.getJSONObject("publish");
        String extension = p.getString("extendServiceData");
        String old = "osType:2,nbVer:9,rssi:-58,abl:8";
        check("14027", p, old, true, true, "missing-store-key");
        check("remove-summary-only", p, extension.replaceFirst("summary:[0-9A-F]{40},", ""), true, true, "missing-store-key");
        check("add-summary-only", p, extension.split(",")[0] + "," + old, true, true, "coap-pc");
        String[] parts = extension.split(",", 2);
        if (parts.length != 2 || !parts[0].matches("summary:[0-9A-F]{40}"))
            throw new AssertionError("fixture shape");
        String key = parts[0].substring(8);
        Object advertised = null;
        boolean reused = true;
        for (String label : new String[]{"publish", "reply", "query"}) {
            JSONObject current = packets.getJSONObject(label);
            if (!extension.equals(current.getString("extendServiceData"))) throw new AssertionError(label);
            if (!p.getString("deviceId").equals(current.getString("deviceId")))
                throw new AssertionError("fixture identity");
            check(label, current, extension, true, true, "coap-pc");
            Object stored = lookup(key);
            if (stored == null) throw new AssertionError("candidate absent");
            if ("publish".equals(label)) advertised = stored;
            else reused &= stored == advertised;
        }
        check("missing-ip", p, extension, true, false, "json");
        check("missing-extension", p, null, true, true, "json");
        check("bad-local-link", p, extension, false, true, "local");
        check("rssi-65", p, extension + ",rssi:-65", true, true, "peer");
        check("rssi-64", p, extension + ",rssi:-64", true, true, "coap-pc");
        check("unknown-rssi", p, extension + ",rssi:-127", true, true, "coap-pc");
        results.append("roles=").append(reused ? "same" : "changed").append('\n');

        if (packets.has("public_reference")) {
            JSONObject cases = packets.getJSONObject("public_reference");
            Object firstRow = null;
            Object latestModel = null;
            for (String label : new String[]{"unicode", "unicode-limit", "missing-extension"}) {
                JSONObject found = cases.getJSONObject(label);
                JSONObject reserved = found.getJSONObject("reservedInfo");
                JSONObject adapter = new JSONObject();
                adapter.put("wlanIp", reserved.getString("wifiIpAddr"));
                adapter.put("devicename", found.getString("name"));
                adapter.put("deviceId", found.getString("deviceId"));
                adapter.put("type", found.getInt("deviceType"));
                Object peer = check("public-" + label, adapter, null, true, true,
                        "missing-extension".equals(label) ? "json" : "coap-pc", reserved);
                if ("missing-extension".equals(label)) {
                    if (selectedCoapModel(firstRow) != latestModel) throw new AssertionError("missing extension");
                    continue;
                }
                Object row = deliverCandidate(peer, found, reserved);
                latestModel = selectedCoapModel(row);
                if (firstRow == null) {
                    firstRow = row;
                } else if (selectedCoapModel(firstRow) != latestModel
                        || !read(firstRow, "getAddress").equals(read(row, "getAddress"))
                        || read(firstRow, "getBtName").equals(read(row, "getBtName"))) {
                    throw new AssertionError("renamed candidate lookup");
                }
                results.append("public-").append(label).append(" -> callback-row-coap-destination\n");
            }
            results.append("public-row-lookup=latest; missing-extension=retained\n");
            String publicId = cases.getJSONObject("unicode-limit").getString("deviceId");
            ConnectArguments.check(selectedCoapModel(firstRow), publicId);
            results.append("public-selected-latest -> connect-arguments-parcel\n");

            String otherId = p.getString("deviceId");
            if (publicId.equals(otherId)) throw new AssertionError("distinct fixture IDs");
            ConnectArguments.check(read(lookup(key), "l"), otherId);
            results.append("local-second-id -> connect-arguments-parcel\n");
        }

        // Use the post-control baseline. Missing input and rotation are separate trials.
        Object prior = lookup(key);
        if (prior == null) throw new AssertionError("baseline absent");
        check("omit", p, parts[1], true, true, "missing-store-key");
        Object retained = lookup(key);
        results.append("omit=").append(retained == prior ? "same" : retained == null ? "gone" : "other")
                .append('\n');
        if (retained == null) check("restore", p, extension, true, true, "coap-pc");
        prior = lookup(key);
        String next = (key.startsWith("0") ? "1" : "0") + key.substring(1);
        if (prior == null || lookup(next) != null) throw new AssertionError("rotation baseline");
        check("rotate", p, "summary:" + next + "," + parts[1], true, true, "coap-pc");
        Object fresh = lookup(next);
        Object original = lookup(key);
        if (fresh == null) throw new AssertionError("new candidate absent");
        results.append("rotate=").append(original == null ? "gone" : original == fresh ? "alias"
                : original == prior ? "both" : "other").append('\n');
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        try (PrintWriter log = new PrintWriter(openFileOutput("result", MODE_PRIVATE))) {
            try {
                runCases();
                log.print(results);
                log.println("PASS");
            } catch (Throwable error) {
                log.print(results);
                error.printStackTrace(log);
                log.println("FAIL");
            }
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
        finish();
    }
}
