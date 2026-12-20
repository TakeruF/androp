// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.KeyPairGenerator;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.interfaces.RSAPublicKey;
import java.security.spec.MGF1ParameterSpec;
import java.security.spec.X509EncodedKeySpec;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.spec.OAEPParameterSpec;
import javax.crypto.spec.PSource;

/** In-memory initiator for a single, freshly pinned test responder. No Android services. */
final class HonorChallenge {
    interface Peer {
        byte[] publicReply(byte[] initiatorPublic) throws Exception;
        byte[] challengeReply(byte[] encryptedNonce) throws Exception;
        int checkCandidate() throws Exception;
    }

    // The lab pin comes from a newly generated test identity in the same process.
    // This does not test recognition of an identity from an actual BLE advertisement.
    static int check(byte[] pin, Peer peer) throws Exception {
        var generator = KeyPairGenerator.getInstance("RSA");
        generator.initialize(2048);
        var initiator = generator.generateKeyPair();
        byte[] own = initiator.getPublic().getEncoded();
        byte[] presented = peer.publicReply(own.clone());
        if (!MessageDigest.isEqual(pin, presented) || Arrays.equals(own, presented))
            throw new GeneralSecurityException("Unexpected responder");
        var key = (RSAPublicKey)KeyFactory.getInstance("RSA")
                .generatePublic(new X509EncodedKeySpec(presented));
        if (key.getModulus().bitLength() != 2048)
            throw new GeneralSecurityException("Unexpected public key size");

        var oaep = new OAEPParameterSpec("SHA-256", "MGF1", MGF1ParameterSpec.SHA1,
                PSource.PSpecified.DEFAULT);
        byte[] nonce = new byte[16];
        byte[] plaintext = null, echo = null;
        try {
            new SecureRandom().nextBytes(nonce);
            var cipher = Cipher.getInstance("RSA/ECB/OAEPPadding");
            cipher.init(Cipher.ENCRYPT_MODE, key, oaep);
            byte[] reply = peer.challengeReply(cipher.doFinal(nonce));
            if (reply == null || reply.length != 256)
                throw new GeneralSecurityException("Incomplete challenge reply");
            cipher.init(Cipher.DECRYPT_MODE, initiator.getPrivate(), oaep);
            plaintext = cipher.doFinal(reply);
            // lk.A expects the responder's 32 bytes followed by our fresh 16 bytes.
            if (plaintext.length != 48)
                throw new GeneralSecurityException("Incomplete plaintext");
            echo = Arrays.copyOfRange(plaintext, 32, 48);
            if (!MessageDigest.isEqual(nonce, echo))
                throw new GeneralSecurityException("No nonce confirmation");
        } finally {
            Arrays.fill(nonce, (byte)0);
            if (plaintext != null) Arrays.fill(plaintext, (byte)0);
            if (echo != null) Arrays.fill(echo, (byte)0);
        }
        // Local sequencing only. The route codec is not an authenticated transport.
        return peer.checkCandidate();
    }
}
