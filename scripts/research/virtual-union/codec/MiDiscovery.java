// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.Parcelable;
import java.util.Objects;

/**
 * Same-process callback replay. The MiConnect AIDL proxy writes the parcel.
 * Our local endpoint dispatches to the public MiShare Parcelable creators.
 * Never looks up a service, registers a listener or touches an account.
 */
final class MiDiscovery {
    private static final String NET = "com.xiaomi.continuity.netbus.";
    private static final String SERVICE = "00270525";
    private static final int MEDIUM_CHANGED = 16;
    private final ClassLoader share;
    private final Class<?> info, remote;
    private final Object sender;
    private final boolean v2;
    private Object received;
    private int event;

    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    // MiShare u1.v$d.g + u1.l.j construct this request before the platform
    // service checks caller permissions. Only transport its value object.
    static void options(ClassLoader share, ClassLoader connect) throws Exception {
        String name = NET + "StartDiscoveryOptionsV2";
        Class<?> builder = share.loadClass(name + "$Builder");
        Class<?> data = share.loadClass(NET + "DiscoveryOptions$DiscoveryDataType");
        Class<?> frequency = share.loadClass(NET + "DiscoveryOptions$DiscoveryFrequency");
        Class<?> output = connect.loadClass(name);
        Parcelable.Creator<?> creator = (Parcelable.Creator<?>)output.getField("CREATOR").get(null);
        int media = (int)share.loadClass(NET + "MediumType").getMethod("mergeType", int[].class)
                .invoke(null, new int[]{2, 4, 131072});
        require(media == 0x20006);
        for (String rate : new String[]{"LOW", "HIGH"}) {
            // The second pass is a control for a restricted scan.
            for (boolean restricted : new boolean[]{false, true}) {
                Object b = builder.getConstructor().newInstance();
                builder.getMethod("setMediumType", int.class).invoke(b, media);
                builder.getMethod("setDataType", data).invoke(b, data.getField("NORMAL").get(null));
                builder.getMethod("setFrequency", frequency).invoke(b, frequency.getField(rate).get(null));
                builder.getMethod("setWaitForEnvSatisfied", boolean.class).invoke(b, true);
                if (restricted) builder.getMethod("setSameAccount", boolean.class).invoke(b, true);
                Parcelable options = (Parcelable)builder.getMethod("build").invoke(b);
                Parcel parcel = Parcel.obtain();
                try {
                    options.writeToParcel(parcel, 0);
                    parcel.setDataPosition(0);
                    Object result = creator.createFromParcel(parcel);
                    require(parcel.dataAvail() == 0 && output.isInstance(result));
                    require((int)output.getMethod("getMediumType").invoke(result) == media);
                    require((int)output.getMethod("getDataType").invoke(result) == 1);
                    require((int)output.getMethod("getFrequency").invoke(result) == (rate.equals("LOW") ? 2 : 4));
                    require((boolean)output.getMethod("isWaitForEnvSatisfied").invoke(result));
                    require((boolean)output.getMethod("isSameAccount").invoke(result) == restricted);
                    require(!(boolean)output.getMethod("isSameGroup").invoke(result));
                    require(!(boolean)output.getMethod("isSameNoGroup").invoke(result));
                    require((int)output.getMethod("getRangeGearType").invoke(result) == 0);
                } finally {
                    parcel.recycle();
                }
            }
        }
    }

    MiDiscovery(ClassLoader connect, ClassLoader share, boolean v2) throws Exception {
        this.share = share;
        this.v2 = v2;
        info = connect.loadClass(NET + "DeviceInfoV2");
        remote = connect.loadClass(NET + "IDiscoveryListener");
        Class<?> recipient = share.loadClass(NET + (v2 ? "DeviceInfoV2" : "DeviceInfo"));
        Parcelable.Creator<?> creator = (Parcelable.Creator<?>)recipient.getField("CREATOR").get(null);
        // The APKs' listener implementations have package visibility. Use a
        // local test endpoint for the public interface, never a system service.
        Binder local = new Binder() {
            @Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
                data.enforceInterface(NET + "IDiscoveryListener");
                require(received == null && SERVICE.equals(data.readString()));
                event = v2 ? code - 5 : code;
                require(event >= 1 && event <= 3);
                if (event == 3) require(data.readInt() == MEDIUM_CHANGED);
                require(data.readInt() == 1);
                received = creator.createFromParcel(data);
                require(data.dataAvail() == 0 && recipient.isInstance(received));
                return true;
            }
        };
        sender = connect.loadClass(NET + "IDiscoveryListener$Stub")
                .getMethod("asInterface", IBinder.class).invoke(null, local);
        require(sender != local && remote.isInstance(sender));
    }

    private Object event(int expected) throws Exception {
        require(event == expected && received != null);
        Object value = received;
        received = null;
        if (v2) value = value.getClass().getMethod("getDeviceInfo").invoke(value);
        require(share.loadClass(NET + "DeviceInfo").isInstance(value));
        return value;
    }

    static final int FOUND = 1, LOST = 2, CHANGED = 3;

    // Media and ID conversion from the common header are fixture assumptions.
    Object dispatch(int kind, String id, int type, int medium, String uid) throws Exception {
        Class<?> builder = info.getClassLoader().loadClass(NET + "DeviceInfoV2$Builder");
        Object b = builder.getConstructor().newInstance();
        builder.getMethod("setDeviceName", String.class).invoke(b, "Lab");
        builder.getMethod("setDeviceId", String.class).invoke(b, id);
        builder.getMethod("setDeviceType", int.class).invoke(b, type);
        builder.getMethod("setDiscoveryMediumTypes", int.class).invoke(b, medium);
        if (uid != null) builder.getMethod("setUidHash", String.class).invoke(b, uid);
        Object input = builder.getMethod("build").invoke(b);
        String suffix = v2 ? "V2" : "";
        if (!v2) input = info.getMethod("getDeviceInfo").invoke(input);
        Class<?> source = input.getClass();
        if (kind == CHANGED) {
            remote.getMethod("onDeviceInfoChanged" + suffix, String.class, int.class, source)
                    .invoke(sender, SERVICE, MEDIUM_CHANGED, input);
        } else {
            require(kind == FOUND || kind == LOST);
            String action = kind == FOUND ? "onDeviceFound" : "onDeviceLost";
            remote.getMethod(action + suffix, String.class, source).invoke(sender, SERVICE, input);
        }
        Object decoded = event(kind);
        Class<?> c = decoded.getClass();
        require(id.equals(c.getMethod("getDeviceId").invoke(decoded)));
        require("Lab".equals(c.getMethod("getDeviceName").invoke(decoded)));
        require(Integer.valueOf(type).equals(c.getMethod("getDeviceType").invoke(decoded)));
        require(Integer.valueOf(medium).equals(c.getMethod("getDiscoveryMediumTypes").invoke(decoded)));
        require(Objects.equals(uid, c.getMethod("getUidHash").invoke(decoded)));
        return decoded;
    }

    Object replay(String id, int type, int medium, String uid) throws Exception {
        Object decoded = dispatch(FOUND, id, type, medium, uid);
        dispatch(CHANGED, id, type, medium, uid);
        dispatch(LOST, id, type, medium, uid);
        return decoded;
    }

    static void channel(ClassLoader connect, Parcelable options, int medium, int timeout) throws Exception {
        Class<?> output = connect.loadClass("com.xiaomi.continuity.channel.ClientChannelOptionsV2");
        Parcelable.Creator<?> creator = (Parcelable.Creator<?>)output.getField("CREATOR").get(null);
        Parcel parcel = Parcel.obtain();
        try {
            options.writeToParcel(parcel, 0);
            parcel.setDataPosition(0);
            Object read = creator.createFromParcel(parcel);
            require(parcel.dataAvail() == 0 && output.isInstance(read));
            require((int)output.getMethod("getConnectMediumType").invoke(read) == medium);
            require((int)output.getMethod("getTimeout").invoke(read) == timeout);
            require((int)output.getMethod("getTrustLevel").invoke(read) == 48);
        } finally {
            parcel.recycle();
        }
    }
}
