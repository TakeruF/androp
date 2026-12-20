// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.net.nsd.NsdServiceInfo;
import android.os.Bundle;
import android.os.ParcelUuid;
import android.os.Parcelable;
import java.io.ByteArrayOutputStream;
import java.lang.reflect.Proxy;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/** Fixed, in-memory probes for the two pinned APKs. No radio or NetBus service.
 * The native bridge from advertisements to RemoteDevice is explicitly modelled.
 */
final class MiCandidate {
    private static final String NETBUS = "com.xiaomi.continuity.netbus.";
    private static final String DEVICE = "com.miui.mishare.RemoteDevice";

    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private static byte[] ble(ClassLoader dex, MessageDigest digest) throws Exception {
        // CBUUID display order: common header, short type 2, padding, length.
        byte[] payload = {0, 0, 14, 1, 2, 3, 4, 0x11, 1, (byte)0xf5, 0, 0, 0, 0, 0, 0x78};
        byte[] raw = new byte[30];
        ByteBuffer out = ByteBuffer.wrap(raw);
        out.put(new byte[]{2, 1, 6, 3, 3, 0x66, (byte)0xfc, 17, 7});
        for (int i = 15; i >= 0; --i) out.put(payload[i]);
        out.put(new byte[]{4, 9, 'L', 'a', 'b'});
        Class<?> scanner = dex.loadClass("com.wrapper.ble.BackgroundScannerScanRecord");
        Object parsed = scanner.getMethod("parseFromBytes", byte[].class).invoke(null, raw);
        require("Lab".equals(scanner.getMethod("getDeviceName").invoke(parsed)));
        List<?> uuids = (List<?>)scanner.getMethod("getServiceUuids").invoke(parsed);
        require(uuids.size() == 2 && ParcelUuid.fromString("0000fc66-0000-1000-8000-00805f9b34fb")
                .equals(uuids.get(0)));
        byte[] bytes = (byte[])dex.loadClass("com.wrapper.btcommon.BtUtils")
                .getMethod("asBytes", java.util.UUID.class)
                .invoke(null, ((ParcelUuid)uuids.get(1)).getUuid());
        require(Arrays.equals(bytes, payload));
        MiFileSend.fingerprint(digest, raw);
        return bytes;
    }

    private static byte[] mdns(MessageDigest digest) {
        // Android value container only. No NsdManager, registration or lookup.
        byte[] body = {0, 0, 14, 1, 2, 3, 4, 1, 1, (byte)0x80, 10, 3, 1, 0x12, 0x34, 0x25, 1, 1};
        NsdServiceInfo info = new NsdServiceInfo();
        info.setServiceType("_lyra-mdns._udp.");
        info.setAttribute("AppData", Base64.getEncoder().encodeToString(body));
        info.setAttribute("MediumType", "128");
        info.setAttribute("CH", "2");
        info.setAttribute("TS", "3");
        ByteArrayOutputStream txt = new ByteArrayOutputStream();
        for (String key : new String[]{"AppData", "MediumType", "CH", "TS"}) {
            byte[] prefix = (key + "=").getBytes(StandardCharsets.US_ASCII);
            byte[] value = info.getAttributes().get(key);
            txt.write(prefix.length + value.length);
            txt.write(prefix, 0, prefix.length);
            txt.write(value, 0, value.length);
        }
        MiFileSend.fingerprint(digest, txt.toByteArray());
        byte[] data = Base64.getDecoder().decode(info.getAttributes().get("AppData"));
        require(Arrays.equals(data, body));
        return data;
    }

    // Model only the relevant fields of u1.b0.a. Its full application path
    // looks up the local user and nickname database, which are out of scope.
    private static Object remote(ClassLoader apk, Object info, String localUid, boolean expected)
            throws Exception {
        Class<?> data = info.getClass();
        String uid = (String)data.getMethod("getUidHash").invoke(info);
        boolean same = (boolean)apk.loadClass("d2.i").getMethod("L", String.class, String.class)
                .invoke(null, localUid, uid);
        require(same == expected);
        return device(apk, info, same);
    }

    static Object device(ClassLoader apk, Object info, boolean same) throws Exception {
        Class<?> data = info.getClass();
        Bundle fields = new Bundle();
        fields.putBoolean("connection_lyra", true);
        fields.putBoolean("sameAccount", same);
        fields.putBoolean("global_device", same);
        fields.putString("nickname", (String)data.getMethod("getDeviceName").invoke(info));
        fields.putInt("discover_source", 3);
        fields.putParcelable("discover_source_v2", (Parcelable)apk.loadClass("com.miui.mishare.DiscoverSource")
                .getConstructor(int.class, String.class).newInstance(3, "00270525"));
        fields.putString("service_id", "00270525");
        fields.putInt("key_device_type", (int)data.getMethod("getDeviceType").invoke(info));
        fields.putInt("key_discovery_medium_type", (int)data.getMethod("getDiscoveryMediumTypes").invoke(info));
        Class<?> builder = apk.loadClass(DEVICE + "$Builder");
        Object input = builder.getConstructor().newInstance();
        builder.getMethod("setDeviceId", String.class).invoke(input, data.getMethod("getDeviceId").invoke(info));
        builder.getMethod("putExtras", Bundle.class).invoke(input, fields);
        return builder.getMethod("build").invoke(input);
    }

    private static void candidates(ClassLoader apk, MiDiscovery discovery, int type, String id) throws Exception {
        Class<?> target = apk.loadClass("u1.f");
        Class<?> listener = apk.loadClass("u1.s");
        AtomicInteger updates = new AtomicInteger();
        Object sink = Proxy.newProxyInstance(apk, new Class<?>[]{listener}, (proxy, method, args) -> {
            require("j".equals(method.getName()));
            updates.incrementAndGet();
            return null;
        });
        var ctor = target.getDeclaredConstructor(String.class, listener, apk.loadClass(NETBUS + "NetBusManager"),
                apk.loadClass("u1.c0"), AtomicBoolean.class);
        ctor.setAccessible(true);
        Object receiver = ctor.newInstance("00270525", sink, null, null, new AtomicBoolean());
        var invalid = apk.loadClass("u1.w").getDeclaredMethod("e", int.class, int.class);
        invalid.setAccessible(true);
        require(Boolean.TRUE.equals(invalid.invoke(receiver, type, 0)));
        require(Boolean.TRUE.equals(invalid.invoke(receiver, 21, 0x20000)));
        require(Boolean.FALSE.equals(invalid.invoke(receiver, 21, 4)));
        Class<?> device = apk.loadClass(DEVICE);
        var receive = target.getDeclaredMethod("m", device, apk.loadClass(NETBUS + "DiscoveryData"));
        receive.setAccessible(true);
        var basic = apk.loadClass("d2.i").getMethod("Z", device);
        int expected = 0;
        String[][] uids = {{null, null}, {"", ""}, {"0000", "0000"}, {"aaaa", "bbbb"}, {"aaaa", "aaaa"}};
        for (int medium : new int[]{0, 0x20000, 0x20004, 4, 2, 6}) {
            for (String[] uid : uids) {
                Object info = discovery.replay(id, type, medium, uid[1]);
                Object mac = remote(apk, info, uid[0], "aaaa".equals(uid[1]));
                require(Boolean.valueOf(medium == 0).equals(invalid.invoke(receiver, type, medium)));
                receive.invoke(receiver, mac, null);
                if (medium != 0) expected++;
                require(updates.get() == expected);
                require(Boolean.valueOf(medium != 0 && (medium & 4) == 0).equals(basic.invoke(null, mac)));
            }
        }
        var bleOnly = apk.loadClass("d2.i").getMethod("e", device);
        var xiaomiOnly = apk.loadClass("d2.i").getMethod("U", device);
        // One synthetic peer per Mac type. Disappearance of either BLE mode
        // clears both BLE flags in the two native discovery maps.
        for (int model = 13; model <= 17; model++) {
            String peer = String.format("%08x", 0x1020300 + model);
            boolean first = true;
            for (int mask : new int[]{0x20000, 0x20004, 0x20006, 4, 0x20004, 0x20000}) {
                Object info = discovery.dispatch(first ? MiDiscovery.FOUND : MiDiscovery.CHANGED,
                        peer, model, mask, null);
                first = false;
                Object mac = remote(apk, info, null, false);
                receive.invoke(receiver, mac, null);
                require(updates.get() == ++expected);
                require(Boolean.FALSE.equals(xiaomiOnly.invoke(null, mac)));
                require(Boolean.valueOf((mask & 4) == 0).equals(basic.invoke(null, mac)));
                require(Boolean.valueOf((mask & 4) == 0).equals(bleOnly.invoke(null, mac)));
            }
            discovery.dispatch(MiDiscovery.LOST, peer, model, 0x20000, null);
        }
    }

    private static void options(ClassLoader apk, ClassLoader connect) throws Exception {
        Class<?> mode = apk.loadClass("com.xiaomi.miexpress.channel.ExpressChannelTransMode");
        var create = apk.loadClass("J1.s").getDeclaredMethod("K", int.class, mode, int.class);
        create.setAccessible(true);
        Object none = mode.getField("TransNone").get(null);
        String[] names = {"IMAC", "MACBOOK", "MAC_STUDIO", "MAC_MINI", "MAC_PRO"};
        for (int type = 13; type <= 17; type++) {
            for (ClassLoader loader : new ClassLoader[]{apk, connect}) {
                Class<?> devices = loader.loadClass(NETBUS + "DeviceType");
                Object model = devices.getField(names[type - 13]).get(null);
                require(((Enum<?>)model).ordinal() == type);
            }
            for (int medium : new int[]{32, 128}) {
                Parcelable settings = (Parcelable)create.invoke(null, medium, none, type);
                MiDiscovery.channel(connect, settings, medium, medium == 32 ? 75000 : 15000);
            }
        }
    }

    static String check(Context context, ClassLoader apk) {
        String stage = "ble";
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            ClassLoader dex = FormatFixture.load(context, 8759456,
                    "33af1d0f03dae934131e4e95439eba2cf21633610e40d485c2b381128a18407e");
            byte[] primary = ble(dex, digest);
            stage = "mdns";
            byte[] lan = mdns(digest);
            require(Arrays.equals(primary, 2, 7, lan, 2, 7));
            String id = String.format("%08x", ByteBuffer.wrap(lan).getInt(3));
            stage = "discovery_options";
            MiDiscovery.options(apk, dex);
            for (boolean v2 : new boolean[]{false, true}) {
                stage = v2 ? "aidl_v2" : "aidl_v1";
                MiDiscovery discovery = new MiDiscovery(dex, apk, v2);
                discovery.replay(id, primary[2], 4, null);
                stage = v2 ? "candidate_v2" : "candidate_v1";
                candidates(apk, discovery, primary[2], id);
            }
            stage = "options";
            options(apk, dex);
            stage = "legacy";
            require(MiFileSend.check(apk).equals("request13_reject1_accept0_tag7_done_wifi_truncated"));
            stage = "control";
            MiFileSend.checkDirections(apk, digest);
            stage = "fingerprint";
            // xiaomi_fixture.fingerprint(), including two records and ten frames.
            StringBuilder hex = new StringBuilder();
            for (byte b : digest.digest()) hex.append(String.format("%02x", b & 255));
            require("baddeed01b04e919396c62de1863c39f61ff953bdb97173721e346ea9a23597b".contentEquals(hex));
            return "mac_models_ble_mdns_change_aidl_1_2_account_wlan_p2p_both";
        } catch (Exception | LinkageError | AssertionError failure) {
            Throwable root = failure.getCause() == null ? failure : failure.getCause();
            return "failed_" + stage + "_" + root.getClass().getSimpleName();
        }
    }

    private MiCandidate() {}
}
