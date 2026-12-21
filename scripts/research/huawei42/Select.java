// SPDX-License-Identifier: GPL-3.0-only
// Copy the offline discovery and request-argument test inputs from the verified samples.
// No Huawei code is loaded on the host. No services or app entry points are selected.
import com.android.tools.smali.dexlib2.Opcodes;
import com.android.tools.smali.dexlib2.dexbacked.CDexBackedDexFile;
import com.android.tools.smali.dexlib2.iface.Method;
import com.android.tools.smali.dexlib2.immutable.ImmutableClassDef;
import com.android.tools.smali.dexlib2.writer.io.FileDataStore;
import com.android.tools.smali.dexlib2.writer.pool.DexPool;
import java.io.File;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

class Select {
    public static void main(String[] args) throws Exception {
        var data = SelectEntry.checkedBytes(Path.of(args[0]),
                "2531b2315d58f6874e0c8c8c38ca1a8bf6da6e7d326a40f42c3c9a363708e185");
        var api = Opcodes.forApi(29);
        var input = new CDexBackedDexFile(api, Arrays.copyOfRange(data, 64, data.length));
        var pool = new DexPool(api);
        String base = "Lohos/softbus/discovery/";
        String fields = base + "protocol/discstructure/";
        var names = new HashSet<>(List.of(
            base + "common/DiscType;", base + "common/DiscType$a;",
            fields + "DiscStructure;", fields + "DiscStructure$a;", fields + "CoapFieldStructure;",
            base + "protocol/format/product/share/a;", "Lb/a/b/b/d/b/a;", "Lcom/huawei/nearby/m/b;"
        ));
        // Retain the actual hex decoder, store and model operations only. Do
        // not pull in unrelated utility initialization or any transport code.
        var selections = new HashMap<>(Map.of(
            "util/Util", Set.of("U"),
            "controller/d", Set.of("<clinit>", "a", "b", "d", "g", "h"),
            "controller/e", Set.of("<init>", "a", "D", "l"),
            "ble/advstack/d", Set.of("<init>", "I", "j"),
            "l/c/b", Set.of("<init>"), "l/g/g", Set.of("<init>")
        ));
        String prefix = "Lcom/huawei/nearby/";
        for (var cls : input.getClasses()) {
            if (names.remove(cls.getType())) pool.internClass(cls);
            if (!cls.getType().startsWith(prefix)) continue;
            var keep = selections.remove(cls.getType().substring(prefix.length(), cls.getType().length() - 1));
            if (keep == null) continue;
            var methods = new ArrayList<Method>();
            for (var method : cls.getMethods()) {
                if (keep.contains(method.getName())) methods.add(method);
            }
            pool.internClass(new ImmutableClassDef(cls.getType(), cls.getAccessFlags(), cls.getSuperclass(),
                cls.getInterfaces(), cls.getSourceFile(), cls.getAnnotations(), cls.getFields(), methods));
        }
        if (!names.isEmpty() || !selections.isEmpty()) throw new IllegalStateException("Missing types");
        if (args.length == 3) {
            var verified = Path.of(args[2]);
            SelectEntry.copyConnectTypes(pool, verified.resolve("hwframework.jar"));
            SelectEntry.copyConnectArgumentInstructions(pool, input);
            SelectEntry.copy(pool, verified.resolve("nearbysdk.vdex"),
                "216b61a1d9d7c4d530ed7349b8e7cb695c5495e56397c9362bdfd155833e0ae2",
                "com/huawei/nearbysdk/", "NearbyConfig", "NearbyConfig$BusinessTypeEnum",
                "NearbyConfig$DiscoveryType", "NearbyDevice", "NearbyDevice$Builder",
                "NearbyDevice$1", "NearbySDKUtils", "HwLog", "PublishListener", "PublishListenerTransport",
                "PublishListenerTransport$1", "IPublishListener", "IPublishListener$Default",
                "IPublishListener$Stub", "IPublishListener$Stub$Proxy");
            SelectEntry.copy(pool, verified.resolve("HuaweiShare.vdex"),
                "4eb0022e4185fd1e1c124bb549da1ad89eded239928bf3f71d35bb63a517d163",
                "com/huawei/android/hwshare/common/", "NearByDeviceEx", "NearByDeviceEx$a", "NearByDeviceEx$b");
        }
        var out = new FileDataStore(new File(args[1]));
        try {
            pool.writeTo(out);
        } finally {
            out.close();
        }
    }
}
