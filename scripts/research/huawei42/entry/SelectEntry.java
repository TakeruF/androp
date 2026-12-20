// SPDX-License-Identifier: GPL-3.0-only
// Host-side packaging only. Copy entire class definitions, including their
// original constructors, methods and access flags. Never load the sample.
import com.android.tools.smali.dexlib2.Opcodes;
import com.android.tools.smali.dexlib2.dexbacked.CDexBackedDexFile;
import com.android.tools.smali.dexlib2.writer.io.FileDataStore;
import com.android.tools.smali.dexlib2.writer.pool.DexPool;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.Set;

final class SelectEntry {
    private static final Opcodes API = Opcodes.forApi(29);

    private static void copy(DexPool pool, Path file, String sha256, String prefix,
                             String... names) throws Exception {
        byte[] data = Files.readAllBytes(file);
        String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data));
        if (!sha256.equals(digest)) throw new IllegalArgumentException(file.getFileName().toString());
        var dex = new CDexBackedDexFile(API, Arrays.copyOfRange(data, 64, data.length));
        Set<String> wanted = new HashSet<>();
        for (String name : names) wanted.add("L" + prefix + name + ";");
        for (var cls : dex.getClasses()) {
            if (wanted.remove(cls.getType())) pool.internClass(cls);
        }
        if (!wanted.isEmpty()) throw new IllegalStateException("Missing classes: " + wanted);
    }

    public static void main(String[] args) throws Exception {
        Path root = Path.of("build/rom-huawei-42/verified");
        var pool = new DexPool(API);
        copy(pool, root.resolve("HwNearby.vdex"),
             "2531b2315d58f6874e0c8c8c38ca1a8bf6da6e7d326a40f42c3c9a363708e185",
             "com/huawei/nearby/", "m/b");
        copy(pool, root.resolve("HuaweiShare.vdex"),
             "4eb0022e4185fd1e1c124bb549da1ad89eded239928bf3f71d35bb63a517d163",
             "com/huawei/android/hwshare/common/", "NearByDeviceEx", "NearByDeviceEx$a", "NearByDeviceEx$b");
        copy(pool, root.resolve("nearbysdk.vdex"),
             "216b61a1d9d7c4d530ed7349b8e7cb695c5495e56397c9362bdfd155833e0ae2",
             "com/huawei/nearbysdk/",
             "NearbyConfig", "NearbyConfig$BusinessTypeEnum", "NearbyConfig$DiscoveryType",
             "NearbyDevice", "NearbyDevice$Builder",
             "NearbyDevice$1", "NearbySDKUtils", "HwLog", "PublishListener", "PublishListenerTransport",
             "PublishListenerTransport$1", "IPublishListener", "IPublishListener$Default",
             "IPublishListener$Stub", "IPublishListener$Stub$Proxy", "DTCP/fileinfo/IDTCPSerialize",
             "DTCP/fileinfo/BaseShareInfo", "DTCP/fileinfo/BaseShareInfo$BaseShareInfoCreate",
             "DTCP/fileinfo/BaseShareInfo$ShareInfoException", "DTCP/fileinfo/BasePreviewInfo",
             "DTCP/fileinfo/BasePreviewInfo$BasePreviewInfoCreator", "DTCP/fileinfo/BaseFilePreviewInfo",
             "DTCP/fileinfo/FilePreviewInfo", "DTCP/fileinfo/FileShareInfo",
             "DTCP/fileinfo/FileShareInfo$FileShareInfoItem",
             "DTCP/fileinfo/FileShareInfo$FileShareInfoItem$FileShareInfoItemCreator",
             "DTCP/fileinfo/DFTPFileInfo", "DTCP/fileinfo/DFTPFileInfo$BigFileInfo",
             "DTCP/fileinfo/DFTPFileInfo$TarFileInfo", "DTCP/fileinfo/MediaPreviewInfo",
             "DTCP/fileinfo/TextPreviewInfo", "DTCP/fileinfo/TextShareInfo", "util/TlvUtils");
        var out = new FileDataStore(Path.of("build/overnight-1219/job44/oem.dex").toFile());
        try {
            pool.writeTo(out);
        } finally {
            out.close();
        }
    }
}
