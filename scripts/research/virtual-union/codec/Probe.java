// SPDX-License-Identifier: GPL-3.0-only
package local.androp.codec;

import android.app.Activity;
import android.bluetooth.le.ScanResult;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import android.os.Parcel;
import android.os.ParcelUuid;
import android.os.Parcelable;
import dalvik.system.PathClassLoader;
import java.io.FileInputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import org.json.JSONObject;

/** Offline parsing only, in a disposable emulator. No INTERNET or Bluetooth permissions. */
public final class Probe extends Activity {
    private static final String MI = "com.miui.mishare.connectivity";
    private static final String VIVO = "com.vivo.share";
    private static final String HONOR = "com.hihonor.nearby";
    private static final String MI_HASH = "2af77172c368557f85df2286c955a9122de05210e9ccd340de2bf4d75c9209f8";
    private static final String VIVO_HASH = "17f9e63f3544a736b2261940e92e984e672d544975524f0980f4fec2288f198c";
    private static final String HONOR_HASH = "64f29f7931395e035193377e4d17a702d12fa6575ddde3a7e73c1f905e70881c";
    private static final String ID = "abcdef1234567890";
    private static final String MAC = "02:00:00:00:00:42";
    private static final String SSID = "DIRECT-AB-fixture";
    private static final String SAMPLE = "fixture-only";

    // Only installed, read-only base APKs pinned to the research manifest.
    private ClassLoader loader(String pkg, String expected) throws Exception {
        String path = getPackageManager().getApplicationInfo(pkg, 0).sourceDir;
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (FileInputStream file = new FileInputStream(path)) {
            byte[] buffer = new byte[65536];
            for (int n; (n = file.read(buffer)) != -1;) digest.update(buffer, 0, n);
        }
        StringBuilder hex = new StringBuilder();
        for (byte b : digest.digest()) hex.append(String.format("%02x", b & 255));
        if (!expected.contentEquals(hex)) throw new SecurityException();
        if ((pkg.equals(HONOR) && ("HonorSupport".equals(getIntent().getStringExtra("profile"))
                || getIntent().hasExtra("appleName")))
                || (pkg.equals(MI) && "MiPacket".equals(getIntent().getStringExtra("profile")))) {
            String libs = getPackageManager().getApplicationInfo(pkg, 0).nativeLibraryDir;
            return new PathClassLoader(path, libs + ":" + path + "!/lib/arm64-v8a", getClassLoader());
        }
        if (pkg.equals(HONOR) && ("HonorHello".equals(getIntent().getStringExtra("profile"))
                || "HonorWlan".equals(getIntent().getStringExtra("profile"))
                || "HonorAuth".equals(getIntent().getStringExtra("profile"))
                || "HonorRoute".equals(getIntent().getStringExtra("profile")))) {
            try (var stream = getAssets().open("metadata.bin")) {
                byte[] fixture = stream.readAllBytes();
                ClassLoader labels = new dalvik.system.InMemoryDexClassLoader(
                        java.nio.ByteBuffer.wrap(fixture), getClassLoader());
                if ("HonorWlan".equals(getIntent().getStringExtra("profile"))) {
                    String libs = getPackageManager().getApplicationInfo(pkg, 0).nativeLibraryDir;
                    return new PathClassLoader(path, libs + ":" + path + "!/lib/arm64-v8a", labels);
                }
                return new PathClassLoader(path, labels);
            }
        }
        return new PathClassLoader(path, getClassLoader());
    }

    private static JSONObject group() throws Exception {
        // Synthetic, unencrypted data solely for checking field names and types.
        return new JSONObject().put("id", ID).put("mac", MAC).put("port", 34567)
            .put("freq", 5180).put("ssid", SSID).put("psk", SAMPLE);
    }

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private JSONObject xiaomiGroup(JSONObject input) throws Exception {
        ClassLoader cl = loader(MI, MI_HASH);
        Class<?> type = cl.loadClass(MI + ".P2pInfo");
        byte[] bytes = input.toString().getBytes(StandardCharsets.UTF_8);
        Object parsed = type.getConstructor(byte[].class).newInstance((Object)bytes);
        byte[] output = (byte[])type.getMethod("m").invoke(parsed);
        JSONObject decoded = new JSONObject(new String(output, StandardCharsets.UTF_8));
        for (String key : new String[]{"id", "mac", "port", "freq", "ssid", "psk"})
            check(input.get(key).equals(decoded.get(key)));
        check(decoded.getInt("G") == 1 && decoded.getInt("M") == 1 && decoded.getInt("P") == 2);
        return decoded;
    }

    private String xiaomi() throws Exception {
        xiaomiGroup(group());
        return "six_fields_defaults_1_1_2";
    }

    // Fixed synthetic group only. The supplied status carries the test
    // receiver's public key. Never request a real group or a radio connection.
    private String directOffer() throws Exception {
        byte[] status = java.util.Base64.getDecoder().decode(getIntent().getStringExtra("status"));
        check(status.length <= 512);
        JSONObject value = new JSONObject(new String(status, StandardCharsets.UTF_8));
        String key = value.getString("key");
        check(value.getInt("state") == 0 && key.length() == 124 && java.util.Base64.getDecoder().decode(key).length == 91);
        JSONObject fixture = group();
        String brand = getIntent().getStringExtra("brand");
        byte[] offer;
        switch (brand) {
            case "Xiaomi":
            case "XiaomiNoFreq":
            case "XiaomiMirror":
                if ("XiaomiNoFreq".equals(brand)) fixture.put("freq", 0);
                if ("XiaomiMirror".equals(brand))
                    fixture.put("mac", "0.0.0.0").put("ssid", "0.0.0.0").put("psk", "0.0.0.0");
                offer = MiGroup.direct(loader(MI, MI_HASH), status, fixture);
                break;
            case "HONOR":
                offer = HonorGroup.encode(loader(HONOR, HONOR_HASH), fixture, key).getBytes(StandardCharsets.UTF_8);
                break;
            case "vivo":
                offer = VivoGroup.encode(loader(VIVO, VIVO_HASH), fixture, key).getBytes(StandardCharsets.UTF_8);
                break;
            default: throw new IllegalArgumentException();
        }
        check(offer.length > 0 && offer.length <= 512);
        JSONObject fields = new JSONObject(new String(offer, StandardCharsets.UTF_8));
        check(!key.equals(fields.getString("key")));
        for (String name : new String[]{"mac", "ssid", "psk"})
            check(!fixture.getString(name).equals(fields.getString(name)));
        try (var file = openFileOutput("direct.b64", MODE_PRIVATE)) {
            file.write(java.util.Base64.getEncoder().encode(offer));
        }
        return "direct_offer";
    }

    private String honor() throws Exception {
        ClassLoader cl = loader(HONOR, HONOR_HASH);
        Class<?> type = cl.loadClass(HONOR + ".channel.p2p.a");
        String output = (String)type.getMethod("a", String.class).invoke(null, group().toString());
        JSONObject decoded = new JSONObject(output);
        check(MAC.equals(decoded.getString("goMac")) && SSID.equals(decoded.getString("ssid"))
                && SAMPLE.equals(decoded.getString("password")));
        check(ID.equals(type.getMethod("g").invoke(null))
                && Integer.valueOf(34567).equals(type.getMethod("h").invoke(null))
                && Integer.valueOf(5180).equals(type.getMethod("e").invoke(null)));
        return "six_fields";
    }

    private String vivo(JSONObject offer) throws Exception {
        ClassLoader cl = loader(VIVO, VIVO_HASH);
        Class<?> model = cl.loadClass(VIVO + ".transfer.bean.TaskInfo");
        Class<?> gson = cl.loadClass("com.google.gson.Gson");
        Parcelable data = (Parcelable)gson.getMethod("fromJson", String.class, Class.class)
            .invoke(gson.getConstructor().newInstance(), offer.toString(), model);
        Parcel out = Parcel.obtain();
        try {
            data.writeToParcel(out, 0);
            out.setDataPosition(0);
            for (String key : new String[]{"id", "senderId", "senderName", "fileName", "mimeType"})
                check(offer.getString(key).equals(out.readString()));
            check(out.readInt() == offer.getInt("fileCount") && out.readLong() == offer.getLong("totalSize"));
            if (offer.has("thumbnail")) {
                out.setDataPosition(0);
                Object copy = ((Parcelable.Creator<?>)model.getField("CREATOR").get(null)).createFromParcel(out);
                check(out.dataAvail() == 0 && offer.get("thumbnail").equals(model.getField("h").get(copy))
                        && offer.getLong("thumbnail_width") == model.getField("i").getLong(copy)
                        && offer.getLong("thumbnail_height") == model.getField("j").getLong(copy));
            }
        } finally { out.recycle(); }
        return "offer_seven_fields";
    }

    private String vivoBle() throws Exception {
        Class<?> helper = loader(VIVO, VIVO_HASH).loadClass(VIVO + ".connect.ble.b");
        // The APK's helper class is package-private. Only its public static methods are used.
        var band = helper.getMethod("d", ParcelUuid.class);
        var brand = helper.getMethod("e", ParcelUuid.class);
        var encrypted = helper.getMethod("f", ParcelUuid.class);
        var unpad = helper.getMethod("k", byte[].class);
        var utf8 = helper.getMethod("c", byte[].class);
        for (var method : new java.lang.reflect.Method[]{band, brand, encrypted, unpad, utf8})
            method.setAccessible(true);

        // UUID, 5 GHz, encrypted handoff, brand. Include the APK's own brand as a control.
        for (int[] sample : new int[][]{{0x00ff, 0, 0, 0}, {0x01ff, 1, 0, 0},
                {0x02ff, 0, 1, 0}, {0x03ff, 1, 1, 0}, {0x0314, 1, 1, 1}}) {
            ParcelUuid uuid = ParcelUuid.fromString(String.format(java.util.Locale.ROOT,
                    "%08x-0000-1000-8000-00805f9b34fb", sample[0]));
            if (!Boolean.valueOf(sample[1] == 1).equals(band.invoke(null, uuid))
                    || !Boolean.valueOf(sample[2] == 1).equals(encrypted.invoke(null, uuid))
                    || !Integer.valueOf(sample[3]).equals(brand.invoke(null, uuid)))
                return "failed_vivo_ble_" + Integer.toHexString(sample[0]);
        }

        // Reproduce DeviceCache.q's slices here. Only unpadding and UTF-8 decoding
        // run in the APK. No ScanRecord construction, device access or radio use.
        String name = "anDrop-試験";
        for (String id : new String[]{ID, "AB" + "\0".repeat(12) + "AB"}) {
            byte[] primary = id.substring(0, 6).getBytes(StandardCharsets.US_ASCII);
            byte[] response = Arrays.copyOf((id.substring(6) + name).getBytes(StandardCharsets.UTF_8), 27);
            response[26] = 1;
            byte[] joined = Arrays.copyOf(primary, 16);
            System.arraycopy(response, 0, joined, 6, 10);
            byte[] label = Arrays.copyOfRange(response, 10, 26);
            if (!id.equals(utf8.invoke(null, unpad.invoke(null, (Object)joined)))
                    || !name.equals(utf8.invoke(null, unpad.invoke(null, (Object)label))))
                return "failed_vivo_ble_text";
        }
        return "ff01_plain_5g_ff02_enc_2g_ff03_enc_5g_id_name";
    }

    private void wire() {
        Intent reply = new Intent();
        String stage = "input";
        try {
            String frame = getIntent().getStringExtra("frame");
            if (getIntent().hasExtra("prepareGroup")) {
                stage = "group_key";
                switch (getIntent().getStringExtra("prepareGroup")) {
                    case "HONOR":
                        stage = "honor_control";
                        HonorGroup.decode(loader(HONOR, HONOR_HASH), loader(HONOR, HONOR_HASH), group());
                        stage = "honor_key";
                        reply.putExtra("key", HonorGroup.prepare(loader(HONOR, HONOR_HASH)));
                        break;
                    case "Xiaomi":
                        reply.putExtra("key", MiGroup.prepare(loader(MI, MI_HASH)));
                        break;
                    case "vivo":
                        reply.putExtra("key", VivoGroup.prepare(loader(VIVO, VIVO_HASH)));
                        break;
                    default: throw new IllegalArgumentException();
                }
            } else if (getIntent().hasExtra("groupOffer")) {
                stage = "group_wire";
                String offer = getIntent().getStringExtra("groupOffer");
                JSONObject decoded;
                switch (getIntent().getStringExtra("brand")) {
                    case "HONOR": decoded = HonorGroup.consume(offer); break;
                    case "Xiaomi": decoded = MiGroup.consume(offer); break;
                    case "vivo": decoded = VivoGroup.consume(offer); break;
                    default: throw new IllegalArgumentException();
                }
                reply.putExtra("group", decoded.toString());
            } else if (frame != null) {
                String prefix = "action:1:sendRequest?";
                check(frame.length() < 2048 && frame.startsWith(prefix));
                JSONObject offer = new JSONObject(frame.substring(prefix.length()));
                String id = offer.getString("id");
                check(id.matches("[0-9a-f]{32}") && id.equals(offer.get("taskId"))
                    && id.substring(0, 12).equals(offer.get("senderId"))
                    && "Local Mac".equals(offer.get("senderName")));
                String media = getIntent().getStringExtra("mediaProfile");
                if (media != null) {
                    byte[] archive = getIntent().getByteArrayExtra("archive");
                    check(media.matches("honor|vivo|xiaomi") && archive != null && archive.length > 0
                            && archive.length <= 4096 && offer.getString("fileName").matches("anDrop[.](pdf|jpg)")
                            && offer.getInt("fileCount") >= 1 && offer.getInt("fileCount") <= 2
                            && offer.getInt("totalSize") > 0 && offer.getInt("totalSize") <= 2048);
                    if (!"xiaomi".equals(media)) {
                        stage = media + "_media_zip";
                        boolean honor = "honor".equals(media);
                        ExtraOffers.mediaZip(honor ? loader(HONOR, HONOR_HASH) : loader(VIVO, VIVO_HASH),
                                archive, offer, honor);
                    }
                } else {
                    check("anDropFixture.txt".equals(offer.get("fileName"))
                            && "text/plain".equals(offer.get("mimeType"))
                            && Integer.valueOf(1).equals(offer.get("fileCount"))
                            && Integer.valueOf(13).equals(offer.get("totalSize")));
                }
                if (media == null || media.equals("vivo")) {
                    stage = "vivo_offer";
                    vivo(offer);
                }
                if (media == null || media.equals("xiaomi")) {
                    stage = "mi_mission";
                    ExtraOffers.xiaomi(loader(MI, MI_HASH), offer);
                }
                if (media == null || media.equals("honor")) {
                    stage = "honor_frame";
                    ExtraOffers.honor(loader(HONOR, HONOR_HASH), frame, offer);
                }
            } else {
                byte[] archive = getIntent().getByteArrayExtra("archive");
                check(archive != null && archive.length > 0 && archive.length <= 4096);
                stage = "honor_zip";
                ExtraOffers.honorZip(loader(HONOR, HONOR_HASH), archive);
                stage = "vivo_zip";
                reply.putExtra("returned", VivoArchive.roundTrip(loader(VIVO, VIVO_HASH), archive,
                        getIntent().getStringExtra("profile")));
            }
            setResult(RESULT_OK, reply);
        } catch (Throwable e) {
            while (e.getCause() != null && e.getCause() != e) e = e.getCause();
            setResult(RESULT_CANCELED, reply.putExtra("failure", stage + "_" + e.getClass().getSimpleName()));
        }
        finish();
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (!"ranchu".equals(Build.HARDWARE)) { finish(); return; }
        if (getIntent().hasExtra("appleName")) {
            try {
                check("local.androp.apple".equals(getCallingPackage()));
                byte[] name = getIntent().getByteArrayExtra("appleName");
                String verified = getIntent().hasExtra("appleUUID")
                        ? MiApple.verifyRecord(this, getIntent().getStringExtra("appleUUID"),
                                name, getIntent().getByteArrayExtra("raw"))
                        : HonorApple.verify(this, loader(HONOR, HONOR_HASH), name,
                                getIntent().getParcelableExtra("scan", ScanResult.class));
                Intent reply = new Intent().putExtra("verified", verified);
                if ("honor_apple_name".equals(verified) && getIntent().getBooleanExtra("channel", false)) {
                    ClassLoader cl = loader(HONOR, HONOR_HASH);
                    if (getIntent().getBooleanExtra("opening", false)) HonorChannel.opening(cl, reply);
                    else HonorChannel.addTestVectors(cl, reply, getIntent().getBooleanExtra("negotiate", false));
                }
                setResult(RESULT_OK, reply);
            } catch (Throwable e) {
                String stage = HonorDispatch.stage == null ? "" : HonorDispatch.stage + "_";
                while (true) {
                    if (HonorDispatch.stage != null) {
                        for (StackTraceElement frame : e.getStackTrace()) {
                            if (frame.getClassName().matches("[a-z][a-z0-9]{0,4}")) {
                                stage += frame.getClassName() + "_" + frame.getLineNumber() + "_";
                                break;
                            }
                        }
                    }
                    if (e.getCause() == null || e.getCause() == e) break;
                    e = e.getCause();
                }
                setResult(RESULT_CANCELED, new Intent().putExtra("failure", stage.replace("-", "") + e.getClass().getSimpleName()));
            }
            finish();
            return;
        }
        if (getIntent().hasExtra("groupSender")) {
            String stage = "encode";
            try {
                check("local.androp.group".equals(getCallingPackage()));
                String key = getIntent().getStringExtra("receiverKey");
                JSONObject group = SenderInput.parse(getIntent().getStringExtra("groupSender"), key);
                String wire;
                Intent reply = new Intent();
                boolean nativeAd = getIntent().getBooleanExtra("nativeAd", false);
                switch (getIntent().getStringExtra("profile")) {
                    case "honor":
                        ClassLoader honor = loader(HONOR, HONOR_HASH);
                        if (nativeAd) {
                            stage = "honor_scan";
                            HonorGroup.checkScan(honor, getIntent().getParcelableExtra("scan", ScanResult.class));
                            reply.putExtra("parsed", true);
                            stage = "honor_encode";
                        }
                        wire = HonorGroup.encode(honor, group, key);
                        break;
                    case "xiaomi":
                        ClassLoader mi = loader(MI, MI_HASH);
                        try {
                            MiGroup.checkScan(mi, getIntent().getParcelableExtra("scan", ScanResult.class));
                        } catch (Throwable ignored) {
                            setResult(RESULT_CANCELED, new Intent().putExtra("failure", "mi_scan"));
                            finish();
                            return;
                        }
                        wire = MiGroup.encode(mi, group, key);
                        break;
                    case "vivo":
                        ClassLoader vivo = loader(VIVO, VIVO_HASH);
                        if (nativeAd) {
                            stage = "vivo_scan";
                            VivoGroup.checkScan(vivo, getIntent().getParcelableExtra("scan", ScanResult.class));
                            reply.putExtra("parsed", true);
                            stage = "vivo_encode";
                        }
                        wire = VivoGroup.encode(vivo, group, key);
                        reply.putExtra("returned", VivoArchive.create(vivo));
                        break;
                    default: throw new AssertionError();
                }
                setResult(RESULT_OK, reply.putExtra("encoded", wire));
            } catch (Throwable failure) {
                Throwable root = failure.getCause() == null ? failure : failure.getCause();
                setResult(RESULT_CANCELED, new Intent().putExtra("failure", stage + "_" + root.getClass().getSimpleName()));
            }
            finish();
            return;
        }
        if ("local.androp.wire".equals(getCallingPackage())) { wire(); return; }
        String result;
        try {
            switch (String.valueOf(getIntent().getStringExtra("profile"))) {
                case "Xiaomi": result = xiaomi(); break;
                case "DirectOffer": result = directOffer(); break;
                case "MiDirectZip":
                    ClassLoader sender = loader(MI, MI_HASH);
                    for (int count = 1; count <= 2; ++count) {
                        byte[] zip = MiGroup.archive(sender, count);
                        try (var file = openFileOutput("direct-" + count + ".b64", MODE_PRIVATE)) {
                            file.write(java.util.Base64.getEncoder().encode(zip));
                        }
                    }
                    result = "direct_mi_zip";
                    break;
                case "MiMacScan": result = MiMacScan.check(loader(MI, MI_HASH)); break;
                case "MiApple": result = MiApple.check(loader(MI, MI_HASH)); break;
                case "MiCandidate": result = MiCandidate.check(this, loader(MI, MI_HASH)); break;
                case "MiPacket": result = MiPacket.check(this, loader(MI, MI_HASH)); break;
                case "MiFileSend": result = MiFileSend.check(loader(MI, MI_HASH)); break;
                case "MiExchange": result = MiExchange.run(this, getIntent(), loader(MI, MI_HASH)); break;
                case "MiVersions": result = MiVersions.check(this, loader(MI, MI_HASH)); break;
                case "VivoTar": result = VivoTar.check(this); break;
                case "VivoBle": result = vivoBle(); break;
                case "VivoSrp": result = VivoSrp.check(this); break;
                case "VivoPair": result = VivoPair.check(this); break;
                case "VivoLink": VivoLink.begin(this); return;
                case "HonorRoute": result = HonorRoute.check(this, loader(HONOR, HONOR_HASH)); break;
                case "HonorAuth": result = HonorAuth.check(this, loader(HONOR, HONOR_HASH)); break;
                case "VivoLan": result = VivoLan.check(this); break;
                case "VivoDiscovery": result = VivoDiscovery.check(this,
                        getIntent().getStringExtra("fixture"), false); break;
                case "VivoDiscoveryCN": result = VivoDiscovery.check(this,
                        getIntent().getStringExtra("fixture"), true); break;
                case "X300Archive": result = X300Archive.offer(this); break;
                case "X300Status": result = X300Archive.status(this, getIntent().getStringExtra("fixture")); break;
                case "HonorLanBKQ16": result = HonorLan.checkBkq16(RomDiscovery.bkq16(this),
                        getIntent().getStringExtra("fixture")); break;
                case "HonorDiscoveryBKQ16": result = HonorDiscovery.checkBkq16(this, RomDiscovery.bkq16(this)); break;
                case "HonorLanFAP": result = HonorLan.check(RomDiscovery.fap(this),
                        getIntent().getStringExtra("fixture"), true); break;
                case "HonorDiscoveryFAP": result = HonorDiscovery.check(this, RomDiscovery.fap(this)); break;
                case "VivoPc": result = VivoPc.run(this, getIntent(), loader(VIVO, VIVO_HASH)); break;
                case "vivo": result = vivo(new JSONObject()
                    .put("id", ID).put("senderId", ID.substring(0, 12)).put("senderName", "Local Mac")
                    .put("fileName", "anDropFixture.txt").put("fileCount", 1).put("number", "1")
                    .put("totalSize", 13).put("mimeType", "text/plain").put("wlan", true).put("taskId", ID));
                    break;
                case "HONOR": result = honor(); break;
                case "HonorLan": result = HonorLan.check(loader(HONOR, HONOR_HASH),
                        getIntent().getStringExtra("fixture")); break;
                case "HonorDiscovery": result = HonorDiscovery.check(this,
                        loader(HONOR, HONOR_HASH)); break;
                case "HonorHello": result = HonorHello.run(this, loader(HONOR, HONOR_HASH)); break;
                case "HonorWlan": result = HonorLan.opening(this, loader(HONOR, HONOR_HASH),
                        getIntent().getStringExtra("fixture")); break;
                case "HonorPort": result = HonorPort.check(this, loader(HONOR, HONOR_HASH)); break;
                case "HonorChannel": result = HonorChannel.check(this, loader(HONOR, HONOR_HASH)); break;
                case "HonorPreview": result = HonorChannel.readOffer(loader(HONOR, HONOR_HASH),
                        getIntent().getStringExtra("fixture")); break;
                case "HonorSupport":
                    Class<?> api = loader(HONOR, HONOR_HASH).loadClass("com.hihonor.hmtpsdk.HmtpNativeInterface");
                    result = (boolean)api.getMethod("loadJni").invoke(null) ? "native_loaded" : "native_unavailable";
                    break;
                default: finish(); return;
            }
        } catch (Throwable e) {
            while (e.getCause() != null && e.getCause() != e) e = e.getCause();
            result = "failed_" + e.getClass().getSimpleName();
            for (StackTraceElement site : e.getStackTrace()) {
                if (site.getClassName().equals(VivoShareCandidate.class.getName())
                        || site.getClassName().equals(VivoFirstContact.class.getName())) {
                    result += "_fixture_" + site.getLineNumber();
                    break;
                }
            }
        }
        try (var file = openFileOutput("state", MODE_PRIVATE)) {
            file.write(result.getBytes(StandardCharsets.US_ASCII));
        } catch (Exception e) { throw new IllegalStateException(e); }
        finish();
    }
}
