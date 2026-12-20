// SPDX-License-Identifier: GPL-3.0-only
package local.androp.honorframework;

import java.io.OutputStream;

/** Discard all output at the transport boundary. No header or payload inspection. */
final class Result extends OutputStream {
    private static final int MAX_CAUSES = 16;
    private volatile boolean written;

    @Override public void write(int ignored) { written = true; }

    @Override public void write(byte[] bytes, int off, int len) {
        java.util.Objects.checkFromIndexSize(off, len, bytes.length);
        if (len > 0) written = true;
    }

    boolean written() { return written; }

    // Classify by type alone. Never read messages, paths, symbols or stack frames.
    private static String kind(Throwable error, boolean initializing) {
        if (error instanceof SecurityException) return initializing ? "initializer_denied" : "denied";
        if (error.getClass().getName().equals("android.content.res.Resources$NotFoundException"))
            return initializing ? "initializer_resource" : "resource";
        if (error instanceof NoClassDefFoundError || error instanceof ClassNotFoundException)
            return initializing ? "initializer_missing_class" : "missing_class";
        if (error instanceof UnsatisfiedLinkError) return initializing ? "initializer_native" : "native";
        if (initializing) {
            if (error instanceof NullPointerException) return "initializer_null";
            if (error instanceof IllegalStateException) return "initializer_state";
            if (error instanceof IllegalArgumentException) return "initializer_argument";
            return "initializer_other";
        }
        if (error instanceof NoSuchMethodException) return "method_lookup";
        if (error instanceof NoSuchMethodError) return "no_such_method";
        if (error instanceof IllegalAccessError || error instanceof IllegalAccessException)
            return "access";
        if (error instanceof VerifyError) return "verify";
        if (error instanceof LinkageError) return "linkage";
        if (error instanceof AssertionError) return "invalid";
        return "error";
    }

    private static String classify(Throwable error) {
        // Preserve the first match outside class initialization. A later
        // NoClassDefFoundError can itself wrap the original initializer failure.
        String state = "error";
        boolean initializing = false;
        for (int depth = 1; depth <= MAX_CAUSES && error != null; depth++) {
            if (error instanceof ExceptionInInitializerError) {
                initializing = true;
                state = "initializer";
            } else if (initializing || state.equals("error")) {
                state = kind(error, initializing);
            }
            if (depth == MAX_CAUSES) break;
            try {
                error = error.getCause();
            } catch (Throwable unavailable) {
                break;
            }
        }
        return state;
    }

    String failure(Throwable error) {
        return classify(error) + (written ? " 1" : " 0");
    }
}
