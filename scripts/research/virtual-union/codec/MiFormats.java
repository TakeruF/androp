// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.app.Activity;
import android.content.ClipData;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import java.io.File;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/** Only anDrop's pinned public test patterns. No paths from wire metadata. */
final class MiFormats {
    final String[] names;
    final int[] sizes;
    final boolean older, previews;
    final byte[] frame;
    final JSONObject report = new JSONObject();
    private final String[] hashes;
    private final String[] types;
    private final JSONArray codecs = new JSONArray();
    private final List<ClassLoader> versions = new ArrayList<>();

    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    MiFormats(Activity ctx) throws Exception {
        var intent = ctx.getIntent();
        String kind = intent.getStringExtra("format");
        older = "1".equals(intent.getStringExtra("older"));
        previews = !"private".equals(kind);
        switch (kind) {
            case "photo": case "private": names = new String[]{"anDrop.jpg"}; break;
            case "pdf": names = new String[]{"anDrop.pdf"}; break;
            case "images": names = new String[]{"anDrop.jpg", "anDrop.png"}; break;
            case "pngfirst": names = new String[]{"anDrop.png", "anDrop.jpg"}; break;
            case "mixed": names = new String[]{"anDrop.jpg", "anDrop.pdf"}; break;
            case "reverse": names = new String[]{"anDrop.pdf", "anDrop.jpg"}; break;
            default: throw new IllegalArgumentException();
        }
        frame = Base64.getUrlDecoder().decode(intent.getStringExtra("frame"));
        require(frame.length > 0 && frame.length <= 8192);
        sizes = new int[names.length];
        hashes = new String[names.length];
        types = new String[names.length];
        for (int i = 0; i < names.length; i++) {
            if (names[i].endsWith(".jpg")) {
                types[i] = "image/jpeg";
                hashes[i] = "7d7ba3fa4bc3f9d724d4f47c1c4649223a4e6c156738acd5ca2783292efc343d";
            } else if (names[i].endsWith(".png")) {
                types[i] = "image/png";
                hashes[i] = "486261ef6d08b37f4850864bb54acd5610227a8a6fd82262ecd70c44ded82edb";
            } else {
                types[i] = "application/pdf";
                hashes[i] = "c6261b84e98db8f51a7424c481f3db6eb6532f4f621b2053fbc22eb3c8afabcc";
            }
        }
        report.put("kind", kind).put("codecs", codecs);
    }

    void checkData(int i, byte[] data) throws Exception {
        StringBuilder hash = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(data))
            hash.append(String.format("%02x", b & 255));
        require(hashes[i].contentEquals(hash));
        sizes[i] = data.length;
    }

    private static Object get(Object value, String name) throws Exception {
        return value.getClass().getMethod("get" + name).invoke(value);
    }

    // Independent Union sender path. Feed only the previously verified private
    // samples to MiShare's public builder. No ContentProvider or Intent routing.
    void checkUnion(Context ctx, File folder) throws Exception {
        for (ClassLoader apk : versions) {
            JSONObject actual = unionFields(ctx, apk, folder);
            if (report.has("union")) require(report.getJSONObject("union").toString().equals(actual.toString()));
            else report.put("union", actual);
        }
    }

    private JSONObject unionFields(Context ctx, ClassLoader apk, File folder) throws Exception {
        ClipData data = ClipData.newRawUri("sample", Uri.fromFile(new File(folder, names[0])));
        for (int i = 1; i < names.length; i++)
            data.addItem(new ClipData.Item(Uri.fromFile(new File(folder, names[i]))));
        var builder = apk.loadClass("com.miui.mishare.FileTransferConfig")
                .getMethod("fromClipData", Context.class, ClipData.class);
        Object config = builder.invoke(null, ctx, data);
        require(names[0].equals(get(config, "Name")) && get(config, "Count").equals(names.length));
        require(get(config, "TotalSize").equals((long)Arrays.stream(sizes).sum()));
        byte[] thumb = (byte[])get(config, "Thumbnail");
        int width = (int)get(config, "TbWidth"), height = (int)get(config, "TbHeight");
        if (thumb != null) {
            Bitmap image = BitmapFactory.decodeByteArray(thumb, 0, thumb.length);
            require(thumb[0] == (byte)137 && thumb[1] == 'P' && thumb[2] == 'N' && thumb[3] == 'G');
            require(image != null && image.getWidth() == width && image.getHeight() == height);
            image.recycle();
        } else {
            require(width == 0 && height == 0);
        }
        return new JSONObject().put("mimeType", get(config, "MimeType"))
                .put("png", new JSONArray().put(width).put(height));
    }

    private boolean hasThumb(int i) {
        return previews && types[i].startsWith("image/");
    }

    void checkProgress(ClassLoader apk, int i, String mime) throws Exception {
        require(types[i].equals(mime));
        // Same public media classifier called by S1.j$b after successful storage.
        Object image = apk.loadClass("e1.j").getMethod("Y", String.class).invoke(null, mime);
        require(image.equals(mime.startsWith("image/")));
    }

    // Check each OEM parser independently. A re-encode alone could preserve an
    // unknown field without interpreting its meaning.
    Object roundTrip(ClassLoader apk, String codecName) throws Exception {
        Class<?> codec = apk.loadClass(codecName);
        var decode = codec.getMethod("b", byte[].class);
        Object request = decode.invoke(null, frame);
        require(get(request, "FileInfoCount").equals(names.length));
        require(get(request, "RequestId").equals(45) && get(request, "JobId").equals(MiFileSend.job));
        for (int i = 0; i < names.length; i++) {
            Object file = request.getClass().getMethod("getFileInfo", int.class).invoke(request, i);
            require(names[i].equals(get(file, "Name")) && MiFileSend.ids[i].equals(get(file, "Id")));
            require(get(file, "Size").equals((long)sizes[i]) && hashes[i].equals(get(file, "Hash")));
            require(types[i].equals(get(file, "MimeType")) && get(file, "IsSupport").equals(hasThumb(i)));
            var bytes = file.getClass().getMethod("getThumb");
            require((boolean)bytes.getReturnType().getMethod("isEmpty").invoke(bytes.invoke(file)) != hasThumb(i));
        }
        byte[] same = (byte[])codec.getMethod("c", decode.getReturnType()).invoke(null, request);
        require(Arrays.equals(frame, same));
        versions.add(apk);
        codecs.put(codecName);
        return request;
    }

    // Invoked from the unmodified 5.5.0 S1.j callback before our test accepts.
    void checkPreview(List<?> files, List<?> thumbs) throws Exception {
        var mimes = new JSONArray();
        var images = new JSONArray();
        for (int i = 0; i < files.size(); i++) {
            Object file = files.get(i);
            Class<?> cls = file.getClass();
            require(types[i].equals(cls.getField("mimeType").get(file)));
            require(cls.getField("isSupport").getBoolean(file) == hasThumb(i));
            mimes.put(types[i]);
            if (hasThumb(i)) {
                Object thumb = thumbs.get(images.length());
                require(types[i].equals(thumb.getClass().getMethod("b").invoke(thumb)));
                require((boolean)thumb.getClass().getMethod("e").invoke(thumb));
                Bitmap bitmap = (Bitmap)thumb.getClass().getMethod("d").invoke(thumb);
                require(bitmap != null && bitmap.getWidth() > 0 && bitmap.getHeight() > 0);
                require(bitmap.getWidth() <= 256 && bitmap.getHeight() <= 256);
                images.put(new JSONArray().put(i).put(bitmap.getWidth()).put(bitmap.getHeight()));
            }
        }
        require(images.length() == thumbs.size());
        report.put("mimes", mimes).put("images", images);
    }
}
