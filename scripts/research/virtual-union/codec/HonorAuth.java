// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.os.Build;
import java.io.ByteArrayOutputStream;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.util.Arrays;

/** Exercise the unmodified HnNearby responder in a disposable, permissionless AVD. */
final class HonorAuth {
    private static void require(boolean condition) {
        if (!condition) throw new AssertionError();
    }

    static String check(Context ctx, ClassLoader cl) {
        String[] stage = {"setup"};
        try {
            require("ranchu".equals(Build.HARDWARE) && "local.androp.codec".equals(ctx.getPackageName()));
            cl.loadClass("z83").getMethod("j1", Context.class).invoke(null, ctx.getApplicationContext());
            Class<?> local = cl.loadClass("od");
            local.getField("o").set(local.getMethod("z").invoke(null), "02:00:00:00:00:42");
            Class<?> link = cl.loadClass("ew");
            Class<?> session = cl.loadClass("lk");
            Class<?> device = cl.loadClass("com.hihonor.nearby.controller.InnerNearbyDevice");
            Object candidate = device.getMethod("buildInnerNearbyDevice", String.class).invoke(null, "Lab");
            Object channel = Proxy.newProxyInstance(cl, new Class<?>[]{link}, (proxy, method, args) -> {
                switch (method.getName()) {
                    case "getChannel": return 1;
                    case "getDevice": return candidate;
                    case "j": require((boolean)args[0]); return null;
                    case "k": return null;
                    default: throw new AssertionError();
                }
            });
            var tlv = cl.loadClass("yj").getMethod("k", int.class, byte[].class);
            var parse = session.getMethod("x", byte[].class);
            var checked = session.getField("j");
            Object receiver = session.getConstructor(link).newInstance(channel);
            stage[0] = "hello";
            var hello = new ByteArrayOutputStream();
            hello.write((byte[])tlv.invoke(null, 1, new byte[]{4}));
            hello.write((byte[])tlv.invoke(null, 3, "020000000043".getBytes(StandardCharsets.US_ASCII)));
            hello.write((byte[])tlv.invoke(null, 5, new byte[]{2}));
            byte[] reply = (byte[])parse.invoke(receiver, (Object)hello.toByteArray());
            var answer = HonorHello.values(cl, reply, 2, 4, 6);
            require(Arrays.equals(answer.get(0), new byte[]{4}) && answer.get(1).length == 12
                    && Arrays.equals(answer.get(2), new byte[]{2}));
            stage[0] = "versions";
            // The payload handler does not start the system P2P timer of tag 11.
            byte[] versions = {1, 2, 3, 4, 6};
            byte[] selected = (byte[])session.getMethod("f0", byte[].class)
                    .invoke(receiver, (Object)versions.clone());
            require(Arrays.equals(HonorHello.values(cl, selected, 12).get(0), versions)
                    && session.getField("i").getInt(receiver) == 6 && !checked.getBoolean(receiver));

            stage[0] = "identity";
            // KeyStore is scoped to this lab APK's UID. Refuse an existing identity.
            var store = KeyStore.getInstance("AndroidKeyStore");
            store.load(null);
            Class<?> rsa = cl.loadClass("oq0");
            var alias = (String)rsa.getMethod("j").invoke(null);
            require(!store.containsAlias(alias));
            Object crypto = rsa.getMethod("i").invoke(null);
            byte[] pin = (byte[])rsa.getMethod("k", String.class).invoke(crypto, alias);
            require(pin != null && pin.length > 0);
            try {
                int size = HonorChallenge.check(pin, new HonorChallenge.Peer() {
                    @Override public byte[] publicReply(byte[] initiatorPublic) throws Exception {
                        stage[0] = "public";
                        Object request = tlv.invoke(null, 9, initiatorPublic);
                        byte[] response = (byte[])parse.invoke(receiver, request);
                        byte[] actual = (byte[])device.getMethod("getPublicKey").invoke(candidate);
                        require(MessageDigest.isEqual(initiatorPublic, actual) && !checked.getBoolean(receiver));
                        return HonorHello.values(cl, response, 10).get(0);
                    }

                    @Override public byte[] challengeReply(byte[] encryptedNonce) throws Exception {
                        stage[0] = "nonce";
                        Object request = tlv.invoke(null, 13, encryptedNonce);
                        byte[] response = (byte[])parse.invoke(receiver, request);
                        require(checked.getBoolean(receiver));
                        return HonorHello.values(cl, response, 14).get(0);
                    }

                    @Override public int checkCandidate() throws Exception {
                        stage[0] = "route";
                        require(checked.getBoolean(receiver));
                        return HonorRoute.offer(cl).length;
                    }
                });
                return "honor_ccmp6_oem_responder_nonce_route_" + size;
            } finally {
                // Only remove the disposable identity generated above, never a pre-existing one.
                var cert = store.getCertificate(alias);
                if (cert != null && MessageDigest.isEqual(pin, cert.getPublicKey().getEncoded()))
                    store.deleteEntry(alias);
            }
        } catch (Exception | LinkageError | AssertionError failure) {
            Throwable root = failure;
            while (root.getCause() != null && root.getCause() != root) root = root.getCause();
            return "failed_" + stage[0] + "_" + root.getClass().getSimpleName();
        }
    }
}
