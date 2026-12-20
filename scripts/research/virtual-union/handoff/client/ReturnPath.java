// SPDX-License-Identifier: GPL-3.0-only
package local.androp.wire;

import android.os.Build;
import android.os.SystemClock;
import android.system.ErrnoException;
import android.system.OsConstants;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.concurrent.CompletionService;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

/** Two opaque TLS connections from the ADB loopback endpoint to the lab group owner. */
final class ReturnPath {
    private static final int PORT = 38627;
    private static final int LIMIT = 128 * 1024;

    private static String link(InetAddress local, InetAddress owner) throws IOException {
        if (!(local instanceof Inet4Address) || !(owner instanceof Inet4Address)
                || !local.isSiteLocalAddress() || !owner.isSiteLocalAddress()
                || local.equals(owner) || NetworkInterface.getByInetAddress(owner) != null)
            throw new IOException();
        NetworkInterface nic = NetworkInterface.getByInetAddress(local);
        if (nic == null || !nic.isUp() || nic.isLoopback() || !nic.getName().startsWith("p2p"))
            throw new IOException();
        for (InterfaceAddress address : nic.getInterfaceAddresses()) {
            if (!local.equals(address.getAddress())) continue;
            int prefix = address.getNetworkPrefixLength();
            if (prefix < 16 || prefix > 30) throw new IOException();
            int mask = -1 << (32 - prefix);
            int a = ByteBuffer.wrap(local.getAddress()).getInt();
            int b = ByteBuffer.wrap(owner.getAddress()).getInt();
            if ((a & mask) == (b & mask) && (a & ~mask) != 0 && (a & ~mask) != ~mask
                    && (b & ~mask) != 0 && (b & ~mask) != ~mask) return nic.getName();
        }
        throw new IOException();
    }

    // Relay complete TLS records without terminating TLS. Count headers too.
    private static void copy(DataInputStream in, OutputStream out, int hello) throws IOException {
        byte[] record = new byte[5 + 16384 + 2048];
        int total = 0;
        for (int type; (type = in.read()) != -1;) {
            record[0] = (byte)type;
            in.readFully(record, 1, 4);
            int size = ((record[3] & 255) << 8) | (record[4] & 255);
            if (type < 20 || type > 23 || record[1] != 3 || record[2] < 1 || record[2] > 3
                    || size > record.length - 5 || total + 5 + size > LIMIT)
                throw new IOException();
            in.readFully(record, 5, size);
            if (total == 0 && (type != 22 || size < 4 || record[5] != hello))
                throw new IOException();
            out.write(record, 0, 5 + size);
            total += 5 + size;
        }
        if (total == 0) throw new IOException();
    }

    private static Void pipe(Socket from, Socket to, int hello, ServerSocket listener, String leg) throws IOException {
        String phase = "records";
        try {
            copy(new DataInputStream(from.getInputStream()), to.getOutputStream(), hello);
            // Only tolerate ENOTCONN after EOF on a complete record boundary.
            phase = "finish";
            try {
                to.shutdownOutput();
            } catch (IOException closed) {
                Throwable cause = closed.getCause();
                if (!(cause instanceof ErrnoException) ||
                        ((ErrnoException)cause).errno != OsConstants.ENOTCONN) throw closed;
            }
            return null;
        } catch (IOException e) {
            // Wake the second accept immediately if the first handshake failed.
            listener.close();
            throw new IOException(leg + "_" + phase + "_" + e.getClass().getSimpleName(), e);
        }
    }

    static void run(InetAddress local, InetAddress groupOwner, int port, Runnable ready) throws Exception {
        if (!"ranchu".equals(Build.HARDWARE) || port != PORT || ready == null)
            throw new IllegalArgumentException();
        String iface = link(local, groupOwner);
        InetAddress loop = InetAddress.getByAddress(new byte[]{127, 0, 0, 1});
        ArrayList<Socket> sockets = new ArrayList<>(4);
        ExecutorService pool = Executors.newFixedThreadPool(4);
        CompletionService<Void> jobs = new ExecutorCompletionService<>(pool);
        try {
            long deadline = 0;
            try (ServerSocket listener = new ServerSocket()) {
                listener.bind(new InetSocketAddress(loop, PORT), 2);
                ready.run();
                for (int i = 0; i < 2; i++) {
                    listener.setSoTimeout(i == 0 ? 45000 : 20000);
                    Socket incoming = listener.accept();
                    sockets.add(incoming);
                    if (i == 0) deadline = SystemClock.elapsedRealtime() + 45000;
                    if (!loop.equals(incoming.getInetAddress()) || !loop.equals(incoming.getLocalAddress())
                            || !iface.equals(link(local, groupOwner))) throw new IOException();
                    Socket outgoing = new Socket();
                    sockets.add(outgoing);
                    outgoing.bind(new InetSocketAddress(local, 0));
                    outgoing.connect(new InetSocketAddress(groupOwner, PORT), 4000);
                    if (!local.equals(outgoing.getLocalAddress()) || !groupOwner.equals(outgoing.getInetAddress())
                            || !iface.equals(link(local, groupOwner))) throw new IOException();
                    incoming.setSoTimeout(30000);
                    outgoing.setSoTimeout(30000);
                    String connection = i == 0 ? "ws" : "get";
                    jobs.submit(() -> pipe(incoming, outgoing, 1, listener, connection + "_out"));
                    jobs.submit(() -> pipe(outgoing, incoming, 2, listener, connection + "_in"));
                }
            }
            for (int i = 0; i < 4; i++) {
                long remaining = deadline - SystemClock.elapsedRealtime();
                if (remaining <= 0) throw new SocketTimeoutException();
                Future<Void> job = jobs.poll(remaining, TimeUnit.MILLISECONDS);
                if (job == null) throw new SocketTimeoutException();
                try {
                    job.get();
                } catch (ExecutionException failed) {
                    Throwable cause = failed.getCause();
                    if (cause instanceof IOException) throw (IOException)cause;
                    throw failed;
                }
            }
        } finally {
            for (Socket socket : sockets) {
                try { socket.close(); } catch (IOException ignored) {}
            }
            pool.shutdownNow();
            if (!pool.awaitTermination(3, TimeUnit.SECONDS)) throw new SocketTimeoutException();
        }
    }
}
