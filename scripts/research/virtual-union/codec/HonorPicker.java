// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.os.Parcel;
import android.os.Parcelable;
import android.text.TextUtils;
import dalvik.system.InMemoryDexClassLoader;
import java.nio.ByteBuffer;

/** Isolated HonorShare 17.0.0.24 display helpers. No activities, IPC or device registration. */
final class HonorPicker {
    private static final String SDK = "com.hihonor.nearbysdk.";

    // Model only display-related fields from NearbyController.z (non-MTA).
    // Do not start the controller/service or create a real account or Binder.
    private static Object asShareDevice(ClassLoader nearby, Object pc, Class<?> recipient)
            throws Exception {
        Class<?> type = pc.getClass();
        Class<?> business = nearby.loadClass(SDK + "NearbyConfig$BusinessTypeEnum");
        Class<?> builder = nearby.loadClass(SDK + "NearbyDevice$Builder");
        Object b = builder.getConstructor().newInstance();
        builder.getMethod("withBusinessId", int.class).invoke(b, 1);
        builder.getMethod("withBusinessType", business).invoke(b, business.getField("Data").get(null));
        for (String key : new String[]{"Summary", "BtName"}) {
            builder.getMethod("with" + key, String.class).invoke(b, type.getMethod("get" + key).invoke(pc));
        }
        builder.getMethod("withHonorIdName", String.class).invoke(b, type.getMethod("getHwNickName").invoke(pc));
        builder.getMethod("withIsSameHwAccount", boolean.class).invoke(b, type.getMethod("isSameAccount").invoke(pc));
        builder.getMethod("withDeviceType", int.class).invoke(b, type.getMethod("getDeviceType").invoke(pc));
        Parcelable value = (Parcelable)builder.getMethod("build").invoke(b);
        Parcel parcel = Parcel.obtain();
        try {
            value.writeToParcel(parcel, 0);
            parcel.setDataPosition(0);
            Parcelable.Creator<?> creator = (Parcelable.Creator<?>)recipient.getField("CREATOR").get(null);
            Object received = creator.createFromParcel(parcel);
            if (parcel.dataAvail() != 0 || !recipient.isInstance(received)) throw new AssertionError();
            return received;
        } finally {
            parcel.recycle();
        }
    }

    static void check(Context ctx, ClassLoader nearby, Object pc) throws Exception {
        byte[] dex = FormatFixture.read(ctx, "honor-picker.bin", 6088224,
                "88fe70f01e3b0c9fbdffbb95f1c8f91f1258408e8df2d9cd0f82f9d4c5a28a6e");
        // Use distinct vendor classes on either side of the Parcel.
        // Share only the fixture's platform labels, including the logging setting.
        ClassLoader share = new InMemoryDexClassLoader(ByteBuffer.wrap(dex), nearby.getParent());
        Class<?> recipient = share.loadClass(SDK + "NearbyDevice");
        Class<?> entry = share.loadClass("com.hihonor.android.hwshare.common.NearByDeviceEx");
        Class<?> format = share.loadClass("O0.z");
        Class<?> brand = share.loadClass("w0.c");
        if (recipient.getClassLoader() != share || entry.getClassLoader() != share || format.getClassLoader() != share ||
                brand.getClassLoader() != share) throw new AssertionError();
        Object received = asShareDevice(nearby, pc, recipient);
        Object item = entry.getConstructor(String.class, recipient).newInstance("", received);
        if ((int)entry.getMethod("getDeviceType").invoke(item) != 7 ||
                (boolean)entry.getMethod("getIsFileCirculation").invoke(item) ||
                (boolean)entry.getMethod("isConnectedWithLocalDevice").invoke(item) ||
                !TextUtils.isEmpty((String)entry.getMethod("getHonorIdName").invoke(item)))
            throw new AssertionError();
        Object title = format.getMethod("h", Context.class, entry).invoke(null, ctx, item);
        if (!"anDrop".equals(title)) throw new AssertionError();
        // Type 7 uses -2 at ContentUsersItemView.v. Only check the returned
        // resource ID against aapt2, without rendering or exporting the artwork.
        if ((int)brand.getMethod("b", int.class).invoke(null, -2) != 0x7f0802b2)
            throw new AssertionError();
    }
}
