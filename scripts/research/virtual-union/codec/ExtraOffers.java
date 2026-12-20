// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.net.Uri;
import android.os.Parcel;
import android.os.Parcelable;
import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.zip.CRC32;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import org.json.JSONObject;

/** Offline checks for fixtures sent by the isolated wire app. */
final class ExtraOffers {
    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    // Mi Share's WebSocket handler constructs a Mission from these fields.
    // Exercise the public model and Parcelable reader, without starting the handler.
    static void xiaomi(ClassLoader cl, JSONObject offer) throws Exception {
        Class<?> model = cl.loadClass("com.miui.mishare.Mission");
        String task = (String)offer.get("taskId");
        String name = (String)offer.get("fileName");
        String mime = (String)offer.get("mimeType");
        int count = (Integer)offer.get("fileCount");
        Object size = offer.get("totalSize");
        check(size instanceof Integer || size instanceof Long);
        long bytes = ((Number)size).longValue();
        check(task.equals(offer.get("id")) && !offer.has("fileUrl"));
        int width = offer.optInt("thumbnail_width", 0);
        int height = offer.optInt("thumbnail_height", 0);
        if (offer.has("thumbnail")) {
            check(("/thumbnail?taskId=" + task).equals(offer.get("thumbnail")) && width == 200 && height == 130);
        } else check(!offer.has("thumbnail_width") && !offer.has("thumbnail_height"));
        Parcelable mission = (Parcelable)model.getConstructor(boolean.class, String.class,
                String.class, String.class, int.class, long.class, int.class, int.class, Uri[].class)
            .newInstance(false, task, name, mime, count, bytes, width, height, null);
        Parcelable.Creator<?> creator = (Parcelable.Creator<?>)model.getField("CREATOR").get(null);
        Parcel parcel = Parcel.obtain();
        try {
            mission.writeToParcel(parcel, 0);
            parcel.setDataPosition(0);
            Object copy = creator.createFromParcel(parcel);
            check(model.isInstance(copy) && parcel.dataAvail() == 0);
            check(Boolean.FALSE.equals(model.getField("send").get(copy)));
            check(task.equals(model.getField("taskId").get(copy)));
            check(name.equals(model.getField("name").get(copy)));
            check(mime.equals(model.getField("mimeType").get(copy)));
            check(Integer.valueOf(count).equals(model.getField("fileCount").get(copy)));
            check(Long.valueOf(bytes).equals(model.getField("totalSize").get(copy)));
            check(Integer.valueOf(width).equals(model.getField("tbWidth").get(copy)));
            check(Integer.valueOf(height).equals(model.getField("tbHeight").get(copy)));
            check(model.getField("uris").get(copy) == null);
        } finally {
            parcel.recycle();
        }
    }

    // HnNearby's pa3 reads the envelope only. Validate its untouched JSON
    // payload separately. No RecvSession, thumbnail fetch or file operations.
    static void honor(ClassLoader cl, String frame, JSONObject offer) throws Exception {
        Class<?> envelope = cl.loadClass("pa3");
        Object message = envelope.getConstructor(String.class).newInstance(frame);
        check("action".equals(envelope.getMethod("d").invoke(message)));
        check(Integer.valueOf(1).equals(envelope.getMethod("c").invoke(message)));
        check("sendRequest".equals(envelope.getMethod("a").invoke(message)));
        String raw = (String)envelope.getMethod("b").invoke(message);
        check(raw != null && frame.equals(message.toString()));
        // JSON arrays are compared by identity in Android's org.json.
        check(offer.toString().equals(new JSONObject(raw).toString()));
    }

    // Compare the actual downloaded entries against Android's standard reader.
    // The transport checks the complete fixture hashes independently.
    static void mediaZip(ClassLoader cl, byte[] archive, JSONObject offer, boolean honor) throws Exception {
        Class<? extends InputStream> reader = cl.loadClass(honor ? "zc3" : "k2.b").asSubclass(InputStream.class);
        Method next = reader.getMethod(honor ? "r" : "getNextEntry");
        try (InputStream in = reader.getConstructor(InputStream.class)
                .newInstance(new ByteArrayInputStream(archive));
                ZipInputStream zip = new ZipInputStream(new ByteArrayInputStream(archive))) {
            for (int i = 0; i < offer.getInt("fileCount"); i++) {
                ZipEntry expected = zip.getNextEntry();
                ZipEntry actual = (ZipEntry)next.invoke(in);
                JSONObject file = offer.getJSONArray("file").getJSONObject(i);
                int size = file.getInt("size");
                check(size > 0 && size <= 2048 && actual != null && expected != null
                        && expected.getName().equals(actual.getName()) && actual.getName().equals(file.get("name"))
                        && actual.getSize() == size && expected.getCrc() == actual.getCrc());
                byte[] bytes = new byte[size];
                new java.io.DataInputStream(in).readFully(bytes);
                check(Arrays.equals(bytes, zip.readNBytes(size + 1)) && in.read(bytes, 0, 1) == -1);
            }
            check(next.invoke(in) == null && zip.getNextEntry() == null);
        }
    }

    // Same public streaming ZIP reader used by HnNearby's HTTPS download client.
    static void honorZip(ClassLoader cl, byte[] archive) throws Exception {
        byte[] expected = "anDropFixture".getBytes(StandardCharsets.US_ASCII);
        byte[] data = new byte[expected.length];
        Class<? extends InputStream> reader = cl.loadClass("zc3").asSubclass(InputStream.class);
        Method next = reader.getMethod("r");
        try (InputStream in = reader.getConstructor(InputStream.class)
                .newInstance(new ByteArrayInputStream(archive))) {
            ZipEntry entry = (ZipEntry)next.invoke(in);
            check(entry != null && "anDropFixture.txt".equals(entry.getName())
                    && !entry.isDirectory() && entry.getSize() == data.length);
            for (int offset = 0; offset < data.length;) {
                int n = in.read(data, offset, data.length - offset);
                check(n > 0);
                offset += n;
            }
            CRC32 crc = new CRC32();
            crc.update(data);
            check(Arrays.equals(expected, data) && entry.getCrc() == crc.getValue());
            check(in.read(data, 0, 1) == -1 && next.invoke(in) == null);
        }
    }
}
