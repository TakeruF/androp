// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.content.Context;
import android.net.Uri;

/** Exercise only public data and command parsers from the pinned offline APK. */
final class HonorPort {
    static String check(Context context, ClassLoader cl) throws Exception {
        Class<?> init = cl.loadClass("com.hihonor.hmtpsdk.HmtpInitPara");
        Object params = init.getConstructor().newInstance();
        init.getMethod("setSessionName", String.class).invoke(params, "HonorShare");
        if ((int)init.getMethod("getPort").invoke(params) != 63127
                || (int)init.getMethod("getBusinessSeq").invoke(params) != 1000
                || (boolean)init.getMethod("isMultiSession").invoke(params))
            throw new AssertionError("Unexpected HMTP defaults");

        // Empty URI list and no adapter. Never run the session or a native client.
        String sdk = "com.hihonor.nearbysdk.";
        Class<?> device = cl.loadClass(sdk + "NearbyDevice");
        Object peer = device.getConstructor(String.class, String.class, int.class,
                String.class, int.class).newInstance("", "", 0, "127.0.0.1", 0);
        Class<?> sender = cl.loadClass("com.hihonor.nearby.DTCP.session.SendSession");
        Object session = sender.getConstructor(String.class, Context.class, Uri[].class,
                cl.loadClass(sdk + "NearbyAdapter"), device, cl.loadClass(sdk + "DTCP.ITransmitCallback"),
                int.class).newInstance("Lab", context, new Uri[0], null, peer, null, 5);
        var port = sender.getField("a1");
        var command = sender.getMethod("g2", String.class);
        if (port.getInt(session) != 63127) throw new AssertionError("Unexpected sender port");
        command.invoke(session, "commonCmd#dfilePort:53442");
        if (port.getInt(session) != 53442) throw new AssertionError("Missing port override");
        command.invoke(session, "commonCmd#dfilePort:invalid");
        if (port.getInt(session) != 53442) throw new AssertionError("Unexpected port change");
        return "honor_share_1000_single_63127_53442";
    }
}
