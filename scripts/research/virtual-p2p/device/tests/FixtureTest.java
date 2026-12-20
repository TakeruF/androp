// SPDX-License-Identifier: GPL-3.0-only
package local.androp.p2plab;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.net.InetAddress;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/** Runs in memory on the build host. No emulator, DNS or network sockets. */
public final class FixtureTest {
    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private static void verify(String input, boolean expected) throws Exception {
        byte[] bytes = input.getBytes(StandardCharsets.US_ASCII);
        var output = new ByteArrayOutputStream();
        try {
            require(Fixture.echo(new ByteArrayInputStream(bytes), output) == expected);
        } catch (EOFException e) {
            require(!expected && bytes.length < 13);
        }
        require(expected ? Arrays.equals(bytes, output.toByteArray()) : output.size() == 0);
    }

    public static void main(String[] args) throws Exception {
        verify("anDropFixture", true);
        verify("anDropFixturE", false);
        verify("anDropFixture\n", false);
        verify("anDrop", false);
        verify("", false);
        InetAddress go = InetAddress.getByAddress(new byte[]{(byte)192, (byte)168, 49, 1});
        require(Fixture.sameLink(go, InetAddress.getByAddress(new byte[]{(byte)192, (byte)168, 49, 2}), 24));
        for (byte[] b : new byte[][]{{(byte)192, (byte)168, 49, 0}, {(byte)192, (byte)168, 49, -1},
                {(byte)192, (byte)168, 50, 2}, {127, 0, 0, 1}, new byte[16]})
            require(!Fixture.sameLink(go, InetAddress.getByAddress(b), 24));
        require(!Fixture.sameLink(go, go, 24));
        require(Fixture.owns("a", "b", true, "a", "b"));
        require(Fixture.owns("a", "b", true, "a", null));
        require(!Fixture.owns("a", "b", false, "a", "b"));
        require(!Fixture.owns("a", "b", true, "x", "b"));
        require(!Fixture.owns("a", "b", true, "a", "x"));
        System.out.println("In-memory fixture, subnet and owner checks passed.");
    }
}
