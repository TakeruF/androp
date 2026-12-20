// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import org.json.JSONObject;

/** Only the stateless SRP primitives in the pinned PC Suite classes2.dex.
 * No server, system services, credentials, or arguments from another app.
 * The synthetic client exponent is public so the host can check this exchange. */
final class VivoSrp {
    private static final String FIXTURE = "anDrop offline SRP fixture v1";
    private static final BigInteger G = BigInteger.valueOf(2);
    // RFC 5054, 2048-bit group.
    private static final BigInteger N = new BigInteger(
            "AC6BDB41324A9A9BF166DE5E1389582FAF72B6651987EE07FC3192943DB56050"
          + "A37329CBB4A099ED8193E0757767A13DD52312AB4B03310DCD7F48A9DA04FD50"
          + "E8083969EDB767B0CF6095179A163AB3661A05FBD5FAAAE82918A9962F0B93B8"
          + "55F97993EC975EEAA80D740ADBF4FF747359D041D5C33EA71D281E446B14773B"
          + "CA97B43A23FB801676BD207A436C6481F1D2B9078717461A5B9D32E688F87748"
          + "544523B524B0D57D5EA77A2775D2ECFA032CFBDBF52FB3786160279004E57AE6"
          + "AF874E7303CE53299CCC041C7BC308D82A5698F3A8D0C38271AE35F8E9DBFBB6"
          + "94B5C803D89F7AE435DE236D525F54759B65E372FCD68EF20FA7111F9E4AFF73", 16);

    private static byte[] ascii(String text) {
        return text.getBytes(StandardCharsets.US_ASCII);
    }

    private static byte[] hash(byte[]... parts) throws Exception {
        MessageDigest h = MessageDigest.getInstance("SHA-256");
        for (byte[] b : parts) h.update(b);
        return h.digest();
    }

    private static BigInteger number(byte[]... parts) throws Exception {
        return new BigInteger(1, hash(parts));
    }

    private static byte[] minimal(BigInteger value) {
        byte[] b = value.toByteArray();
        return b[0] == 0 ? Arrays.copyOfRange(b, 1, b.length) : b;
    }

    private static byte[] padded(BigInteger value) {
        byte[] b = minimal(value);
        byte[] full = new byte[256];
        System.arraycopy(b, 0, full, full.length-b.length, b.length);
        return full;
    }

    private static String hex(byte[] bytes) {
        StringBuilder out = new StringBuilder();
        for (byte b : bytes) out.append(String.format("%02x", b & 255));
        return out.toString();
    }

    static String check(Context context) throws Exception {
        ClassLoader dex = FormatFixture.load(context, "srp.bin", 8611788,
                "49709d025631f55de5fa49ce375f5942512f6d69447c2d1d595ee9d64fb8a2a1");
        Class<?> factory = dex.loadClass("P1.a");
        Class<?> verifierClass = dex.loadClass("P1.c");
        Class<?> serverClass = dex.loadClass("P1.b");
        Class<?> cipher = dex.loadClass("com.vivo.pcsuite.connect.srp.SrpAesGcm");
        for (Class<?> type : new Class<?>[]{factory, verifierClass, serverClass, cipher})
            if (type.getClassLoader() != dex) throw new SecurityException();

        byte[] identity = hash(ascii("vivo-pcsuite"));
        BigInteger secret = number(ascii(FIXTURE + " exponent"));
        BigInteger a = G.modPow(secret, N);
        String hello = hex(identity) + ":" + hex(minimal(a));
        Object request = factory.getMethod("g", String.class).invoke(null, hello);
        if (!a.equals(request.getClass().getField("a").get(request))) throw new AssertionError();
        Object engine = factory.getMethod("b").invoke(null);
        Object verifier = factory.getMethod("d", String.class).invoke(engine, FIXTURE);
        var start = factory.getMethod("c", verifierClass, BigInteger.class);
        var finish = serverClass.getMethod("a", String.class);
        Object negative = start.invoke(engine, verifier, a);
        Object refused = finish.invoke(negative, hex(new byte[32]));
        if (refused.getClass().getField("b").getBoolean(refused)) throw new AssertionError();

        Object server = start.invoke(engine, verifier, a);
        String challenge = (String)serverClass.getMethod("b").invoke(server);
        if (!challenge.matches("[0-9a-f]{512}:[0-9a-f]{512}")) throw new AssertionError();
        byte[] salt = padded(new BigInteger(challenge.substring(0, 512), 16));
        BigInteger b = new BigInteger(challenge.substring(513), 16);
        BigInteger x = number(identity, hash(ascii(FIXTURE)), salt);
        BigInteger u = number(padded(a), padded(b));
        BigInteger k = number(minimal(N), padded(G));
        BigInteger base = b.subtract(k.multiply(G.modPow(x,N))).mod(N);
        if (u.signum() == 0 || b.signum() == 0 || b.compareTo(N) >= 0 || base.signum() == 0)
            throw new AssertionError();
        byte[] key = hash(minimal(base.modPow(secret.add(u.multiply(x)), N)));
        byte[] group = hash(minimal(N)), generator = hash(minimal(G));
        for (int j = 0; j < group.length; j++) group[j] ^= generator[j];
        byte[] proof = hash(group, hash(identity), salt, minimal(a), minimal(b), key);
        Object accepted = finish.invoke(server, hex(proof));
        if (!accepted.getClass().getField("b").getBoolean(accepted)) throw new AssertionError();
        String remote = (String)accepted.getClass().getField("a").get(accepted);
        if (!remote.equals(hex(hash(minimal(a), proof, key)))) throw new AssertionError();

        byte[] shared = (byte[])serverClass.getMethod("c").invoke(server);
        if (!MessageDigest.isEqual(key, shared)) throw new AssertionError();
        byte[] sealed = (byte[])cipher.getMethod("encrypt", byte[].class, byte[].class)
                .invoke(null, shared, ascii("anDropFixture"));
        Arrays.fill(shared, (byte)0);
        Arrays.fill(key, (byte)0);
        JSONObject transcript = new JSONObject().put("hello", hello).put("challenge", challenge)
                .put("proof", hex(proof)).put("server", remote).put("sealed", hex(sealed));
        try (var output = context.openFileOutput("vivo-srp.json", Context.MODE_PRIVATE)) {
            output.write(transcript.toString().getBytes(StandardCharsets.UTF_8));
        }
        return "vivo_srp_fixture";
    }
}
