// SPDX-License-Identifier: GPL-3.0-only
// Compile-only signature of the PC Suite output-path API. Never packaged.
package com.vivo.castsdk.source.httpServer.controller.upload;

public abstract class CacheAbsPath {
    public String getOriginalPath() { throw new UnsupportedOperationException(); }
    public abstract String getPath();
}
