// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import java.io.ByteArrayOutputStream;
import java.lang.reflect.InvocationTargetException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;

/** Offline interoperability fixtures for the pinned MiShare protobuf classes.
 * No transport, application service, user file, or account is involved.
 */
final class MiFileSend {
    private static final String PROTO = "com.miui.mishare.message.proto.FileSend";
    private static final int ID = 42;
    private static final String JOB = "00000000-0000-4000-8000-000000000001";
    private static final String FILE = "00000000-0000-4000-8000-000000000002";
    private static final String NAME = "anDropFixture.txt";
    private static final String MIME = "application/octet-stream";

    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    // Emit only nonnegative varints and length-delimited fields in the fixed
    // test inputs. These bytes do not come from the decoder under test.
    private static void number(ByteArrayOutputStream out, int value) {
        require(value >= 0);
        while (value >= 128) {
            out.write((value & 127) | 128);
            value >>>= 7;
        }
        out.write(value);
    }

    private static byte[] fields(Object... pairs) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        for (int i = 0; i < pairs.length; i += 2) {
            int key = (Integer)pairs[i] << 3;
            Object v = pairs[i + 1];
            if (v instanceof Integer) {
                number(out, key);
                number(out, (Integer)v);
            } else {
                byte[] b = v instanceof String ? ((String)v).getBytes(StandardCharsets.UTF_8) : (byte[])v;
                number(out, key | 2);
                number(out, b.length);
                out.write(b, 0, b.length);
            }
        }
        return out.toByteArray();
    }

    private static Object read(Object message, String field) throws Exception {
        return message.getClass().getMethod("get" + field).invoke(message);
    }

    private static Object parse(Class<?> type, byte[] wire) throws Exception {
        return type.getMethod("parseFrom", byte[].class).invoke(null, wire);
    }

    private static Object decode(ClassLoader apk, Class<?> envelope,
                                 int tag, String suffix, byte[] body) throws Exception {
        byte[] wire = fields(1, tag, 2, body, 3, 1);
        Object message = parse(envelope, wire);
        require(read(message, "Tag").equals(tag) && read(message, "Version").equals(1));
        require(Arrays.equals(wire, (byte[])envelope.getMethod("toByteArray").invoke(message)));
        Class<?> bytes = envelope.getMethod("getBody").getReturnType();
        Object parsed = apk.loadClass(PROTO + suffix).getMethod("parseFrom", bytes)
                           .invoke(null, read(message, "Body"));
        require(read(parsed, "RequestId").equals(ID));
        return parsed;
    }

    // Build with the OEM setters independently of the numbered-field encoder.
    static Object build(ClassLoader apk, String suffix, Object... pairs) throws Exception {
        Class<?> message = apk.loadClass(PROTO + suffix);
        Object builder = message.getMethod("newBuilder").invoke(null);
        Class<?> cls = builder.getClass();
        for (int i = 0; i < pairs.length; i += 2) {
            Object value = pairs[i + 1];
            Class<?> parameter = value.getClass();
            if (value instanceof Integer) parameter = int.class;
            if (value instanceof Long) parameter = long.class;
            cls.getMethod((String)pairs[i], parameter).invoke(builder, value);
        }
        var finish = cls.getMethod("build");
        finish.setAccessible(true);
        return finish.invoke(builder);
    }

    private static void both(ClassLoader apk, MessageDigest digest, int tag, byte[] body, Object built) throws Exception {
        // P1.d.c leaves the outer version at its protobuf default.
        byte[] expected = fields(1, tag, 2, body);
        Class<?> codec = apk.loadClass("P1.d");
        var encode = codec.getMethod("c", apk.loadClass("com.google.protobuf.f0"));
        Object parsed = codec.getMethod("b", byte[].class).invoke(null, expected);
        require(parsed.getClass() == built.getClass() && read(parsed, "RequestId").equals(ID));
        require(Arrays.equals(expected, (byte[])encode.invoke(null, parsed)));
        require(Arrays.equals(expected, (byte[])encode.invoke(null, built)));
        fingerprint(digest, expected);
    }

    static void fingerprint(MessageDigest digest, byte[] frame) {
        digest.update((byte)(frame.length >>> 8));
        digest.update((byte)frame.length);
        digest.update(frame);
    }

    static final String job = "00000000-0000-4000-8000-000000000007";
    static final String[] names = {"日本語.txt", "中文.txt", "資料 文件夹.zip"};
    static final int[] sizes = {15, 12, 532};
    static final String[] ids = {"00000000-0000-4000-8000-000000000009",
                "00000000-0000-4000-8000-000000000010", "00000000-0000-4000-8000-000000000008"};
    static final String[] hashes = {"6b39d9e2a6510829b8c2ca2267bc2755fe5588fc8cc533dc6f882034be983c3e",
                "6f459d496b0c46eac09f4afa6922f317287a5890d552e308a63f436cab884379",
                "8c8abe64e592126eb4c2067e00d505bfe1531242e02decc9284b52ef475a9c4d"};

    static Object batchOffer(ClassLoader apk, int first, int request, String batchJob) throws Exception {
        String suffix = "RequestOuterClass$FileSendRequest";
        var args = new java.util.ArrayList<Object>(Arrays.asList(
                "setRequestId", request, "setDeviceName", "Lab", "setJobId", batchJob));
        for (int i = first; i < names.length; i++) {
            args.add("addFileInfo");
            args.add(build(apk, suffix + "$FileInfo", "setName", names[i], "setSize", (long)sizes[i],
                    "setId", ids[i], "setHash", hashes[i], "setMimeType", i == 2 ? MIME : "text/plain"));
        }
        return build(apk, suffix, args.toArray());
    }

    // Metadata from scripts/research/batch_fixture.py. Test the folder-only
    // control used by the Mac harness, then the three-file offer with the
    // same ZIP as its final item. No file paths are opened in the VM.
    static void checkBatch(ClassLoader apk, String codecName) throws Exception {
        Class<?> codec = apk.loadClass(codecName);
        var decode = codec.getMethod("b", byte[].class);
        var encode = codec.getMethod("c", decode.getReturnType());
        for (int first : new int[]{2, 0}) {
            ByteArrayOutputStream body = new ByteArrayOutputStream();
            body.write(fields(1, 45, 2, "Lab", 3, job));
            for (int i = first; i < names.length; i++) {
                String mime = i == 2 ? MIME : "text/plain";
                body.write(fields(5, fields(1, names[i], 2, sizes[i], 3, ids[i], 4, hashes[i], 5, mime)));
            }
            byte[] expected = fields(1, 1, 2, body.toByteArray());
            StringBuilder digest = new StringBuilder();
            for (byte b : MessageDigest.getInstance("SHA-256").digest(expected))
                digest.append(String.format("%02x", b & 255));
            require((first == 2 ? "ea4d29bca4222b0ae8ae617cc882d5c11920357b2a3dec16be8991cb38272736"
                    : "1100ac1d30142fd0fc92af8d3a8fc387fb4c25835d43aa0fb07176993a47b1cf").contentEquals(digest));
            Object parsed = decode.invoke(null, expected);
            require(read(parsed, "FileInfoCount").equals(names.length - first));
            require(read(parsed, "RequestId").equals(45) && read(parsed, "JobId").equals(job));
            for (int i = first; i < names.length; i++) {
                Object file = parsed.getClass().getMethod("getFileInfo", int.class).invoke(parsed, i - first);
                require(names[i].equals(read(file, "Name")) && ids[i].equals(read(file, "Id")));
                require(hashes[i].equals(read(file, "Hash")) && read(file, "Size").equals((long)sizes[i]));
                require((i == 2 ? MIME : "text/plain").equals(read(file, "MimeType")));
            }
            require(Arrays.equals(expected, (byte[])encode.invoke(null, parsed)));
            require(Arrays.equals(expected, (byte[])encode.invoke(null, batchOffer(apk, first, 45, job))));
            // A truncated final FileInfo must not yield a partial offer.
            try {
                decode.invoke(null, Arrays.copyOf(expected, expected.length - 1));
                throw new AssertionError();
            } catch (InvocationTargetException failure) {
                require(failure.getCause() instanceof java.io.IOException);
            }
        }
    }

    static void checkDirections(ClassLoader apk, MessageDigest digest) throws Exception {
        String request = "RequestOuterClass$FileSendRequest";
        String hash = "dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193";
        byte[] info = fields(1, NAME, 2, 13, 3, FILE, 4, hash, 5, MIME);
        Object file = build(apk, request + "$FileInfo", "setName", NAME, "setSize", 13L,
                "setId", FILE, "setHash", hash, "setMimeType", MIME);
        both(apk, digest, 1, fields(1, ID, 2, "Lab", 3, JOB, 5, info),
                build(apk, request, "setRequestId", ID, "setDeviceName", "Lab",
                        "setJobId", JOB, "addFileInfo", file));
        for (int reason : new int[]{0, 1}) {
            byte[] body = reason == 0 ? fields(1, ID) : fields(1, ID, 3, reason);
            both(apk, digest, 2, body, build(apk, "RequestRespone$FileSendRequestResponse",
                    "setRequestId", ID, "setRejectReason", reason));
            both(apk, digest, 3, body, build(apk, "CancelOuterClass$FileSendCancel",
                    "setRequestId", ID, "setCancelReason", reason));
            both(apk, digest, 4, body, build(apk, "CancelResponseOuterClass$FileSendCancelResponse",
                    "setRequestId", ID, "setCancelReason", reason));
        }
        both(apk, digest, 7, fields(1, ID, 2, JOB), build(apk, "CompleteOuterClass$FileSendComplete",
                "setRequestId", ID, "setJobId", JOB));
        for (String action : new String[]{"", "wifi"}) {
            byte[] body = action.isEmpty() ? fields(1, ID) : fields(1, ID, 3, action);
            both(apk, digest, 8, body, build(apk, "CompleteResponseOuterClass$FileSendCompleteResponse",
                    "setRequestId", ID, "setAction", action));
        }
    }

    static String check(ClassLoader apk) throws Exception {
        Class<?> envelope = apk.loadClass(PROTO + "ProtocolOuterClass$FileSendProtocol");
        byte[] content = "anDropFixture".getBytes(StandardCharsets.US_ASCII);
        StringBuilder hash = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(content))
            hash.append(String.format("%02x", b & 255));
        byte[] info = fields(1, NAME, 2, content.length, 3, FILE, 4, hash.toString(), 5, MIME);
        byte[] offer = fields(1, ID, 2, "Lab", 3, JOB, 5, info);
        Object request = decode(apk, envelope, 1, "RequestOuterClass$FileSendRequest", offer);
        require("Lab".equals(read(request, "DeviceName")) && JOB.equals(read(request, "JobId")));
        require(read(request, "FileInfoCount").equals(1));
        Object file = request.getClass().getMethod("getFileInfo", int.class).invoke(request, 0);
        require(NAME.equals(read(file, "Name")) && FILE.equals(read(file, "Id")));
        require(MIME.equals(read(file, "MimeType")) && read(file, "Size").equals(13L));
        require("dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193".equals(read(file, "Hash")));

        // The spelling "Respone" is the actual class name in this APK.
        for (int reason : new int[]{1, 0}) {
            Object reply = decode(apk, envelope, 2, "RequestRespone$FileSendRequestResponse",
                                  fields(1, ID, 3, reason));
            require(read(reply, "RejectReason").equals(reason));
        }
        Object complete = parse(envelope, fields(1, 7));
        require(read(complete, "Tag").equals(7) && read(complete, "Version").equals(0));
        require(Arrays.equals(fields(1, 7), (byte[])envelope.getMethod("toByteArray").invoke(complete)));
        for (String action : new String[]{"", "wifi"}) {
            byte[] body = action.isEmpty() ? fields(1, ID) : fields(1, ID, 3, action);
            Object reply = decode(apk, envelope, 8, "CompleteResponseOuterClass$FileSendCompleteResponse", body);
            require(action.equals(read(reply, "Action")));
        }
        // Deliberately truncate the repeated FileInfo, leaving its size intact.
        try {
            parse(request.getClass(), Arrays.copyOf(offer, offer.length - 1));
            throw new AssertionError();
        } catch (InvocationTargetException error) {
            require(error.getCause() instanceof java.io.IOException);
        }
        return "request13_reject1_accept0_tag7_done_wifi_truncated";
    }
}
