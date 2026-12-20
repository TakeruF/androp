// SPDX-License-Identifier: GPL-3.0-only
package com.takeruf.androp.transferlab;

import org.json.JSONObject;
import java.net.InetAddress;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.spec.*;
import java.util.Base64;
import java.util.Locale;
import javax.crypto.*;
import javax.crypto.spec.*;

final class Handoff {
    static final String ADDRESS = "02:00:00:00:00:00";
    private final KeyPair keys;
    final String code;
    final byte[] status;

    Handoff() throws Exception {
        KeyPairGenerator generator = KeyPairGenerator.getInstance("EC");
        generator.initialize(new ECGenParameterSpec("secp256r1"));
        keys = generator.generateKeyPair();
        byte[] pub = keys.getPublic().getEncoded();
        byte[] hash = MessageDigest.getInstance("SHA-256").digest(pub);
        int tag = ((hash[0] & 255) * 256 + (hash[1] & 255)) % 10000;
        code = String.format(Locale.ROOT, "%04d%08d", tag, new SecureRandom().nextInt(100000000));
        status = utf8(new JSONObject().put("state", 0).put("transferLab", 1)
            .put("key", b64(pub)).put("mac", ADDRESS).toString());
    }

    static byte[] utf8(String value) { return value.getBytes(StandardCharsets.UTF_8); }
    static String b64(byte[] value) { return Base64.getEncoder().encodeToString(value); }
    static byte[] decode(String value) { return Base64.getDecoder().decode(value); }

    private static String decrypt(byte[] shared, String value) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/CTR/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(shared, "AES"),
                    new IvParameterSpec(utf8("0102030405060708")));
        return new String(cipher.doFinal(decode(value)), StandardCharsets.UTF_8);
    }

    static final class Endpoint {
        final String url, bearer;
        final byte[] pin;
        Endpoint(String url, String bearer, byte[] pin) {
            this.url = url;
            this.bearer = bearer;
            this.pin = pin;
        }
    }

    Endpoint verify(byte[] raw) throws Exception {
        JSONObject obj = new JSONObject(new String(raw, StandardCharsets.UTF_8));
        PublicKey remote = KeyFactory.getInstance("EC").generatePublic(
            new X509EncodedKeySpec(decode(obj.getString("key"))));
        KeyAgreement agreement = KeyAgreement.getInstance("ECDH");
        agreement.init(keys.getPrivate());
        agreement.doPhase(remote, true);
        byte[] shared = agreement.generateSecret();
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(shared, "HmacSHA256"));
        byte[] auth = mac.doFinal(utf8("transfer-lab-v1/" + code));
        mac.init(new SecretKeySpec(auth, "HmacSHA256"));
        String message = String.join("|", obj.getString("ssid"), obj.getString("psk"),
            obj.getString("mac"), obj.getString("host"), Integer.toString(obj.getInt("port")),
            obj.getString("pin"));
        if (!MessageDigest.isEqual(mac.doFinal(utf8(message)), decode(obj.getString("proof"))))
            throw new GeneralSecurityException();
        if (!"DIRECT-ab-Lab".equals(decrypt(shared, obj.getString("ssid"))) ||
            !"test-fixture".equals(decrypt(shared, obj.getString("psk"))) ||
            !ADDRESS.equals(decrypt(shared, obj.getString("mac")))) throw new GeneralSecurityException();
        String host = obj.getString("host");
        int port = obj.getInt("port");
        byte[] pin = decode(obj.getString("pin"));
        if (port < 1024 || port > 65535 || pin.length != 32 ||
            !host.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}") || !InetAddress.getByName(host).isSiteLocalAddress())
            throw new GeneralSecurityException();
        return new Endpoint("https://" + host + ":" + port, b64(mac.doFinal(utf8("channel"))), pin);
    }
}
