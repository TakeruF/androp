// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.app.Activity;
import android.os.SystemClock;
import java.io.File;
import java.math.BigInteger;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Base64;
import org.json.JSONObject;

/** A single offline fixture. No network, system services or account access.
 * The synthetic approval is supplied separately from the ConnBase request.
 * Only the test app's private files carry the two live SRP round trips. */
final class VivoLink {
    private static final String PREFIX = "vivo-link-";
    private static final String IDENTITY = "vivo-pcsuite";

    private static byte[] ascii(String text) {
        return text.getBytes(StandardCharsets.US_ASCII);
    }

    private static String hex(byte[] bytes) {
        StringBuilder out = new StringBuilder();
        for (byte b : bytes) out.append(String.format("%02x", b & 255));
        return out.toString();
    }

    private static String digest(byte[] data) throws Exception {
        return hex(MessageDigest.getInstance("SHA-256").digest(data));
    }

    private static void send(Activity activity, String file, String value) throws Exception {
        String temporary = PREFIX + "writing";
        try (var out = activity.openFileOutput(temporary, Activity.MODE_PRIVATE)) {
            out.write(ascii(value));
        }
        if (!activity.getFileStreamPath(temporary).renameTo(activity.getFileStreamPath(file)))
            throw new IllegalStateException();
    }

    private static String receive(Activity activity, String name) throws Exception {
        File file = activity.getFileStreamPath(PREFIX + name);
        long deadline = SystemClock.elapsedRealtime() + 12000;
        while (SystemClock.elapsedRealtime() < deadline) {
            long size = file.length();
            if (size > 1024) throw new IllegalArgumentException();
            if (size > 0) {
                try (var in = activity.openFileInput(file.getName())) {
                    byte[] data = in.readNBytes(1025);
                    if (data.length > 0 && data.length <= 1024 && data[data.length - 1] == '\n')
                        return new String(data, 0, data.length - 1, StandardCharsets.US_ASCII);
                }
            }
            Thread.sleep(20);
        }
        throw new java.util.concurrent.TimeoutException();
    }

    private static String transferToScanInfo(ClassLoader conn, ClassLoader pc, JSONObject input)
            throws Exception {
        byte[] raw = Base64.getDecoder().decode(input.getString("frame"));
        String approved = input.getString("approval");
        if (raw.length < 15 || raw.length > 2048
                || !Arrays.equals(Arrays.copyOf(raw, 10), ascii("PAY_LOAD_1"))
                || ByteBuffer.wrap(raw, 10, 4).getInt() != raw.length - 14
                || !approved.matches("androp-fixture-[0-9a-f]{32}")) throw new AssertionError();
        String json = new String(raw, 14, raw.length - 14, StandardCharsets.UTF_8);
        Class<?> payload = VivoPair.checked(conn, "com.vivo.handoff.core.z6.c");
        Class<?> gson = VivoPair.checked(conn, "com.google.gson.Gson");
        Object request = gson.getMethod("fromJson", String.class, Class.class)
                .invoke(gson.getConstructor().newInstance(), json, payload);
        String service = (String)payload.getMethod("s").invoke(request);
        String id = (String)payload.getMethod("u").invoke(request);
        String extra = (String)payload.getMethod("o").invoke(request);
        JSONObject fields = new JSONObject(extra);
        if (!VivoPair.ID.equals(id) || !VivoPair.SUITE.equals(service)
                || !Long.valueOf(87654321).equals(payload.getMethod("p").invoke(request))
                || !Integer.valueOf(1).equals(payload.getMethod("v").invoke(request))
                || !Arrays.equals(new byte[]{0}, (byte[])payload.getMethod("a").invoke(request))
                || fields.length() != 2 || !"pcsuiteTransfer".equals(fields.getString("businessName"))
                || !digest(ascii(approved)).equals(fields.getString("labApprovalDigest")))
            throw new AssertionError();
        return VivoPair.scan(conn, pc, service, id, extra.getBytes(StandardCharsets.UTF_8), approved);
    }

    private static void exchange(Activity activity, JSONObject input) throws Exception {
        ClassLoader pc = VivoPair.pcLoader(activity);
        String token = transferToScanInfo(VivoPair.connLoader(activity), pc, input);
        String cert = input.getString("certificate");
        String fingerprint = digest(Base64.getDecoder().decode(cert));
        Class<?> factory = VivoPair.checked(pc, "P1.a");
        Class<?> verifierType = VivoPair.checked(pc, "P1.c");
        Class<?> serverType = VivoPair.checked(pc, "P1.b");
        Class<?> cipher = VivoPair.checked(pc, "com.vivo.pcsuite.connect.srp.SrpAesGcm");
        Object engine = factory.getMethod("b").invoke(null);
        Object verifier = factory.getMethod("d", String.class).invoke(engine, token);
        send(activity, "state", "vivo_link_paired");
        String hello = receive(activity, "hello");
        if (!hello.startsWith(digest(ascii(IDENTITY)) + ":")
                || !hello.matches("[0-9a-f]{64}:[0-9a-f]{2,512}")) throw new AssertionError();
        Object parsed = factory.getMethod("g", String.class).invoke(null, hello);
        BigInteger a = (BigInteger)parsed.getClass().getField("a").get(parsed);
        Object server = factory.getMethod("c", verifierType, BigInteger.class).invoke(engine, verifier, a);
        String challenge = (String)serverType.getMethod("b").invoke(server);
        send(activity, PREFIX + "challenge", "ok:" + challenge);
        String proof = receive(activity, "proof");
        if (!proof.matches("[0-9a-f]{64}")) throw new AssertionError();
        Object result = serverType.getMethod("a", String.class).invoke(server, proof);
        if (!result.getClass().getField("b").getBoolean(result)) {
            send(activity, PREFIX + "result", "rejected");
            return;
        }
        String remoteProof = (String)result.getClass().getField("a").get(result);
        byte[] key = (byte[])serverType.getMethod("c").invoke(server);
        try {
            byte[] random = new byte[32];
            new SecureRandom().nextBytes(random);
            String renewed = hex(random);
            byte[] payload = ascii(fingerprint + ":" + renewed + ":" + cert);
            byte[] sealed = (byte[])cipher.getMethod("encrypt", byte[].class, byte[].class)
                    .invoke(null, key, payload);
            send(activity, PREFIX + "result",
                    "ok:" + digest(ascii(renewed)) + ":" + remoteProof + ":" + hex(sealed));
        } finally {
            Arrays.fill(key, (byte)0);
        }
    }

    static void begin(Activity activity) {
        new Thread(() -> {
            try {
                if ("stream".equals(activity.getIntent().getStringExtra("mode"))) {
                    activity.deleteFile(PREFIX + "stream");
                    send(activity, "state", "vivo_tar_started");
                    send(activity, PREFIX + "stream", VivoTar.stream(activity));
                    return;
                }
                for (String name : new String[]{"hello", "challenge", "proof", "result"})
                    activity.deleteFile(PREFIX + name);
                String encoded = activity.getIntent().getStringExtra("fixture");
                if (encoded == null || encoded.length() > 4096) throw new IllegalArgumentException();
                exchange(activity, new JSONObject(new String(Base64.getUrlDecoder().decode(encoded),
                        StandardCharsets.US_ASCII)));
            } catch (Throwable failure) {
                while (failure.getCause() != null && failure.getCause() != failure)
                    failure = failure.getCause();
                String code = "failed_" + failure.getClass().getSimpleName();
                try {
                    send(activity, "state", code);
                    send(activity, PREFIX + "challenge", code);
                    send(activity, PREFIX + "result", code);
                } catch (Exception ignored) { }
            } finally {
                for (String name : new String[]{"hello", "proof"}) activity.deleteFile(PREFIX + name);
                activity.runOnUiThread(activity::finish);
            }
        }, "vivo-fixture").start();
    }
}
