// SPDX-License-Identifier: GPL-3.0-only
package local.androp.p2plab;

import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/** No file selection, transfer commands or arbitrary TCP replies. */
final class Fixture {
    private static final byte[] DATA = "anDropFixture".getBytes(StandardCharsets.US_ASCII);

    static boolean echo(InputStream input, OutputStream output) throws IOException {
        byte[] value = new byte[DATA.length];
        new DataInputStream(input).readFully(value);
        if (!MessageDigest.isEqual(value, DATA) || input.read() != -1) return false;
        output.write(DATA);
        output.flush();
        return true;
    }

    static boolean sameLink(InetAddress self, InetAddress peer, int prefix) {
        if (!(self instanceof Inet4Address) || !(peer instanceof Inet4Address)
                || !self.isSiteLocalAddress() || !peer.isSiteLocalAddress() || peer.equals(self)
                || prefix < 16 || prefix > 30) return false;
        int mask = -1 << (32 - prefix);
        int a = ByteBuffer.wrap(self.getAddress()).getInt();
        int b = ByteBuffer.wrap(peer.getAddress()).getInt();
        return (a & mask) == (b & mask) && (b & ~mask) != 0 && (b & ~mask) != ~mask;
    }

    static boolean owns(String expected, String secret, boolean owner, String name, String passphrase) {
        // Some OS versions redact the passphrase. The random SSID is still mandatory.
        return owner && expected.equals(name)
                && (passphrase == null || passphrase.isEmpty() || secret.equals(passphrase));
    }
}
