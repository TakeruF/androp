// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.content.Intent;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Base64;
import org.json.JSONArray;
import static local.androp.codec.MiExchange.read;
import static local.androp.codec.MiExchange.write;
import static local.androp.codec.MiFileSend.*;

/** Private app files and an ADB-only array of [FileInfo.id, bytes] pairs.
 * MiShare handles the four control frames. This harness models transport,
 * approval, ordering and persistence. The only paths are fixed fixture names. */
final class MiBatch {
    static boolean matches(int i, byte[] data) throws Exception {
        if (data.length != sizes[i]) return false;
        StringBuilder digest = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(data))
            digest.append(String.format("%02x", b & 255));
        return hashes[i].contentEquals(digest);
    }

    private static byte[] load(Context ctx, int i) throws Exception {
        try (var in = ctx.openFileInput(names[i])) {
            byte[] data = in.readNBytes(sizes[i] + 1);
            if (!matches(i, data)) throw new AssertionError();
            return data;
        }
    }

    private static String store(Context ctx, byte[] data, MiPacket packets) throws Exception {
        if (data.length > 2048) return "mi_batch_oversized";
        JSONArray entries = new JSONArray(new String(data, StandardCharsets.UTF_8));
        byte[][] parts = new byte[names.length][];
        if (entries.length() != parts.length) return "mi_batch_count";
        for (int j = 0; j < entries.length(); j++) {
            JSONArray pair = entries.getJSONArray(j);
            int i = Arrays.asList(ids).indexOf(pair.getString(0));
            if (pair.length() != 2 || i < 0) return "mi_batch_tag";
            if (parts[i] != null) return "mi_batch_duplicate";
            parts[i] = Base64.getDecoder().decode(pair.getString(1));
            if (!matches(i, parts[i])) return "mi_batch_content";
            if (packets != null) parts[i] = packets.stream(i, parts[i]);
        }
        boolean saved = false;
        try {
            for (int i = 0; i < parts.length; i++) {
                try (var out = ctx.openFileOutput(names[i], Context.MODE_PRIVATE)) {
                    out.write(parts[i]);
                    out.getFD().sync();
                }
                load(ctx, i);
            }
            saved = true;
            return null;
        } finally {
            if (!saved) for (String name : names) ctx.deleteFile(name);
        }
    }

    static String run(Context ctx, Intent input, ClassLoader apk, String phase) throws Exception {
        return run(ctx, input, apk, phase, null);
    }

    static String run(Context ctx, Intent input, ClassLoader apk, String phase, MiPacket packets) throws Exception {
        int request = Integer.parseInt(input.getStringExtra("request"));
        if (request < 45 || request > 55) return "mi_batch_invalid";
        String batchJob = request == 45 ? job : "00000000-0000-4000-8000-0000000000" + request;
        String pending = ctx.getFileStreamPath("mi-batch-next").exists()
                ? new String(read(ctx, "batch-next"), StandardCharsets.US_ASCII) : "";
        ctx.deleteFile("mi-batch-next");
        ctx.deleteFile("mi-reply");
        ctx.deleteFile("mi-body");
        var codec = apk.loadClass("P1.d");
        var decode = codec.getMethod("b", byte[].class);
        var encode = codec.getMethod("c", decode.getReturnType());
        Object[] frames = {
            batchOffer(apk, 0, request, batchJob),
            build(apk, "RequestRespone$FileSendRequestResponse", "setRequestId", request, "setRejectReason", 0),
            build(apk, "CompleteOuterClass$FileSendComplete", "setRequestId", request, "setJobId", batchJob),
            build(apk, "CompleteResponseOuterClass$FileSendCompleteResponse", "setRequestId", request, "setAction", "")
        };
        int incoming, outgoing;
        String next;
        switch (phase) {
            case "batch_offer":
                for (String name : names) ctx.deleteFile(name);
                incoming = 0; outgoing = 1; next = "batch_store"; break;
            case "batch_store": incoming = 2; outgoing = 3; next = ""; break;
            case "batch_send": incoming = -1; outgoing = 0; next = "batch_approved"; break;
            case "batch_approved": incoming = 1; outgoing = 2; next = "batch_receipt"; break;
            case "batch_receipt": incoming = 3; outgoing = -1; next = ""; break;
            default: return "mi_batch_invalid";
        }
        if (!phase.equals("batch_offer") && !phase.equals("batch_send")
                && !pending.equals(phase + request)) return "mi_batch_order";
        if (incoming >= 0) {
            byte[] wire = Base64.getUrlDecoder().decode(input.getStringExtra("frame"));
            if (packets != null) wire = packets.control(wire);
            Object parsed = decode.invoke(null, wire);
            if (parsed.getClass() != frames[incoming].getClass()
                    || !Arrays.equals(wire, (byte[])encode.invoke(null, parsed))
                    || !Arrays.equals(wire, (byte[])encode.invoke(null, frames[incoming])))
                return "mi_batch_frame";
        }
        if (phase.equals("batch_store")) {
            String failure = store(ctx, Base64.getUrlDecoder().decode(input.getStringExtra("payload")), packets);
            if (failure != null) return failure;
        }
        if (phase.equals("batch_approved")) {
            // Return the files actually read from disk, in reverse tag order.
            JSONArray entries = new JSONArray();
            for (int i = names.length - 1; i >= 0; i--) {
                byte[] data = packets == null ? load(ctx, i) : packets.reopen(ctx, i);
                if (!matches(i, data)) throw new AssertionError();
                entries.put(new JSONArray().put(ids[i]).put(Base64.getEncoder().encodeToString(data)));
            }
            write(ctx, "body", entries.toString().getBytes(StandardCharsets.UTF_8));
        }
        if (outgoing >= 0) {
            byte[] wire = (byte[])encode.invoke(null, frames[outgoing]);
            write(ctx, "reply", packets == null ? wire : packets.control(wire));
        }
        if (!next.isEmpty()) write(ctx, "batch-next", (next + request).getBytes(StandardCharsets.US_ASCII));
        return "mi_" + phase;
    }
}
