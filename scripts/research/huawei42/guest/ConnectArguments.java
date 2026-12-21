// SPDX-License-Identifier: GPL-3.0-only
package local.androp.share42;

import android.os.Parcel;
import android.os.Parcelable;
import java.util.Arrays;
import org.json.JSONObject;

public final class ConnectArguments {
    private ConnectArguments() {}

    // The generated probe returns at this local boundary.
    public static Object[] capture(String localModule, String remoteId, String remoteModule, Object option) {
        return new Object[]{localModule, remoteId, remoteModule, option};
    }

    static void check(Object model, String expectedId) throws Exception {
        Class<?> caller = Class.forName("local.androp.share42.OemConnectArguments");
        var args = (Object[]) caller.getMethod("from", model.getClass()).invoke(null, model);
        String module = "com.huawei.android.instantshare+hwshare";
        if (!module.equals(args[0]) || !expectedId.equals(args[1]) || !module.equals(args[2])) {
            throw new AssertionError("OEM connect destination");
        }

        var option = (Parcelable) args[3];
        Class<?> type = option.getClass();
        if (!"com.huawei.softnet.connect.ConnectOption".equals(type.getName())) {
            throw new AssertionError("OEM connect option type");
        }
        var strategy = (Enum<?>) type.getMethod("getStrategy").invoke(option);
        String ext = (String) type.getMethod("getExtInfo").invoke(option);
        var fields = new JSONObject(ext);
        var callerParameters = new JSONObject((String) fields.get("authParams"));
        var extended = new JSONObject((String) fields.get("extInfo"));
        if (!"COAP".equals(strategy.name()) || fields.length() != 3
                || !Integer.valueOf(1).equals(fields.get("type"))
                || callerParameters.length() != 1 || !Integer.valueOf(1).equals(callerParameters.get("authFrom"))
                || extended.length() != 1 || !Integer.valueOf(0).equals(extended.get("encrypt"))
                || type.getMethod("getServiceId").invoke(option) != null
                || type.getMethod("getOption").invoke(option) != null) {
            throw new AssertionError("OEM connect option values");
        }

        Parcel parcel = Parcel.obtain();
        try {
            option.writeToParcel(parcel, 0);
            parcel.setDataPosition(0);
            var creator = (Parcelable.Creator<?>) type.getField("CREATOR").get(null);
            Object copy = creator.createFromParcel(parcel);
            if (!type.isInstance(copy) || parcel.dataAvail() != 0
                    || type.getMethod("getStrategy").invoke(copy) != strategy
                    || !ext.equals(type.getMethod("getExtInfo").invoke(copy))
                    || type.getMethod("getServiceId").invoke(copy) != null
                    || !Arrays.equals((byte[]) type.getMethod("getOption").invoke(option),
                            (byte[]) type.getMethod("getOption").invoke(copy))) {
                throw new AssertionError("OEM connect option parcel");
            }
        } finally {
            parcel.recycle();
        }
    }
}
