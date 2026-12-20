// SPDX-License-Identifier: GPL-3.0-only
package local.androp.osharetest;

import android.app.Activity;
import android.app.Instrumentation;
import android.bluetooth.le.ScanResult;
import android.os.Build;
import android.os.Bundle;
import android.os.Parcel;
import dalvik.system.InMemoryDexClassLoader;
import java.io.DataInputStream;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.UUID;
import org.json.JSONObject;

/** Synthetic records in an offline AVD. No Bluetooth device, services, or network. */
public final class Probe extends Instrumentation {
    private static final UUID UNION = UUID.fromString("00003331-0000-1000-8000-008123456789");
    private String stage = "environment";

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private ByteBuffer dex(String name, int size, String sha256) throws Exception {
        byte[] bytes = new byte[size];
        try (var input = new DataInputStream(getTargetContext().getAssets().open(name))) {
            input.readFully(bytes);
            check(input.read() == -1);
        }
        StringBuilder hex = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(bytes))
            hex.append(String.format("%02x", b & 255));
        check(sha256.contentEquals(hex));
        return ByteBuffer.wrap(bytes);
    }

    private ClassLoader fixture(boolean wire) throws Exception {
        ByteBuffer main = dex("oshare.bin", 6891192,
                "4e8646023a1e10673dc097931a468e56591013bf946938aab8760f53da081cbc");
        ByteBuffer[] buffers = wire ? new ByteBuffer[]{main, dex("kotlin.bin", 1588280,
                "8bc06c98b933fef093a25cbe8af3ad9e26f7fbecd26ab25f075088825515e4a7")}
                : new ByteBuffer[]{main};
        return new InMemoryDexClassLoader(buffers, getTargetContext().getClassLoader());
    }

    // API 36 ScanResult.writeToParcel format. Let Android parse the raw AD structures.
    private static ScanResult scan(byte[] raw) {
        Parcel p = Parcel.obtain();
        try {
            p.writeInt(0); // No BluetoothDevice
            p.writeInt(1);
            p.writeByteArray(raw);
            p.writeInt(-47);
            p.writeLong(1L);
            for (int n : new int[]{0x13, 1, 0, 255, 127, 0}) p.writeInt(n);
            p.setDataPosition(0);
            ScanResult scan = ScanResult.CREATOR.createFromParcel(p);
            check(scan.getDevice() == null && scan.getScanRecord() != null
                    && Arrays.equals(raw, scan.getScanRecord().getBytes()));
            return scan;
        } finally {
            p.recycle();
        }
    }

    private void profile(Method parser, int vendor, int flags, int model, String modelText)
            throws Exception {
        boolean mi = vendor == 30;
        String token = mi ? "AB" + "\0".repeat(12) + "AB" : "QTAxMDExQjJDM0Q0";
        ByteBuffer frame = ByteBuffer.allocate(62).order(ByteOrder.LITTLE_ENDIAN);
        frame.put(new byte[]{2, 1, 6, 17, 7}).putLong(UNION.getLeastSignificantBits())
             .putLong(UNION.getMostSignificantBits()).put(new byte[]{9, 0x16})
             .put((byte) vendor).put((byte) flags)
             .put(token.substring(0, 6).getBytes(StandardCharsets.US_ASCII))
             .put(new byte[]{30, 0x16}).putShort((short) model)
             .put(token.substring(6).getBytes(StandardCharsets.US_ASCII))
             .put(Arrays.copyOf("Virtual Fixture".getBytes(StandardCharsets.US_ASCII), 16))
             .put((byte) 1);
        check(!frame.hasRemaining());
        Object data = parser.invoke(null, scan(frame.array()));
        check(data != null);
        Class<?> type = data.getClass();
        check(type.getClassLoader() == parser.getDeclaringClass().getClassLoader());
        check(Integer.valueOf(vendor).equals(type.getMethod("f").invoke(data)));
        check(Integer.valueOf(flags).equals(type.getMethod("a").invoke(data)));
        check(token.equals(type.getMethod("b").invoke(data)));
        check("Virtual Fixture".equals(type.getMethod("c").invoke(data)));
        check(modelText.equals(type.getMethod("d").invoke(data)));
        check(Integer.valueOf(1).equals(type.getMethod("e").invoke(data)));

        // An intact advertisement without the scan response, then a different UUID.
        check(parser.invoke(null, scan(Arrays.copyOf(frame.array(), 31))) == null);
        frame.array()[5] ^= 1;
        check(parser.invoke(null, scan(frame.array())) == null);
    }

    private void common(ClassLoader loader) throws Exception {
        stage = "uuid_constants";
        Class<?> ids = loader.loadClass("n9.c");
        check(ids.getClassLoader() == loader && UNION.equals(ids.getField("I").get(null)));
        for (String item : new String[]{"K9955", "L9954", "M9953"}) {
            UUID expected = UUID.fromString("0000" + item.substring(1) + "-0000-1000-8000-00805f9b34fb");
            check(expected.equals(ids.getField(item.substring(0, 1)).get(null)));
        }
        // Only JSON conversion. Do not instantiate the Bluetooth client or send anything.
        stage = "json";
        Class<?> codec = loader.loadClass("db.c");
        check(codec.getClassLoader() == loader);
        Method parse = codec.getMethod("C", String.class);
        Method number = codec.getMethod("y", JSONObject.class, String.class);
        Method text = codec.getMethod("B", JSONObject.class, String.class);
        Object ready = parse.invoke(null, "{\"state\":0,\"mac\":\"fixture\",\"key\":\"marker\"}");
        check(Integer.valueOf(0).equals(number.invoke(null, ready, "state")));
        check("fixture".equals(text.invoke(null, ready, "mac")));
        check("marker".equals(text.invoke(null, ready, "key")));
        check(Integer.valueOf(1).equals(number.invoke(null, parse.invoke(null, "{\"state\":1}"), "state")));
        check(Integer.valueOf(-1).equals(number.invoke(null, parse.invoke(null, "{}"), "state")));
        JSONObject proposal = (JSONObject) codec.getMethod("j", String.class, String.class, String.class,
                String.class, int.class, int.class, String.class).invoke(null,
                "fixture", "s", "p", "m", 5180, 12345, "k");
        check(proposal.length() == 7 && proposal.getString("id").equals("fixture")
                && proposal.getString("ssid").equals("s") && proposal.getString("psk").equals("p")
                && proposal.getString("mac").equals("m") && proposal.getString("key").equals("k")
                && proposal.getInt("freq") == 5180 && proposal.getInt("port") == 12345);
    }

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        start();
    }

    @Override public void onStart() {
        Bundle report = new Bundle();
        try {
            check(Build.HARDWARE.equals("ranchu") && (Build.VERSION.SDK_INT == 36 || Build.VERSION.SDK_INT == 37));
            stage = "fixture";
            boolean wire = Arrays.asList(getTargetContext().getAssets().list("")).contains("wire.txt");
            ClassLoader loader = fixture(wire);
            Method parser = loader.loadClass("n9.b").getMethod("b", ScanResult.class);
            check(parser.getDeclaringClass().getClassLoader() == loader);
            stage = "xiaomi";
            profile(parser, 30, 1, 0xffff, "ffff");
            stage = "vivo";
            profile(parser, 20, 3, 0, "00");
            stage = "honor";
            profile(parser, 140, 3, 0x0400, "04");
            common(loader);
            if (wire) {
                stage = "wire_load";
                Frames frames = new Frames(loader);
                stage = "wire_parse";
                try (var input = getTargetContext().getAssets().open("wire.txt")) {
                    frames.parse(input);
                }
                stage = "wire_generate";
                report.putString("frames", frames.generate());
            }
            report.putString("oshare", "three_profiles_six_negatives_uuid_constants_json");
            finish(Activity.RESULT_OK, report);
        } catch (Throwable e) {
            report.putString("oshare", "failed_" + stage + "_" + e.getClass().getSimpleName());
            finish(Activity.RESULT_CANCELED, report);
        }
    }
}
