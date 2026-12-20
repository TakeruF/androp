// SPDX-License-Identifier: GPL-3.0-only
// Synthetic DTCP 700 test peer. No phone APIs, radio or account access.
import java.io.*;
import java.net.UnixDomainSocketAddress;
import java.net.StandardProtocolFamily;
import java.nio.channels.*;
import java.nio.file.*;

public final class NearbyPeer {
    private static final String NAME = "資料📄.pdf";
    private static final long SIZE = 100L << 20;
    private static final String LOCAL = "Huawei.DTCP.Version:700";
    private static final String MAC = "Huawei.DTCP.Version:400";
    private static void check(boolean b) throws IOException {
        if (!b) throw new IOException("Unexpected DTCP field or state");
    }
    private static void expect(BufferedReader reader, String line) throws IOException {
        check(line.equals(reader.readLine()));
    }
    private static void line(PrintWriter w, String s) throws IOException {
        w.print(s + "\n");
        check(!w.checkError());
    }
    private static void readPreview(DataInputStream r) throws IOException {
        check(r.readLong() == SIZE && r.readInt() == 6 && r.readInt() == 2);
        check(r.readUTF().equals("anDrop") && r.readUTF().equals("FileInfo"));
        r.readUTF();
        r.readUTF();
        check(r.readUTF().equals(NAME) && r.readLong() == SIZE && r.readInt() == 1 && r.readInt() == 1);
        check(r.readUTF().equals(NAME) && r.readUTF().isEmpty() && r.readUTF().equals(NAME));
        check(r.readLong() == SIZE && r.readUTF().equals("application/pdf"));
    }
    private static void writePreview(DataOutputStream w) throws IOException {
        w.writeLong(SIZE);
        w.writeInt(6);
        w.writeInt(2);
        for (var v : new String[]{"Java", "FileInfo", "", "", NAME}) w.writeUTF(v);
        w.writeLong(SIZE);
        w.writeInt(1);
        w.writeInt(1);
        w.writeUTF("/ignored/remote/path");
        w.writeUTF("content://ignored/fixture");
        w.writeUTF(NAME);
        w.writeLong(SIZE);
        w.writeUTF("application/pdf");
        w.flush();
    }
    public static void main(String[] args) throws Exception {
        // Working directory is private and supplied by the parent. Only the
        // parent's local Unix-domain sockets and our fixed fixture are used.
        var copy = Path.of("copy.bin");
        try (var server = ServerSocketChannel.open(StandardProtocolFamily.UNIX);
             var cmd = SocketChannel.open(UnixDomainSocketAddress.of("cmd"))) {
            server.bind(UnixDomainSocketAddress.of("data"));
            var c = new BufferedReader(Channels.newReader(cmd, "UTF-8"));
            var w = new PrintWriter(Channels.newWriter(cmd, "UTF-8"));
            line(w, LOCAL);
            expect(c, MAC);
            line(w, "-24");
            try (var data = server.accept()) {
                receive(copy, c, w, data);
            }
        }
        try (var cmd = SocketChannel.open(UnixDomainSocketAddress.of("cmd"))) {
            var c = new BufferedReader(Channels.newReader(cmd, "UTF-8"));
            var w = new PrintWriter(Channels.newWriter(cmd, "UTF-8"));
            expect(c, MAC);
            line(w, LOCAL);
            String session = Integer.valueOf(c.readLine()).toString();
            try (var data = SocketChannel.open(UnixDomainSocketAddress.of("return"))) {
                send(copy, session, c, w, data);
            }
        }
    }
    private static void receive(Path copy, BufferedReader c, PrintWriter w, SocketChannel data) throws IOException {
        var in = new DataInputStream(new BufferedInputStream(Channels.newInputStream(data), 65536));
        var out = new DataOutputStream(new BufferedOutputStream(Channels.newOutputStream(data), 65536));
        check(in.readUTF().equals("-24"));
        out.writeInt(0);
        out.flush();
        readPreview(in);
        line(w, "previewOK");
        line(w, "confirm");
        check(in.readUnsignedShort() == 0x0c0d && in.readInt() == 1 && in.readInt() == 8
              && in.readInt() == 6 && in.readInt() == 0);
        byte[] buf = new byte[8186];
        try (var f = Files.newOutputStream(copy, StandardOpenOption.CREATE_NEW)) {
            for (long rest = SIZE; rest > 0;) {
                check(in.readUnsignedShort() == 0x0c0d);
                int n = in.readInt();
                check(n > 0 && n <= Math.min(rest, buf.length));
                in.readFully(buf);
                for (int i = n; i < buf.length; i++) check(buf[i] == 0);
                f.write(buf, 0, n);
                rest -= n;
            }
        }
        line(w, "finish");
        expect(c, "finishOK");
    }
    private static void send(Path copy, String session, BufferedReader c, PrintWriter w,
                             SocketChannel data) throws IOException {
        var in = new DataInputStream(new BufferedInputStream(Channels.newInputStream(data), 65536));
        var out = new DataOutputStream(new BufferedOutputStream(Channels.newOutputStream(data), 65536));
        out.writeUTF(session);
        out.flush();
        check(in.readInt() == 0);
        writePreview(out);
        expect(c, "previewOK");
        expect(c, "confirm");
        out.writeShort(0x0c0d);
        out.writeInt(1);
        out.writeInt(8);
        out.writeInt(6);
        out.writeInt(0);
        // HwNearby reuses its page buffer within this transfer. Start
        // with a fresh buffer and leave the previous page's tail intact.
        byte[] buf = new byte[8186];
        boolean retainedTail = false;
        try (var f = Files.newInputStream(copy)) {
            for (int n; (n = f.readNBytes(buf, 0, 8011)) > 0;) {
                out.writeShort(0x0c0d);
                out.writeInt(n);
                for (int i = n; i < buf.length; i++) retainedTail |= buf[i] != 0;
                out.write(buf);
            }
        }
        check(retainedTail);
        out.flush();
        expect(c, "finish");
        line(w, "finishOK");
    }
}
