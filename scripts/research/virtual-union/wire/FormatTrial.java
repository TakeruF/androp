// SPDX-License-Identifier: GPL-3.0-only
package local.androp.wire;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.pdf.PdfRenderer;
import android.net.Uri;
import android.os.Environment;
import android.provider.MediaStore;
import android.provider.MediaStore.MediaColumns;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.zip.ZipInputStream;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import org.json.JSONArray;
import org.json.JSONObject;

/** Fixed, non-personal fixtures on a disposable AVD. No paths supplied by the host. */
final class FormatTrial {
    private enum Item {
        PDF("anDrop.pdf", "application/pdf", 589,
                "c6261b84e98db8f51a7424c481f3db6eb6532f4f621b2053fbc22eb3c8afabcc"),
        JPG("anDrop.jpg", "image/jpeg", 886,
                "7d7ba3fa4bc3f9d724d4f47c1c4649223a4e6c156738acd5ca2783292efc343d"),
        PNG("anDrop.png", "image/png", 1079,
                "486261ef6d08b37f4850864bb54acd5610227a8a6fd82262ecd70c44ded82edb");

        final String name, mime, sha;
        final int length;
        Item(String name, String mime, int length, String sha) {
            this.name = name;
            this.mime = mime;
            this.length = length;
            this.sha = sha;
        }
    }

    private final String profile, sample, preview;
    private final Item[] selection;
    private final byte[][] contents;

    FormatTrial(String profile, String sample) {
        this.profile = profile;
        this.sample = sample;
        switch (sample) {
            case "pdf": selection = new Item[]{Item.PDF}; break;
            case "photo": selection = new Item[]{Item.JPG}; break;
            case "images": selection = new Item[]{Item.JPG, Item.PNG}; break;
            case "mixed": selection = new Item[]{Item.JPG, Item.PDF}; break;
            case "pdf_first": selection = new Item[]{Item.PDF, Item.JPG}; break;
            default: throw new IllegalArgumentException();
        }
        boolean enabled = sample.equals("photo") || sample.equals("images")
                || (sample.equals("mixed") && profile.equals("vivo"));
        preview = enabled ? (profile.equals("xiaomi") ? "image/png" : "image/jpeg") : "";
        contents = new byte[selection.length][];
    }

    private static void check(boolean valid) throws IOException {
        if (!valid) throw new IOException();
    }

    private static String digest(byte[] data) throws Exception {
        StringBuilder sha = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(data))
            sha.append(String.format(java.util.Locale.ROOT, "%02x", b & 255));
        return sha.toString();
    }

    void offer(JSONObject body, String task) throws Exception {
        boolean vivo = profile.equals("vivo"), honor = profile.equals("honor");
        int total = 0, photos = 0, photoBytes = 0;
        check(task.equals(body.get("id")) && !body.has("fileUrl")
                && selection[0].name.equals(body.get("fileName"))
                && Integer.valueOf(selection.length).equals(body.get("fileCount"))
                && Integer.toString(selection.length).equals(body.get("number")));
        check(body.has("file") == (vivo || honor) && body.has("vivoOptionalParams") == vivo);
        if (vivo || honor) check(body.getJSONArray("file").length() == selection.length);
        for (int i = 0; i < selection.length; ++i) {
            Item item = selection[i];
            total += item.length;
            if (item != Item.PDF) { photos++; photoBytes += item.length; }
            if (vivo || honor) {
                JSONObject row = body.getJSONArray("file").getJSONObject(i);
                check(item.name.equals(row.get("name")) && item.mime.equals(row.get("mimeType"))
                        && Integer.valueOf(item.length).equals(row.get("size")));
            }
        }
        check(Integer.valueOf(total).equals(body.get("totalSize")));
        String aggregate = selection[0].mime;
        if (vivo) {
            aggregate = photos == 0 ? "document/*"
                    : photos == selection.length ? "image/*" : "application/octet-stream";
            JSONObject summary = body.getJSONObject("vivoOptionalParams");
            check(summary.getInt("imageCount") == photos && summary.getInt("imageSize") == photoBytes
                    && summary.getInt("documentsCount") == selection.length - photos
                    && summary.getInt("documentSize") == total - photoBytes);
            for (String kind : new String[]{"video", "audio", "others"})
                check(summary.getInt(kind + "Count") == 0 && summary.getInt(kind + "Size") == 0);
        } else if (selection.length == 2) {
            if (photos == 1) aggregate = honor ? "*" : "*/*";
            else if (honor) aggregate = "image/*";
        }
        check(aggregate.equals(body.get("mimeType")));
        for (String field : new String[]{"thumbnail", "thumbnail_width", "thumbnail_height"})
            check(body.has(field) == !preview.isEmpty());
        if (!preview.isEmpty()) {
            check(("/thumbnail?taskId=" + task).equals(body.get("thumbnail"))
                    && body.getInt("thumbnail_width") == 200 && body.getInt("thumbnail_height") == 130);
        }
    }

    // Compare the centre of each color bar, allowing normal JPEG rounding.
    private static void pixels(byte[] data, String mime, int width, boolean purple) throws Exception {
        var info = new BitmapFactory.Options();
        info.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, info);
        check(mime.equals(info.outMimeType) && info.outWidth == width && info.outHeight == width * 13 / 20);
        Bitmap bitmap = BitmapFactory.decodeByteArray(data, 0, data.length);
        check(bitmap != null);
        try {
            int[] palette = purple ? new int[]{0x8e4fae, 0xc784d9, 0xeacffe, 0xf499bc, 0xee5087}
                                   : new int[]{0x163355, 0x0687a6, 0x19c2ab, 0xf8c657, 0xff7946};
            for (int i = 0; i < 5; i++) {
                int actual = bitmap.getPixel((2*i + 1)*width/10, bitmap.getHeight()/2);
                for (int bit = 0; bit <= 16; bit += 8)
                    check(Math.abs(((actual >> bit) & 255) - ((palette[i] >> bit) & 255)) <= 12);
            }
        } finally { bitmap.recycle(); }
    }

    void fetchPreview(OkHttpClient client, String base, String task) throws Exception {
        if (preview.isEmpty()) return;
        // Rebuild the known path on our pinned connection. Never follow a supplied URL.
        var request = new Request.Builder().url(base + "/thumbnail?taskId=" + task).build();
        try (var res = client.newCall(request).execute()) {
            check(res.code() == 200 && preview.equals(res.header("Content-Type"))
                    && "no-store".equals(res.header("Cache-Control")) && res.body() != null
                    && res.body().contentLength() > 0 && res.body().contentLength() <= 32768);
            pixels(res.body().bytes(), preview, 200, false);
        }
    }

    void unpack(byte[] archive) throws Exception {
        try (var in = new ZipInputStream(new ByteArrayInputStream(archive))) {
            for (int i = 0; i < selection.length; i++) {
                Item item = selection[i];
                var entry = in.getNextEntry();
                check(entry != null && item.name.equals(entry.getName()) && entry.getSize() == item.length);
                contents[i] = in.readNBytes(item.length + 1);
                check(item.sha.equals(digest(contents[i])));
            }
            check(in.getNextEntry() == null);
        }
    }

    private static final class InterruptedTrial extends IOException {}

    private static void remove(ContentResolver store, Uri[] rows) throws Exception {
        Exception failure = null;
        for (Uri row : rows) {
            if (row == null) continue;
            try {
                check(store.delete(row, null, null) == 1);
                try (var cursor = store.query(row, new String[]{MediaColumns._ID}, null, null, null)) {
                    check(cursor != null && cursor.getCount() == 0);
                }
            } catch (Exception e) {
                // Continue even if deleting the first row failed.
                if (failure == null) failure = e;
                else failure.addSuppressed(e);
            }
        }
        if (failure != null) throw failure;
    }

    private JSONArray publish(ContentResolver store, String task, int interrupt) throws Exception {
        Uri[] rows = new Uri[selection.length];
        JSONArray saved = new JSONArray();
        try {
            for (int i = 0; i < selection.length; i++) {
                Item item = selection[i];
                boolean pdf = item == Item.PDF;
                String volume = MediaStore.VOLUME_EXTERNAL_PRIMARY;
                Uri collection = pdf ? MediaStore.Downloads.getContentUri(volume)
                                     : MediaStore.Images.Media.getContentUri(volume);
                var values = new ContentValues();
                values.put(MediaColumns.DISPLAY_NAME, item.name);
                values.put(MediaColumns.MIME_TYPE, item.mime);
                values.put(MediaColumns.RELATIVE_PATH, (pdf ? Environment.DIRECTORY_DOWNLOADS
                        : Environment.DIRECTORY_PICTURES) + "/anDropTrial/" + task + "/");
                values.put(MediaColumns.IS_PENDING, 1);
                Uri row = rows[i] = store.insert(collection, values);
                check(row != null);
                try (var out = store.openOutputStream(row)) {
                    if (interrupt == 1) {
                        out.write(contents[i], 0, 1);
                        throw new InterruptedTrial();
                    }
                    out.write(contents[i]);
                }
            }
            for (Uri row : rows) {
                var published = new ContentValues();
                published.put(MediaColumns.IS_PENDING, 0);
                check(store.update(row, published, null, null) == 1);
                if (interrupt == 2) throw new InterruptedTrial();
            }
            for (int i = 0; i < rows.length; i++) {
                Item item = selection[i];
                Uri row = rows[i];
                String[] fields = {MediaColumns.DISPLAY_NAME, MediaColumns.MIME_TYPE,
                                   MediaColumns.SIZE, MediaColumns.IS_PENDING};
                try (var cursor = store.query(row, fields, null, null, null)) {
                    check(cursor != null && cursor.getCount() == 1 && cursor.moveToFirst()
                            && item.name.equals(cursor.getString(0)) && item.mime.equals(cursor.getString(1))
                            && cursor.getLong(2) == item.length && cursor.getInt(3) == 0);
                }
                byte[] bytes;
                try (var in = store.openInputStream(row)) { bytes = in.readNBytes(item.length + 1); }
                check(Arrays.equals(contents[i], bytes));
                if (item == Item.PDF) {
                    try (var renderer = new PdfRenderer(store.openFileDescriptor(row, "r"));
                         var page = renderer.openPage(0)) {
                        check(renderer.getPageCount() == 1 && page.getWidth() == 320 && page.getHeight() == 208);
                    }
                } else pixels(bytes, item.mime, 320, item == Item.PNG);
                saved.put(new JSONObject().put("name", item.name).put("mimeType", item.mime)
                        .put("size", bytes.length).put("sha256", digest(bytes)));
            }
            return saved;
        } finally { remove(store, rows); }
    }

    void verifyStorage(Context app, String task) throws Exception {
        ContentResolver store = app.getContentResolver();
        int rollbacks = 0;
        if (sample.equals("pdf_first")) {
            // No network acknowledgement until both cleanup controls and the full retry succeed.
            for (int failure = 1; failure <= 2; failure++) {
                try {
                    publish(store, task, failure);
                    throw new IOException();
                } catch (InterruptedTrial expected) { rollbacks++; }
            }
            try {
                pixels(contents[0], "image/jpeg", 320, false);
                throw new IllegalStateException();
            } catch (IOException expected) { /* A PDF cannot be the preview. */ }
        }
        JSONArray saved = publish(store, task, 0);
        JSONObject result = new JSONObject().put("task", task).put("profile", profile).put("sample", sample)
                .put("preview", preview).put("files", saved).put("rollbacks", rollbacks);
        try (var out = app.openFileOutput("verified.json", Context.MODE_PRIVATE)) {
            out.write(result.toString().getBytes(StandardCharsets.UTF_8));
        }
    }
}
