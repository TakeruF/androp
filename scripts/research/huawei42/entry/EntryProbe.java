// SPDX-License-Identifier: GPL-3.0-only
// Guest-only unit test. The SDK transport constructor has package visibility.
// The test class and the unmodified SDK must share a classloader.
package com.huawei.nearbysdk;

import android.os.HandlerThread;
import android.os.Looper;
import android.os.Parcel;
import android.os.Parcelable;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Proxy;
import java.util.Arrays;
import java.util.Base64;
import java.util.BitSet;
import java.util.List;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

public final class EntryProbe {
    private static final String SDK = "com.huawei.nearbysdk.";
    private static final String INFO = SDK + "DTCP.fileinfo.";
    private static final String EX = "com.huawei.android.hwshare.common.NearByDeviceEx";

    private static void check(boolean pass, String stage) {
        if (!pass) throw new AssertionError(stage);
    }

    private static Object read(Object o, String getter) throws Exception {
        return o.getClass().getMethod(getter).invoke(o);
    }

    private static Object parcel(Object o, Class<?> owner) throws Exception {
        Parcel data = Parcel.obtain();
        try {
            ((Parcelable) o).writeToParcel(data, 0);
            data.setDataPosition(0);
            Parcelable.Creator<?> c = (Parcelable.Creator<?>) owner.getField("CREATOR").get(null);
            Object copy = c.createFromParcel(data);
            check(copy != null && data.dataAvail() == 0, owner.getSimpleName());
            return copy;
        } finally {
            data.recycle();
        }
    }

    private static Object candidate(int version, String id, String key) throws Exception {
        Class<?> model = Class.forName("com.huawei.nearby.m.b");
        Object coap = model.getConstructor(String.class).newInstance(id);
        model.getMethod("j", String.class).invoke(coap, EntryData.NAME);
        model.getMethod("k", int.class).invoke(coap, EntryData.TYPE);
        model.getMethod("m", int.class).invoke(coap, version);
        int kind = (int) read(coap, "e");
        check(kind == (version == 1 ? 1 : 3), "CoapDevice type");

        // Mirror the COAP builder arguments of NearbyController.b only.
        Class<?> builder = Class.forName(SDK + "NearbyDevice$Builder");
        Object b = builder.getConstructor().newInstance();
        builder.getMethod("withSummary", String.class).invoke(b, key);
        builder.getMethod("withDeviceId", String.class).invoke(b, read(coap, "b"));
        builder.getMethod("withDeviceType", int.class).invoke(b, kind);
        builder.getMethod("withBtName", String.class).invoke(b, read(coap, "c"));
        builder.getMethod("withNearbyVersion", int.class).invoke(b, read(coap, "f"));
        BitSet discovery = new BitSet();
        discovery.set(1);
        builder.getMethod("withDiscoveryType", BitSet.class).invoke(b, discovery);
        return read(b, "build");
    }

    private static void callbacks() throws Exception {
        Class<?> device = Class.forName(SDK + "NearbyDevice");
        Class<?> ex = Class.forName(EX);
        Class<?> listener = Class.forName(SDK + "PublishListener");
        Class<?> transport = Class.forName(SDK + "PublishListenerTransport");
        var events = new LinkedBlockingQueue<Object[]>();
        var observer = Proxy.newProxyInstance(listener.getClassLoader(), new Class<?>[]{listener},
            (self, method, args) -> {
                events.add(new Object[]{method.getName(), args[0], Thread.currentThread()});
                return null;
            });
        HandlerThread thread = new HandlerThread("entry-callback");
        thread.start();
        try {
            Object target = transport.getDeclaredConstructor(listener, Looper.class)
                    .newInstance(observer, thread.getLooper());
            String key = EntryData.SUMMARY;
            Object first = candidate(EntryData.VERSION, "fixture-A", key);
            Object second = candidate(EntryData.VERSION, "fixture-B", key);
            Object other = candidate(4, "fixture-C", "FF" + key.substring(2));
            candidate(1, "fixture-D", key);
            Object[] devices = {first, second, other, first};
            String[] methods = {"onDeviceFound", "onDeviceFound", "onDeviceFound", "onDeviceLost"};
            for (int i = 0; i < devices.length; i++) {
                transport.getMethod(methods[i], device).invoke(target, devices[i]);
            }
            for (int i = 0; i < devices.length; i++) {
                Object[] event = events.poll(3, TimeUnit.SECONDS);
                check(event != null && methods[i].equals(event[0]) && event[1] == devices[i]
                      && event[2] == thread, "transport dispatch " + i);
                Object copy = parcel(event[1], device);
                Object wrapped = ex.getConstructor(String.class, device).newInstance("", copy);
                Object row = parcel(wrapped, ex);
                Object peer = read(row, "getNearbyDevice");
                check(read(devices[i], "getSummary").equals(read(row, "getAddress"))
                      && read(row, "getAddress").equals(read(row, "getCommonDeviceId"))
                      && read(devices[i], "getDeviceID").equals(read(peer, "getDeviceID"))
                      && read(devices[i], "getNearbyVersion").equals(read(peer, "getNearbyVersion"))
                      && EntryData.NAME.equals(read(row, "getBtName"))
                      && Integer.valueOf(3).equals(read(peer, "getDeviceType"))
                      && BitSet.valueOf(new byte[]{2}).equals(read(peer, "getDiscoveryType")),
                      "callback parcel " + i);
            }
        } finally {
            thread.quitSafely();
            thread.join(3000);
        }
        check(!thread.isAlive() && events.isEmpty(), "extra callbacks");
        Object empty = ex.getConstructor().newInstance();
        check(read(empty, "getNearbyDevice") == null && "".equals(read(empty, "getAddress")), "empty row");
    }

    private static Object decode(byte[] raw) throws Exception {
        var input = new DataInputStream(new ByteArrayInputStream(raw));
        long size = input.readLong();
        check(input.readInt() == 6, "outer kind");
        Class<?> file = Class.forName(INFO + "FileShareInfo");
        Object offer = file.getConstructor().newInstance();
        file.getMethod("readFromDTCPStream", DataInputStream.class, int.class).invoke(offer, input, 901);
        check(input.available() == 0 && Long.valueOf(size).equals(read(read(offer, "getPreviewInfo"),
                                                                    "getFileSize")), "envelope");
        return offer;
    }

    private static void preview(byte[] raw, int count) throws Exception {
        Object offer = decode(raw);
        Object copy = parcel(offer, Class.forName(INFO + "BaseShareInfo"));
        Object info = read(copy, "getPreviewInfo");
        check(Class.forName(INFO + "FilePreviewInfo").isInstance(info)
              && Integer.valueOf(901).equals(read(info, "getPeerDtcpVersion"))
              && Integer.valueOf(count).equals(read(info, "getFileNum"))
              && "anDrop".equals(read(info, "getSender")), "preview parcel");
        List<?> items = (List<?>) read(copy, "getFileItemList");
        check(items.size() == count, "item count");
        for (int i = 0; i < count; i++) {
            String name = count == 2 ? (i == 0 ? "資料📄.pdf" : "説明.txt") : i + ".txt";
            long size = count == 2 ? (i == 0 ? 13 : 7) : i;
            check(name.equals(read(items.get(i), "getFileName"))
                  && name.equals(read(items.get(i), "getFilePath"))
                  && Long.valueOf(size).equals(read(items.get(i), "getFileSize")), "item " + i);
        }
        var bytes = new ByteArrayOutputStream();
        var output = new DataOutputStream(bytes);
        output.writeLong((long) read(info, "getFileSize"));
        output.writeInt((int) read(copy, "getInfoType"));
        copy.getClass().getMethod("writeToDTCPStream", DataOutputStream.class, int.class)
                .invoke(copy, output, 901);
        check(Arrays.equals(raw, bytes.toByteArray()), "SDK re-encoding");
    }

    private static void video(byte[] raw) throws Exception {
        Object offer = decode(raw);
        Object copy = parcel(offer, Class.forName(INFO + "BaseShareInfo"));
        Object info = read(copy, "getPreviewInfo");
        check(Class.forName(INFO + "MediaPreviewInfo").isInstance(info)
              && Integer.valueOf(901).equals(read(info, "getPeerDtcpVersion"))
              && Integer.valueOf(1).equals(read(info, "getFileNum"))
              && Integer.valueOf(1).equals(read(info, "getVideoNum"))
              && Integer.valueOf(0).equals(read(info, "getImageNum"))
              && Integer.valueOf(0).equals(read(info, "getApkNum"))
              && Arrays.equals(Base64.getDecoder().decode(EntryData.THUMB),
                               (byte[]) read(info, "getThumbnail")), "video preview");
        List<?> items = (List<?>) read(copy, "getFileItemList");
        check(items.size() == 1, "video item count");
        Object item = items.get(0);
        check("clip.mp4".equals(read(item, "getFileName"))
              && "clip.mp4".equals(read(item, "getFilePath"))
              && Long.valueOf(12).equals(read(item, "getFileSize"))
              && "video/mp4".equals(read(item, "getMimeType")), "video item");
        var bytes = new ByteArrayOutputStream();
        var output = new DataOutputStream(bytes);
        output.writeLong((long) read(info, "getFileSize"));
        output.writeInt((int) read(copy, "getInfoType"));
        copy.getClass().getMethod("writeToDTCPStream", DataOutputStream.class, int.class)
                .invoke(copy, output, 901);
        check(Arrays.equals(raw, bytes.toByteArray()), "video SDK re-encoding");
    }

    public static String run() throws Exception {
        callbacks();
        video(Base64.getDecoder().decode(EntryData.VIDEO));
        byte[] pair = Base64.getDecoder().decode(EntryData.PAIR);
        preview(pair, 2);
        preview(Base64.getDecoder().decode(EntryData.LIMIT), 500);
        for (String data : new String[]{EntryData.EMPTY, EntryData.OVER}) {
            // FileShareInfo leaves a new object's list null. RecvSession$j.a
            // checks that separately, before it can forward a preview.
            check(read(decode(Base64.getDecoder().decode(data)), "getFileItemList") == null,
                  "out-of-range list");
        }
        try {
            decode(Arrays.copyOf(pair, pair.length - 1));
            throw new AssertionError("accepted truncated MIME");
        } catch (InvocationTargetException error) {
            if (!(error.getCause() instanceof EOFException)) throw error;
        }
        return "PASS PublishListenerTransport / Parcel / DTCP 901 preview";
    }
}
