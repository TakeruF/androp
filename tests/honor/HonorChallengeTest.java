// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.MessageDigest;
import java.security.PublicKey;
import java.security.SecureRandom;
import java.security.spec.MGF1ParameterSpec;
import java.security.spec.X509EncodedKeySpec;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.spec.OAEPParameterSpec;
import javax.crypto.spec.PSource;

/** JVM only. This responder is a synthetic control, not HnNearby. */
final class HonorChallengeTest implements HonorChallenge.Peer {
    enum Case { OK, WRONG_PIN, REFLECTION, WRONG_ECHO, SHORT_PLAIN, SHORT_CIPHER, PRIOR_REPLY }

    private final KeyPair receiver;
    private final byte[] offer;
    private PublicKey sender;
    private byte[] prior;
    private Case scenario;
    private int challenges, routes;

    HonorChallengeTest(byte[] input) throws Exception {
        var generator = KeyPairGenerator.getInstance("RSA");
        generator.initialize(2048);
        receiver = generator.generateKeyPair();
        offer = input;
    }

    @Override public byte[] publicReply(byte[] initiatorPublic) throws Exception {
        sender = KeyFactory.getInstance("RSA").generatePublic(new X509EncodedKeySpec(initiatorPublic));
        return scenario == Case.REFLECTION ? initiatorPublic : receiver.getPublic().getEncoded();
    }

    @Override public byte[] challengeReply(byte[] encryptedNonce) throws Exception {
        challenges++;
        if (scenario == Case.PRIOR_REPLY) return prior;
        var spec = new OAEPParameterSpec("SHA-256", "MGF1", MGF1ParameterSpec.SHA1, PSource.PSpecified.DEFAULT);
        var cipher = Cipher.getInstance("RSA/ECB/OAEPPadding");
        cipher.init(Cipher.DECRYPT_MODE, receiver.getPrivate(), spec);
        byte[] nonce = cipher.doFinal(encryptedNonce);
        byte[] reply = new byte[scenario == Case.SHORT_PLAIN ? 47 : 48];
        try {
            if (nonce.length != 16) throw new AssertionError();
            new SecureRandom().nextBytes(reply);
            System.arraycopy(nonce, 0, reply, reply.length - 16, 16);
            if (scenario == Case.WRONG_ECHO) reply[47] ^= 1;
            cipher.init(Cipher.ENCRYPT_MODE, sender, spec);
            byte[] wrapped = cipher.doFinal(reply);
            if (scenario == Case.OK) prior = wrapped.clone();
            return scenario == Case.SHORT_CIPHER ? Arrays.copyOf(wrapped, 255) : wrapped;
        } finally {
            Arrays.fill(nonce, (byte)0);
            Arrays.fill(reply, (byte)0);
        }
    }

    @Override public int checkCandidate() throws Exception {
        routes++;
        // Same 76-byte, documentation-range address fixture checked in HonorRoute.
        var digest = MessageDigest.getInstance("SHA-256").digest(offer);
        StringBuilder hex = new StringBuilder();
        for (byte b : digest) hex.append(String.format("%02x", b & 255));
        if (!"bf387e7a174e82abf34fc3f43cfdc28616e35183dc5f2427234dd04148f2c144".contentEquals(hex))
            throw new AssertionError("Unexpected channel 5 fixture");
        return offer.length;
    }

    private void run(Case test) throws Exception {
        scenario = test;
        challenges = routes = 0;
        byte[] pin = receiver.getPublic().getEncoded().clone();
        if (test == Case.WRONG_PIN) pin[0] ^= 1;
        try {
            int size = HonorChallenge.check(pin, this);
            if (test != Case.OK || size != 76) throw new AssertionError(test);
        } catch (GeneralSecurityException rejected) {
            if (test == Case.OK) throw rejected;
        }
        int expected = test == Case.WRONG_PIN || test == Case.REFLECTION ? 0 : 1;
        if (challenges != expected || routes != (test == Case.OK ? 1 : 0))
            throw new AssertionError(test);
        System.out.println(test.name());
    }

    public static void main(String[] args) throws Exception {
        var test = new HonorChallengeTest(System.in.readNBytes(77));
        for (Case scenario : Case.values()) test.run(scenario);
    }
}
