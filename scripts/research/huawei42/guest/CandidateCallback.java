// SPDX-License-Identifier: GPL-3.0-only
package com.huawei.nearbysdk;

import android.os.HandlerThread;
import android.os.Looper;
import android.os.Parcel;
import android.os.Parcelable;
import android.text.TextUtils;
import java.lang.reflect.Proxy;
import java.util.BitSet;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;

public final class CandidateCallback {
    private CandidateCallback() {}

    public static Object deliver(String summary, String deviceId, String name, int kind, int version,
                                 BitSet discoveryType) throws Exception {
        // Supply the COAP display fields at the same builder boundary as the controller.
        Class<?> builderType = Class.forName("com.huawei.nearbysdk.NearbyDevice$Builder");
        Object builder = builderType.getConstructor().newInstance();
        builderType.getMethod("withSummary", String.class).invoke(builder, summary);
        builderType.getMethod("withDeviceId", String.class).invoke(builder, deviceId);
        builderType.getMethod("withBtName", String.class).invoke(builder, name);
        builderType.getMethod("withDeviceType", int.class).invoke(builder, kind);
        builderType.getMethod("withNearbyVersion", int.class).invoke(builder, version);
        builderType.getMethod("withDiscoveryType", BitSet.class).invoke(builder, discoveryType);
        Object device = builderType.getMethod("build").invoke(builder);
        Class<?> deviceType = device.getClass();
        Class<?> listener = Class.forName("com.huawei.nearbysdk.PublishListener");
        Class<?> transport = Class.forName("com.huawei.nearbysdk.PublishListenerTransport");
        Class<?> rowType = Class.forName("com.huawei.android.hwshare.common.NearByDeviceEx");

        HandlerThread thread = new HandlerThread("coap-candidate-callback");
        var events = new ArrayBlockingQueue<Object[]>(1);
        Object observer = Proxy.newProxyInstance(listener.getClassLoader(), new Class<?>[]{listener},
                (self, method, args) -> {
                    events.add(new Object[]{method.getName(), args[0], Thread.currentThread()});
                    return null;
                });
        thread.start();
        try {
            Object target = transport.getDeclaredConstructor(listener, Looper.class)
                    .newInstance(observer, thread.getLooper());
            transport.getMethod("onDeviceFound", deviceType).invoke(target, device);
            Object[] event = events.poll(3, TimeUnit.SECONDS);
            if (event == null || !"onDeviceFound".equals(event[0]) || event[1] != device || event[2] != thread) {
                throw new AssertionError("OEM onDeviceFound delivery");
            }
            Object row = rowType.getConstructor(String.class, deviceType)
                    .newInstance("", parcel((Parcelable) event[1]));
            row = parcel((Parcelable) row);
            Object displayed = rowType.getMethod("getNearbyDevice").invoke(row);
            if (!summary.equals(rowType.getMethod("getAddress").invoke(row))
                    || !name.equals(rowType.getMethod("getBtName").invoke(row))
                    || !deviceId.equals(deviceType.getMethod("getDeviceID").invoke(displayed))
                    || !Integer.valueOf(kind).equals(deviceType.getMethod("getDeviceType").invoke(displayed))
                    || !Integer.valueOf(version).equals(deviceType.getMethod("getNearbyVersion").invoke(displayed))
                    || !discoveryType.equals(deviceType.getMethod("getDiscoveryType").invoke(displayed))
                    || !TextUtils.isEmpty((String) deviceType.getMethod("getRemoteIp").invoke(displayed))
                    || !Integer.valueOf(0).equals(deviceType.getMethod("getWifiPort").invoke(displayed))) {
                throw new AssertionError("OEM display fields");
            }
            return row;
        } finally {
            thread.quitSafely();
            thread.join(3000);
        }
    }

    private static Object parcel(Parcelable source) throws Exception {
        Parcel parcel = Parcel.obtain();
        try {
            source.writeToParcel(parcel, 0);
            parcel.setDataPosition(0);
            var creator = (Parcelable.Creator<?>) source.getClass().getField("CREATOR").get(null);
            Object copy = creator.createFromParcel(parcel);
            if (copy == null || parcel.dataAvail() != 0) throw new AssertionError("OEM parcel");
            return copy;
        } finally {
            parcel.recycle();
        }
    }
}
