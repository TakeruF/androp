// SPDX-License-Identifier: GPL-3.0-only
package local.androp.linklab;

import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.spec.*;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.*;

/** The legacy inner codec alone is unauthenticated. Protect the whole test
 * offer using a separate one-time USB key before it leaves the handset. */
final class Envelope {
    private final String id, ssid, password, keyHash;
    private final String mac = "02:00:00:00:00:43";
    private final int port, freq;
    private final byte[] secret;
    private boolean used;

    Envelope(String ssid, String password, int port, int freq, byte[] secret, String keyHash) {
        if (!ssid.matches("DIRECT-AB-[0-9a-f]{10}") || !password.matches("[0-9a-f]{24}")
                || port < 1024 || port > 65535 || freq < 0 || freq > 7100
                || secret.length != 32 || !keyHash.matches("[0-9a-f]{64}")) throw new IllegalArgumentException();
        this.ssid = ssid;
        this.password = password;
        this.port = port;
        this.freq = freq;
        this.secret = secret.clone();
        this.keyHash = keyHash;
        byte[] token = new byte[8];
        new SecureRandom().nextBytes(token);
        id = hex(token);
    }

    static String hex(byte[] bytes) {
        StringBuilder s = new StringBuilder();
        for (byte b : bytes) s.append(String.format(Locale.ROOT, "%02x", b & 255));
        return s.toString();
    }
    private static byte[] ascii(String s) { return s.getBytes(StandardCharsets.US_ASCII); }
    private static String b64(byte[] bytes) { return Base64.getEncoder().encodeToString(bytes); }
    private static String hash(byte[] bytes) throws GeneralSecurityException {
        return hex(MessageDigest.getInstance("SHA-256").digest(bytes));
    }
    String digest() throws GeneralSecurityException {
        return hash(ascii(id+"\n"+mac+"\n"+port+"\n"+freq+"\n"+ssid+"\n"+password+"\n"));
    }
    private String field(byte[] shared, String input) throws GeneralSecurityException {
        Cipher ctr = Cipher.getInstance("AES/CTR/NoPadding");
        ctr.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(shared,"AES"),
                new IvParameterSpec(ascii("0102030405060708")));
        return b64(ctr.doFinal(ascii(input)));
    }
    synchronized byte[] seal(String receiver) {
        if (used) throw new IllegalStateException();
        used = true;
        try {
            byte[] peer = Base64.getDecoder().decode(receiver);
            if (peer.length != 91 || !keyHash.equals(hash(peer))) throw new GeneralSecurityException();
            var generator = KeyPairGenerator.getInstance("EC");
            generator.initialize(new ECGenParameterSpec("secp256r1"));
            var pair = generator.generateKeyPair();
            KeyAgreement agreement = KeyAgreement.getInstance("ECDH");
            agreement.init(pair.getPrivate());
            agreement.doPhase(KeyFactory.getInstance("EC").generatePublic(new X509EncodedKeySpec(peer)), true);
            byte[] key = agreement.generateSecret();
            // All interpolated values are restricted to hex, base64 or integers.
            String offer = String.format(Locale.ROOT,
                    "{\"id\":\"%s\",\"mac\":\"%s\",\"ssid\":\"%s\",\"psk\":\"%s\",\"freq\":%d,\"port\":%d,\"key\":\"%s\"}",
                    id,field(key,mac),field(key,ssid),field(key,password),freq,port,b64(pair.getPublic().getEncoded()));
            Cipher gcm = Cipher.getInstance("AES/GCM/NoPadding");
            byte[] iv = new byte[12];
            new SecureRandom().nextBytes(iv);
            gcm.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(secret,"AES"), new GCMParameterSpec(128,iv));
            gcm.updateAAD(ascii(keyHash));
            byte[] tag = gcm.doFinal(ascii(offer));
            byte[] bytes = Arrays.copyOf(iv, iv.length + tag.length);
            System.arraycopy(tag,0,bytes,iv.length,tag.length);
            return ascii("{\"sealed\":\"" + b64(bytes) + "\"}");
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("Cannot encode trial offer");
        } finally {
            Arrays.fill(secret,(byte)0);
        }
    }
}
