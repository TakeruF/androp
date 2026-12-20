// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.os.ParcelUuid;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.BitSet;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

/** Pure helpers of one SHA-pinned MiShare APK in a disposable guest only.
 * No NetBus service, registration, discovery request, account or peer.
 */
final class MiApple {
    private static final String NETBUS = "com.xiaomi.continuity.netbus.";

    static String check(ClassLoader apk) throws Exception {
        Class<?> manager = apk.loadClass(NETBUS + "NetBusManager");
        Class<?> callbacks = apk.loadClass("u1.c0");
        Class<?> discovery = apk.loadClass("u1.v$d");
        var ctor = discovery.getDeclaredConstructor(apk.loadClass("u1.v"), String.class,
                manager, AtomicBoolean.class, AtomicBoolean.class, callbacks);
        ctor.setAccessible(true);
        Object test = ctor.newInstance(null, "00270525", null, new AtomicBoolean(),
                new AtomicBoolean(), null);
        var media = discovery.getDeclaredMethod("g");
        media.setAccessible(true);
        if (!Integer.valueOf(0x20006).equals(media.invoke(test))) return "failed_media";

        // Test the callback side independently. These fields are already
        // decoded when they arrive. No raw BLE packet is passed to BitSet.
        Class<?> receiver = apk.loadClass("u1.f");
        var receiverCtor = receiver.getDeclaredConstructor(String.class, apk.loadClass("u1.s"),
                manager, callbacks, AtomicBoolean.class);
        receiverCtor.setAccessible(true);
        Object target = receiverCtor.newInstance("00270525", null, null, null, new AtomicBoolean());
        var read = receiver.getDeclaredMethod("n", apk.loadClass(NETBUS + "DiscoveryData"));
        read.setAccessible(true);
        Class<?> builder = apk.loadClass(NETBUS + "DiscoveryData$Builder");
        Object input = builder.getConstructor().newInstance();
        builder.getMethod("setData", byte[].class).invoke(input, new byte[]{1, 2});
        Object data = builder.getMethod("build").invoke(input);
        BitSet expected = new BitSet();
        expected.set(0);
        expected.set(9);
        if (!expected.equals(read.invoke(target, data))) return "failed_bits";
        return "media_20006_bits_0_9";
    }

    // Accept only the two fixed netsim samples. This exercises UUID byte order,
    // not the native NetBus service, authentication or peer discovery.
    static String verifyRecord(Context context, String value, byte[] name, byte[] raw) throws Exception {
        byte[] expected = new byte[16];
        boolean split = "01020304-0506-0708-090a-0b0c0d0e0f21".equals(value);
        if (!split && !"01020304-0506-0708-0900-000000000048".equals(value))
            throw new IllegalArgumentException();
        if (!Arrays.equals(name, (split ? "EBES" : "Lab").getBytes(StandardCharsets.US_ASCII))) throw new IllegalArgumentException();
        for (int i = 0; i < (split ? 15 : 9); i++) expected[i] = (byte)(i + 1);
        expected[15] = split ? (byte)0x21 : (byte)0x48;
        // Validate the entire synthetic air record before giving it to the
        // background scanner's pure parser. Android may append zeroes.
        int length = 27 + name.length;
        if (raw == null || raw.length < length || raw.length > 256) throw new IllegalArgumentException();
        byte[] fixture = new byte[raw.length];
        byte[] flags = {2, 1, 6, 3, 3, 0x66, (byte)0xfc, 17, 7};
        System.arraycopy(flags, 0, fixture, 0, flags.length);
        for (int i = 0; i < 16; i++) fixture[9 + i] = expected[15 - i];
        fixture[25] = (byte)(1 + name.length);
        fixture[26] = 9;
        System.arraycopy(name, 0, fixture, 27, name.length);
        if (!Arrays.equals(raw, fixture)) throw new IllegalArgumentException("record");
        ClassLoader apk = FormatFixture.load(context, 8759456,
                "33af1d0f03dae934131e4e95439eba2cf21633610e40d485c2b381128a18407e");
        Class<?> scanner = apk.loadClass("com.wrapper.ble.BackgroundScannerScanRecord");
        Object record = scanner.getMethod("parseFromBytes", byte[].class).invoke(null, raw);
        if (record == null || !new String(name, StandardCharsets.US_ASCII)
                .equals(scanner.getMethod("getDeviceName").invoke(record))) throw new AssertionError("name");
        List<?> services = (List<?>)scanner.getMethod("getServiceUuids").invoke(record);
        ParcelUuid marker = ParcelUuid.fromString("0000fc66-0000-1000-8000-00805f9b34fb");
        if (services == null || !services.equals(Arrays.asList(marker, ParcelUuid.fromString(value))))
            throw new AssertionError("services");
        ParcelUuid variable = (ParcelUuid)services.get(1);
        byte[] actual = (byte[])apk.loadClass("com.wrapper.btcommon.BtUtils")
                .getMethod("asBytes", java.util.UUID.class).invoke(null, variable.getUuid());
        if (!Arrays.equals(actual, expected)) throw new AssertionError();
        checkCombined(scanner, raw, name, marker, variable);
        return "mi_apple_record";
    }

    // The Mac logged the lab UUID and anDrop's 8881 together. Feed the
    // background parser both field orders as synthetic Android scan records.
    // This checks order preservation only, not the foreground native callback.
    private static void checkCombined(Class<?> scanner, byte[] verified, byte[] name,
                                      ParcelUuid marker, ParcelUuid variable) throws Exception {
        ParcelUuid other = ParcelUuid.fromString("00008881-0000-1000-8000-00805f9b34fb");
        byte[] shorts = {5, 3, 0x66, (byte)0xfc, (byte)0x81, (byte)0x88};
        for (boolean longFirst : new boolean[]{false, true}) {
            // 27 bytes of advertising fields followed by the local name from
            // the scan response. Never send these combined fixtures over BLE.
            ByteBuffer input = ByteBuffer.allocate(29 + name.length).put(verified, 0, 3);
            if (longFirst) input.put(verified, 7, 18).put(shorts);
            else input.put(shorts).put(verified, 7, 18);
            input.put(verified, 25, 2 + name.length);
            Object record = scanner.getMethod("parseFromBytes", byte[].class).invoke(null, input.array());
            List<ParcelUuid> expected = longFirst ? Arrays.asList(variable, marker, other)
                                                  : Arrays.asList(marker, other, variable);
            if (!expected.equals(scanner.getMethod("getServiceUuids").invoke(record))
                    || !new String(name, StandardCharsets.US_ASCII)
                            .equals(scanner.getMethod("getDeviceName").invoke(record)))
                throw new AssertionError("combined");
        }
    }
    private MiApple() {}
}
