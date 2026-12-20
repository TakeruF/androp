// SPDX-License-Identifier: GPL-3.0-only
package local.androp.fixture;

import com.vivo.castsdk.source.httpServer.controller.upload.CacheAbsPath;
import java.io.File;
import java.util.Set;

/** Receives an explicit set of flat fixture names and a new private directory. */
public final class VivoOutputPath extends CacheAbsPath {
    private final File root;
    private final Set<String> names;

    public VivoOutputPath(File root, Set<String> names) {
        this.root = root;
        this.names = names;
    }

    @Override public String getPath() {
        String name = getOriginalPath();
        if (!names.contains(name) || !name.equals(new File(name).getName()))
            throw new IllegalArgumentException();
        File file = new File(root, name);
        if (file.exists()) throw new IllegalStateException();
        return file.getAbsolutePath();
    }
}
