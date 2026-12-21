// SPDX-License-Identifier: GPL-3.0-only
// Host-side packaging only. Copy entire class definitions, including their
// original constructors, methods and access flags. Never load the sample.
import com.android.tools.smali.dexlib2.Opcode;
import com.android.tools.smali.dexlib2.Opcodes;
import com.android.tools.smali.dexlib2.dexbacked.CDexBackedDexFile;
import com.android.tools.smali.dexlib2.dexbacked.DexBackedDexFile;
import com.android.tools.smali.dexlib2.iface.MethodImplementation;
import com.android.tools.smali.dexlib2.iface.instruction.Instruction;
import com.android.tools.smali.dexlib2.iface.instruction.formats.Instruction3rc;
import com.android.tools.smali.dexlib2.iface.reference.MethodReference;
import com.android.tools.smali.dexlib2.immutable.ImmutableClassDef;
import com.android.tools.smali.dexlib2.immutable.ImmutableMethod;
import com.android.tools.smali.dexlib2.immutable.ImmutableMethodImplementation;
import com.android.tools.smali.dexlib2.immutable.ImmutableMethodParameter;
import com.android.tools.smali.dexlib2.immutable.instruction.ImmutableInstruction11x;
import com.android.tools.smali.dexlib2.immutable.instruction.ImmutableInstruction35c;
import com.android.tools.smali.dexlib2.immutable.reference.ImmutableMethodReference;
import com.android.tools.smali.dexlib2.writer.io.FileDataStore;
import com.android.tools.smali.dexlib2.writer.pool.DexPool;
import java.io.ByteArrayInputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.HexFormat;
import java.util.Set;
import java.util.zip.ZipInputStream;

final class SelectEntry {
    private static final Opcodes API = Opcodes.forApi(29);

    static byte[] checkedBytes(Path file, String sha256) throws Exception {
        byte[] data = Files.readAllBytes(file);
        String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data));
        if (!sha256.equals(digest)) throw new IllegalArgumentException(file.getFileName().toString());
        return data;
    }

    static void copy(DexPool pool, Path file, String sha256, String prefix,
                     String... names) throws Exception {
        byte[] data = checkedBytes(file, sha256);
        copyClasses(pool, new CDexBackedDexFile(API, Arrays.copyOfRange(data, 64, data.length)),
                prefix, names);
    }

    private static void copyClasses(DexPool pool, DexBackedDexFile dex, String prefix,
                                    String... names) {
        Set<String> wanted = new HashSet<>();
        for (String name : names) wanted.add("L" + prefix + name + ";");
        for (var cls : dex.getClasses()) {
            if (wanted.remove(cls.getType())) pool.internClass(cls);
        }
        if (!wanted.isEmpty()) throw new IllegalStateException("Missing classes: " + wanted);
    }

    static void copyConnectTypes(DexPool pool, Path file) throws Exception {
        byte[] data = checkedBytes(file,
                "989438f95a80590246ecb67a806a83d7c61850597a2e530c9c75c5ee15d1ad29");
        try (var zip = new ZipInputStream(new ByteArrayInputStream(data))) {
            for (var entry = zip.getNextEntry(); entry != null; entry = zip.getNextEntry()) {
                if (!"classes.dex".equals(entry.getName())) continue;
                copyClasses(pool, new DexBackedDexFile(API, zip.readAllBytes()),
                        "com/huawei/softnet/connect/", "ConnectOption", "ConnectOption$Builder",
                        "ConnectOption$1", "Strategy", "Strategy$1");
                return;
            }
        }
        throw new IllegalStateException("Missing framework DEX");
    }

    static void copyConnectArgumentInstructions(DexPool pool, DexBackedDexFile dex) {
        String device = "Lcom/huawei/nearby/m/b;";
        String listener = "Lcom/huawei/nearby/m/a;";
        var caller = "Lcom/huawei/nearby/j/g;->f(" + device + listener + ")Z";
        for (var cls : dex.getClasses()) {
            if (!"Lcom/huawei/nearby/j/g;".equals(cls.getType())) continue;
            for (var method : cls.getMethods()) {
                if (caller.equals(method.toString())) {
                    addArgumentProbe(pool, method.getImplementation(), device);
                    return;
                }
            }
        }
        throw new IllegalStateException("Missing ShareDiscAdapter.f");
    }

    private static void addArgumentProbe(DexPool pool,
            MethodImplementation original, String device) {
        var instructions = new ArrayList<Instruction>();
        if (original == null || original.getRegisterCount() != 13) {
            throw new IllegalStateException("Unexpected ShareDiscAdapter.f registers");
        }
        boolean callFound = false;
        int offset = 0;
        for (var instruction : original.getInstructions()) {
            // DEX code-unit offsets in the hash-pinned 4.2 caller. Copy the
            // constants, successful option construction and the four API operands.
            if ((offset >= 0x04 && offset < 0x06)
                    || (offset >= 0x22 && offset < 0x6d)
                    || (offset >= 0x78 && offset < 0x80)
                    || (offset >= 0x8f && offset < 0x97)) {
                instructions.add(instruction);
            }
            if (offset == 0x97) {
                callFound = isConnectCall(instruction);
                break;
            }
            offset += instruction.getCodeUnits();
        }
        if (!callFound) throw new IllegalStateException("Unexpected connectDevice call site");

        String probe = "Llocal/androp/share42/OemConnectArguments;";
        String capture = "Llocal/androp/share42/ConnectArguments;";
        String string = "Ljava/lang/String;";
        String result = "[Ljava/lang/Object;";
        // Only this test class is generated. It preserves the model in v11,
        // skips callback construction and SDK/service acquisition, and returns the operands.
        instructions.add(new ImmutableInstruction35c(Opcode.INVOKE_STATIC, 4, 5, 6, 7, 8, 0,
                new ImmutableMethodReference(capture, "capture",
                        List.of(string, string, string, "Ljava/lang/Object;"), result)));
        instructions.add(new ImmutableInstruction11x(Opcode.MOVE_RESULT_OBJECT, 0));
        instructions.add(new ImmutableInstruction11x(Opcode.RETURN_OBJECT, 0));
        var method = new ImmutableMethod(probe, "from", List.of(
                new ImmutableMethodParameter(device, Set.of(), null)), result,
                0x9, Set.of(), Set.of(), new ImmutableMethodImplementation(
                        12, instructions, List.of(), List.of()));
        pool.internClass(new ImmutableClassDef(probe, 0x11, "Ljava/lang/Object;",
                List.of(), null, Set.of(), List.of(), List.of(method)));
    }

    private static boolean isConnectCall(Instruction instruction) {
        if (instruction.getOpcode() != Opcode.INVOKE_VIRTUAL_RANGE
                || !(instruction instanceof Instruction3rc call)
                || call.getStartRegister() != 4 || call.getRegisterCount() != 6
                || !(call.getReference() instanceof MethodReference)) {
            return false;
        }
        return ("Lcom/huawei/softnet/HwConnection;->connectDevice("
                + "Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;"
                + "Lcom/huawei/softnet/connect/ConnectOption;"
                + "Lcom/huawei/softnet/connect/ConnectionCallback;)I")
                .equals(call.getReference().toString());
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
