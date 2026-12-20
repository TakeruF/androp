// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.bluetooth.BluetoothDevice;
import android.bluetooth.le.ScanRecord;
import android.bluetooth.le.ScanResult;
import android.os.ParcelUuid;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Map;

/** Fixed NetSim discovery fixtures, no OS services or customer device data. */
final class HonorApple {
    static String verify(android.content.Context context, ClassLoader loader, byte[] name, ScanResult scan) throws Exception {
        byte[] fixture = {0x7f, 4, 0x17, 1, 0x41, 0x42, 'L', 'a', 'b'};
        if (name != null && name.length == 9 && name[2] == 0x12) fixture[2] = 0x12;
        ParcelUuid service = ParcelUuid.fromString("0000fcf8-0000-1000-8000-00805f9b34fb");
        if (!Arrays.equals(name, fixture) || scan == null || scan.getDevice() == null
                || scan.getScanRecord() == null) throw new IllegalArgumentException();
        ParcelUuid extra = ParcelUuid.fromString("00008881-0000-1000-8000-00805f9b34fb");
        List<ParcelUuid> ids = scan.getScanRecord().getServiceUuids();
        if (!Collections.singletonList(service).equals(ids)
                && !(fixture[2] == 0x12 && (Arrays.asList(service, extra).equals(ids)
                                         || Arrays.asList(extra, service).equals(ids))))
            throw new IllegalArgumentException();
        int type = fixture[2] & 15;
        Class<?> model = loader.loadClass("kx0");
        Class<?> parser = loader.loadClass("h2");
        if (model.getClassLoader() != loader || parser.getClassLoader() != loader)
            throw new IllegalArgumentException();

        // Check the return value separately. S sets IOS before completing validation.
        Object one = model.getConstructor().newInstance();
        if (!Boolean.TRUE.equals(model.getMethod("S", byte[].class, int.class, int.class)
                .invoke(one, name.clone(), 1, name.length))) throw new AssertionError();

        // q populates h2.o before dispatch. No business listener is attached:
        // q catches a missing listener. Only the parsed fields are evidence.
        Object dispatcher = parser.getConstructor(loader.loadClass("bi")).newInstance((Object)null);
        Object record = parser.getField("o").get(null);
        model.getMethod("W", BluetoothDevice.class).invoke(record, scan.getDevice());
        if (model.getMethod("m").invoke(record) != null) throw new IllegalStateException();
        parser.getMethod("q", BluetoothDevice.class, ScanRecord.class)
                .invoke(dispatcher, scan.getDevice(), scan.getScanRecord());
        // classes3.dex, kx0.S: append(int) twice, then append(String).
        // The two ASCII bytes A and B contribute "65" followed by "66".
        String summary = new String(Arrays.copyOf(MessageDigest.getInstance("SHA-256")
                .digest("6566Lab".getBytes(StandardCharsets.US_ASCII)), 6), StandardCharsets.UTF_8);
        if (!summary.equals(model.getMethod("D").invoke(one))) throw new IllegalArgumentException();
        if (!"IOS".equals(model.getMethod("A").invoke(record))
                || !"Lab".equals(model.getMethod("m").invoke(record))
                || !Integer.valueOf(type).equals(model.getMethod("p").invoke(record))
                || !Integer.valueOf(1).equals(model.getMethod("s").invoke(record))
                || !summary.equals(model.getMethod("D").invoke(record))) throw new AssertionError();
        if (model.getMethod("o").invoke(record) != null) throw new IllegalStateException();
        if (type == 2) {
            // Isolate just the construction and field mapping calls from c2.W.
            if (model.getMethod("r").invoke(record) == null) throw new IllegalArgumentException();
            Class<?> device = loader.loadClass("com.hihonor.nearby.controller.InnerNearbyDevice");
            Object candidate = device.getMethod("buildInnerNearbyDevice", String.class).invoke(null, summary);
            model.getMethod("i", device, int.class, int.class).invoke(record, candidate, 1, 1);
            Object ble = device.getMethod("getBleAdvNearbyDevice").invoke(candidate);
            // Version 1 candidates expose normalized type 1, retaining the
            // original device type in the embedded BLE advertisement.
            if (!Integer.valueOf(2).equals(ble.getClass().getMethod("f").invoke(ble)))
                throw new IllegalArgumentException();
            if (!Integer.valueOf(1).equals(device.getMethod("getNearbyVersion").invoke(candidate))
                    || !Integer.valueOf(1).equals(device.getMethod("getDeviceType").invoke(candidate)))
                throw new AssertionError();
            if (!"Lab".equals(device.getMethod("getBtName").invoke(candidate))
                    || !summary.equals(device.getMethod("getSummary").invoke(candidate))
                    || !"IOS".equals(ble.getClass().getMethod("n").invoke(ble)))
                throw new IllegalStateException();
            HonorDispatch.check(context, loader, scan, summary);
            checkTables(loader, device, candidate, model.getMethod("r").invoke(record), summary);
        }
        return "honor_apple_name";
    }

    // Exercise only the in-memory operations. No real publish, account,
    // framework callback or service flags. The fake business supplies metadata.
    private static void checkTables(ClassLoader loader, Class<?> device, Object candidate,
                                    Object key, String summary) throws Exception {
        Class<?> business = loader.loadClass("mb1");
        Class<?> wrapper = loader.loadClass("na2");
        Class<?> kind = loader.loadClass("com.hihonor.nearbysdk.NearbyConfig$BusinessTypeEnum");
        Object data = kind.getField("Data").get(null);
        Object listener = Proxy.newProxyInstance(loader, new Class<?>[]{business}, (proxy, method, args) -> {
            switch (method.getName()) {
                case "getBusinessType": return data;
                case "getBusinessId": return 1;
                case "a": return null;
                default: throw new AssertionError();
            }
        });
        Object cache = wrapper.getConstructor(business).newInstance(listener);
        try {
            wrapper.getMethod("d", device, int.class).invoke(cache, candidate, 1);
            Map<?,?> table = (Map<?,?>)wrapper.getField("f").get(cache);
            Object item = table.get(key);
            if (table.size() != 1 || item == null || item.getClass().getField("a").get(item) != candidate
                    || !Integer.valueOf(1).equals(item.getClass().getMethod("a").invoke(item)))
                throw new IllegalStateException();
        } finally {
            wrapper.getMethod("g").invoke(cache);
        }
        Class<?> store = loader.loadClass("com.hihonor.nearby.controller.DeviceStore");
        if (!Boolean.TRUE.equals(store.getMethod("addDeviceToTable", device).invoke(null, candidate))
                || store.getMethod("getDeviceInTable", String.class).invoke(null, summary) != candidate)
            throw new AssertionError();
    }
}
