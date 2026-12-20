// SPDX-License-Identifier: GPL-3.0-only
import com.android.tools.smali.baksmali.Baksmali;
import com.android.tools.smali.baksmali.BaksmaliOptions;
import com.android.tools.smali.dexlib2.Opcodes;
import com.android.tools.smali.dexlib2.dexbacked.CDexBackedDexFile;
import com.android.tools.smali.dexlib2.dexbacked.DexBackedDexFile;
import java.io.File;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;

class Decode {
    public static void main(String[] argv) throws Exception {
        var input = Files.readAllBytes(Path.of(argv[0]));
        var bytes = Arrays.copyOfRange(input, Integer.parseInt(argv[1]), input.length);
        DexBackedDexFile dex = bytes[0] == 'c'
                ? new CDexBackedDexFile(Opcodes.forApi(29), bytes)
                : new DexBackedDexFile(Opcodes.forApi(26), bytes);
        System.out.println(dex.getClasses().size());

        var opts = new BaksmaliOptions();
        opts.allowOdex = true;
        opts.debugInfo = false;
        opts.accessorComments = false;
        opts.codeOffsets = true;
        if (!Baksmali.disassembleDexFile(dex, new File(argv[2]), 3, opts)) {
            throw new Error("Baksmali disassembly failed");
        }
    }
}
