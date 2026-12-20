// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.content.Intent;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import static local.androp.codec.MiFileSend.build;

/** Fixed 13-byte and three-file fixtures only. The AVD test driver models approval and transport.
 * Each call consumes exactly one pending lab state. MiShare handles the control bytes. */
final class MiExchange {
    private static final String JOB = "00000000-0000-4000-8000-000000000001";
    private static final String ID = "00000000-0000-4000-8000-000000000002";
    private static final String HASH = "dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193";
    private static final byte[] CONTENT = "anDropFixture".getBytes(StandardCharsets.US_ASCII);

    static void write(Context ctx, String name, byte[] data) throws Exception {
        try (var out = ctx.openFileOutput("mi-" + name, Context.MODE_PRIVATE)) {
            out.write(data);
            out.getFD().sync();
        }
    }

    static byte[] read(Context ctx, String name) throws Exception {
        try (var input = ctx.openFileInput("mi-" + name)) {
            return input.readAllBytes();
        }
    }

    static String run(Context ctx, Intent input, ClassLoader apk) throws Exception {
        String phase = input.getStringExtra("phase");
        if (phase.startsWith("batch_")) return MiBatch.run(ctx, input, apk, phase);
        var codec = apk.loadClass("P1.d");
        var encode = codec.getMethod("c", apk.loadClass("com.google.protobuf.f0"));
        var decode = codec.getMethod("b", byte[].class);
        String req = "RequestOuterClass$FileSendRequest";
        Object file = build(apk, req + "$FileInfo", "setName", "anDropFixture.txt",
                "setSize", 13L, "setId", ID, "setHash", HASH, "setMimeType", "application/octet-stream");
        Object[] messages = {
            build(apk, req, "setRequestId", 42, "setDeviceName", "Lab", "setJobId", JOB, "addFileInfo", file),
            build(apk, "RequestRespone$FileSendRequestResponse", "setRequestId", 42, "setRejectReason", 0),
            build(apk, "CompleteOuterClass$FileSendComplete", "setRequestId", 42, "setJobId", JOB),
            build(apk, "CompleteResponseOuterClass$FileSendCompleteResponse", "setRequestId", 42, "setAction", "")
        };
        String previous = ctx.getFileStreamPath("mi-next").exists()
                ? new String(read(ctx, "next"), StandardCharsets.US_ASCII) : "";
        ctx.deleteFile("mi-next");
        ctx.deleteFile("mi-reply");
        ctx.deleteFile("mi-body");
        int incoming, outgoing;
        String next;
        switch (phase) {
            case "offer":
                ctx.deleteFile("mi-saved");
                incoming = 0; outgoing = 1; next = "store"; break;
            case "store":
                incoming = 2; outgoing = 3; next = ""; break;
            case "send":
                incoming = -1; outgoing = 0; next = "approved"; break;
            case "approved":
                incoming = 1; outgoing = 2; next = "receipt"; break;
            case "receipt":
                incoming = 3; outgoing = -1; next = ""; break;
            default: return "mi_invalid";
        }
        if (!previous.equals(phase) && !phase.equals("offer") && !phase.equals("send"))
            return "mi_out_of_order";
        if (incoming >= 0) {
            byte[] data = Base64.getUrlDecoder().decode(input.getStringExtra("frame"));
            if (!Arrays.equals(data, (byte[])encode.invoke(null, messages[incoming]))) return "mi_wrong_request";
            Object decoded = decode.invoke(null, data);
            if (decoded.getClass() != messages[incoming].getClass()
                    || !Arrays.equals(data, (byte[])encode.invoke(null, decoded))) throw new AssertionError();
        }
        if (phase.equals("store")) {
            byte[] bytes = Base64.getUrlDecoder().decode(input.getStringExtra("payload"));
            if (!Arrays.equals(bytes, CONTENT)) return "mi_bad_content";
            write(ctx, "saved", bytes);
            if (!Arrays.equals(read(ctx, "saved"), CONTENT)) throw new AssertionError();
        }
        if (phase.equals("approved")) write(ctx, "body", CONTENT);
        if (outgoing >= 0) write(ctx, "reply", (byte[])encode.invoke(null, messages[outgoing]));
        if (!next.isEmpty()) write(ctx, "next", next.getBytes(StandardCharsets.US_ASCII));
        return "mi_" + phase;
    }
}
