// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.util.Base64;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/** Exercise HnNearby's media eligibility and DTCP 700 codecs with local synthetic data. */
final class HonorFormats {
    private static final String INFO = "com.hihonor.nearbysdk.DTCP.fileinfo.";
    private static final String APK = "application/vnd.android.package-archive";
    private final Class<?> share, base, general, media, item, counts;
    private final Object builder;
    private final JSONArray mta = new JSONArray();

    HonorFormats(ClassLoader cl) throws Exception {
        share = cl.loadClass(INFO + "FileShareInfo");
        base = cl.loadClass(INFO + "BasePreviewInfo");
        general = cl.loadClass(INFO + "FilePreviewInfo");
        media = cl.loadClass(INFO + "MediaPreviewInfo");
        item = cl.loadClass(INFO + "FileShareInfo$FileShareInfoItem");
        counts = cl.loadClass("t33");
        builder = cl.loadClass("nw2").getConstructor(Context.class).newInstance((Context)null);
    }

    private byte[] serialize(Object offer, long total) throws Exception {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        try (DataOutputStream out = new DataOutputStream(bytes)) {
            out.writeLong(total);
            out.writeInt(6);
            share.getMethod("writeToDTCPStream", DataOutputStream.class, int.class)
                    .invoke(offer, out, 700);
        }
        return bytes.toByteArray();
    }

    private String vector(String[] names, String[] types, byte[] thumbnail, boolean eligible) throws Exception {
        ArrayList<Object> files = new ArrayList<>();
        int photos = 0, videos = 0, apks = 0;
        long total = 0;
        for (int i = 0; i < names.length; ++i) {
            Object entry = item.getConstructor().newInstance();
            item.getMethod("setFileName", String.class).invoke(entry, names[i]);
            item.getMethod("setFileSize", long.class).invoke(entry, 13L+i);
            item.getMethod("setMimeType", String.class).invoke(entry, types[i]);
            files.add(entry);
            if (types[i].startsWith("image/")) ++photos;
            if (types[i].startsWith("video/")) ++videos;
            if (APK.equals(types[i])) ++apks;
            total += 13L+i;
        }
        Object stats = counts.getConstructor().newInstance();
        counts.getMethod("i", int.class).invoke(stats, apks);
        counts.getMethod("k", int.class).invoke(stats, photos);
        counts.getMethod("l", int.class).invoke(stats, videos);
        if ((boolean)counts.getMethod("h", int.class).invoke(stats, names.length) != eligible)
            throw new AssertionError("Eligibility mismatch");
        Object info;
        if (thumbnail == null) {
            info = general.getConstructor(int.class, String.class, String.class, String.class,
                    long.class, int.class, String.class, String.class)
                    .newInstance(700, "anDrop", "FileInfo", names[0], total, names.length, "{content:content}", "source");
        } else {
            if (!eligible) throw new AssertionError("Unexpected media");
            info = media.getConstructor(int.class, String.class, String.class, String.class,
                    long.class, int.class, byte[].class, int.class, int.class, int.class, String.class, String.class)
                    .newInstance(700, "anDrop", "ImageInfo", names[0], total, names.length,
                            thumbnail, photos, videos, 0, "{content:content}", "source");
        }
        Object offer = share.getConstructor(List.class, base).newInstance(files, info);
        JSONArray entries = new JSONArray();
        StringBuilder mime = new StringBuilder();
        if (!(boolean)builder.getClass().getMethod("o", JSONArray.class, share, StringBuilder.class,
                ArrayList.class).invoke(builder, entries, offer, mime, new ArrayList<>()))
            throw new AssertionError("Missing MTA file list");
        mta.put(new JSONObject().put("file", entries).put("mimeType", mime.toString()));
        byte[] wire = serialize(offer, total);
        Object read = share.getConstructor().newInstance();
        try (DataInputStream in = new DataInputStream(new ByteArrayInputStream(wire))) {
            if (in.readLong() != total || in.readInt() != 6) throw new AssertionError();
            share.getMethod("readFromDTCPStream", DataInputStream.class, int.class).invoke(read, in, 700);
            if (in.read() != -1) throw new AssertionError();
        }
        Object preview = share.getMethod("getPreviewInfo").invoke(read);
        if (preview.getClass() != info.getClass()) throw new AssertionError("Wrong preview");
        if (thumbnail != null) {
            byte[] photo = (byte[])media.getMethod("getThumbnail").invoke(preview);
            if (!Arrays.equals(photo, thumbnail)
                    || (int)media.getMethod("getImageNum").invoke(preview) != photos
                    || (int)media.getMethod("getVideoNum").invoke(preview) != videos
                    || (int)media.getMethod("getApkNum").invoke(preview) != 0)
                throw new AssertionError("Media metadata mismatch");
            Bitmap decoded = BitmapFactory.decodeByteArray(photo, 0, photo.length);
            if (decoded == null || decoded.getWidth() != 16 || decoded.getHeight() != 8)
                throw new AssertionError("Missing thumbnail");
            decoded.recycle();
        }
        List<?> readFiles = (List<?>)share.getMethod("getFileItemList").invoke(read);
        if (readFiles.size() != names.length) throw new AssertionError("Wrong count");
        for (int i = 0; i < names.length; ++i) {
            if (!names[i].equals(item.getMethod("getFileName").invoke(readFiles.get(i)))
                    || !types[i].equals(item.getMethod("getMimeType").invoke(readFiles.get(i))))
                throw new AssertionError("Unexpected file type");
        }
        if (!Arrays.equals(wire, serialize(read, total))) throw new AssertionError("Round trip mismatch");
        return Base64.encodeToString(wire, Base64.NO_WRAP);
    }

    JSONObject check() throws Exception {
        Bitmap bitmap = Bitmap.createBitmap(16, 8, Bitmap.Config.ARGB_8888);
        bitmap.eraseColor(0xff00b2b2);
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        if (!bitmap.compress(Bitmap.CompressFormat.JPEG, 85, bytes)) throw new AssertionError();
        bitmap.recycle();
        byte[] jpeg = bytes.toByteArray();
        String a = "anDrop.jpg", b = "anDrop.png", c = "anDrop.PDF";
        String j = "image/jpeg", p = "image/png", d = "application/pdf";
        JSONArray vectors = new JSONArray()
                .put(vector(new String[]{c}, new String[]{d}, null, false))
                .put(vector(new String[]{a}, new String[]{j}, jpeg, true))
                .put(vector(new String[]{a,b}, new String[]{j,p}, jpeg, true))
                .put(vector(new String[]{a,c}, new String[]{j,d}, null, false))
                .put(vector(new String[]{c,a}, new String[]{d,j}, null, false))
                .put(vector(new String[]{a,"clip.mp4"}, new String[]{j,"video/mp4"}, jpeg, true))
                .put(vector(new String[]{"photo.HEIC"}, new String[]{"image/heic"}, null, true))
                .put(vector(new String[]{"app.apk"}, new String[]{APK}, null, true))
                .put(vector(new String[]{"app.apk",c}, new String[]{APK,d}, null, false))
                .put(vector(new String[]{a,"photo.jpeg"}, new String[]{j,j}, jpeg, true));
        return new JSONObject().put("jpeg", Base64.encodeToString(jpeg, Base64.NO_WRAP))
                .put("vectors", vectors).put("mta", mta);
    }
}
