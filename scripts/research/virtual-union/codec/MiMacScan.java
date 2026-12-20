// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanResult;
import android.os.Parcel;
import android.os.ParcelUuid;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.UUID;

/** Offline check of MiShare's ScanRecord assumptions. No scan or connection.
 * These are candidate OS layouts, not claims about the Mac controller. */
final class MiMacScan {
    private static final UUID SERVICE = UUID.fromString("00003331-0000-1000-8000-008123456789");

    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private static ScanResult parse(byte[] raw) {
        Parcel p = Parcel.obtain();
        try {
            p.writeInt(0);
            p.writeInt(1);
            p.writeByteArray(raw);
            p.writeInt(-47);
            p.writeLong(1L);
            for (int n : new int[]{0x13, 1, 0, 255, 127, 0}) p.writeInt(n);
            p.setDataPosition(0);
            ScanResult scan = ScanResult.CREATOR.createFromParcel(p);
            require(scan.getScanRecord() != null && Arrays.equals(raw, scan.getScanRecord().getBytes()));
            BluetoothDevice fixture = BluetoothAdapter.getDefaultAdapter().getRemoteDevice("02:00:00:00:00:43");
            return new ScanResult(fixture, scan.getScanRecord(), -47, 1L);
        } finally {
            p.recycle();
        }
    }

    private static byte[] record(String localName, boolean pad) {
        ByteBuffer buffer = ByteBuffer.allocate(62).order(ByteOrder.LITTLE_ENDIAN);
        buffer.put(new byte[]{2,1,6,3,3,(byte)0x81,(byte)0x88,17,7});
        buffer.putLong(SERVICE.getLeastSignificantBits()).putLong(SERVICE.getMostSignificantBits());
        require(buffer.position() == 25);
        byte[] text = localName.getBytes(StandardCharsets.US_ASCII);
        require(text.length <= 29);
        buffer.put((byte)(text.length + 1)).put((byte)9).put(text);
        return pad ? buffer.array() : Arrays.copyOf(buffer.array(), buffer.position());
    }

    /** One 128-bit UUID, with the local name either contiguous or in a
     * separate 31-byte scan response. MiShare reads the raw 62-byte record
     * even if Android's AD parser stops at the first zero in the primary. */
    private static void dedicated(Class<?> model, ScanFilter filter, boolean split,
                                  String suffix, String expectedName, int version) throws Exception {
        ByteBuffer bytes = ByteBuffer.allocate(62).order(ByteOrder.LITTLE_ENDIAN);
        bytes.put(new byte[]{2, 1, 6, 17, 7});
        bytes.putLong(SERVICE.getLeastSignificantBits()).putLong(SERVICE.getMostSignificantBits());
        require(bytes.position() == 21);
        if (split) bytes.position(31);
        byte[] name = ("anDrop--1234anDrop1234" + suffix).getBytes(StandardCharsets.US_ASCII);
        require(name.length <= 29);
        bytes.put((byte)(name.length + 1)).put((byte)(suffix.isEmpty() ? 8 : 9)).put(name);
        ScanResult scan = parse(bytes.array());
        require(filter.matches(scan) && scan.getScanRecord().getServiceUuids().size() == 1);
        require(scan.getScanRecord().getServiceData().isEmpty());
        Object device = model.getMethod("fromScanResult", ScanResult.class).invoke(null, scan);
        require(device != null);
        require("31323334".equals(model.getMethod("getDeviceId").invoke(device)));
        require(expectedName.equals(model.getMethod("getNickName").invoke(device)));
        require((byte)model.getMethod("getVersion").invoke(device) == version);
        require((int)model.getMethod("getManufactureCode").invoke(device) == (split ? 0 : 0x61));
        require((int)model.getMethod("getDeviceCode").invoke(device) == (split ? 0x616e : 0x3334));
        for (String flag : new String[]{"isNickNameHasMore", "isSupport5gBand", "isSupportLyraNetWorking",
                                        "isSupportLyraScan", "isTurboModeEnabled"}) {
            require(Boolean.FALSE.equals(model.getMethod(flag).invoke(device)));
        }
    }

    static String check(ClassLoader loader) throws Exception {
        Class<?> model = loader.loadClass("com.miui.mishare.connectivity.ble.central.MiBleDevice");
        require(model.getClassLoader() == loader);
        ScanFilter filter = new ScanFilter.Builder().setServiceUuid(new ParcelUuid(SERVICE)).build();
        for (boolean pad : new boolean[]{false, true}) {
            for (String local : new String[]{"ab12cdBMac", "ab12cdBanDrop-1234MacBook"}) {
                ScanResult scan = parse(record(local, pad));
                require(filter.matches(scan) && scan.getScanRecord().getServiceData().isEmpty());
                Object device = model.getMethod("fromScanResult", ScanResult.class).invoke(null, scan);
                if (!pad) {
                    require(device == null);
                    continue;
                }
                require(device != null);
                String name = (String)model.getMethod("getNickName").invoke(device);
                String id = (String)model.getMethod("getDeviceId").invoke(device);
                boolean clipped = local.length() < 18;
                require((clipped ? "" : "MacBook").equals(name));
                require((clipped ? "0000" : "31323334").equals(id));
            }
        }
        dedicated(model, filter, false, "Studio", "Studio", 0);
        dedicated(model, filter, true, "Studio", "anDrop1234Studio", 0);
        // A seventh byte fits in the AD field, but overlaps the version byte
        // at raw index 61 when the controller pads the primary to 31 bytes.
        dedicated(model, filter, false, "MacBook", "MacBook", 0);
        dedicated(model, filter, true, "MacBook", "anDrop1234MacBoo", 'k');
        dedicated(model, filter, false, "", "", 0);
        dedicated(model, filter, true, "", "anDrop1234", 0);
        return "mi_uuid_name_short_rejected_padded_empty_or_named";
    }
}
