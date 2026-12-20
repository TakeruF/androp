// SPDX-License-Identifier: GPL-3.0-only
package local.androp.honorframework;

import java.lang.reflect.InvocationTargetException;

/** JVM only. Not compiled into the guest. */
public final class ResultTest {
    private static void check(boolean value) {
        if (!value) throw new AssertionError();
    }

    private static final class Broken {
        static final int value = initialize();
        static int initialize() { throw new IllegalStateException(); }
    }

    private static final class NullDependency {
        static final Object dependency = null;
        static final Class<?> type = dependency.getClass();
    }

    private static final class Opaque extends RuntimeException {
        @Override public String getMessage() { throw new AssertionError(); }
        @Override public String toString() { throw new AssertionError(); }
        @Override public StackTraceElement[] getStackTrace() { throw new AssertionError(); }
    }

    private static final class UnreadableCause extends ExceptionInInitializerError {
        int reads;
        @Override public Throwable getCause() {
            reads++;
            throw new IllegalStateException();
        }
    }

    private static String initializedFailure(Result out, Throwable cause) {
        return out.failure(new InvocationTargetException(new ExceptionInInitializerError(cause)));
    }

    public static void main(String[] args) throws Exception {
        Result out = new Result();
        out.write(new byte[0]);
        check(!out.written());
        try {
            Result.class.getConstructor(String.class);
            throw new AssertionError();
        } catch (NoSuchMethodException expected) {
            check(out.failure(expected).equals("method_lookup 0"));
        }
        try {
            Class.forName(Broken.class.getName());
            throw new AssertionError();
        } catch (ExceptionInInitializerError expected) {
            check(out.failure(new InvocationTargetException(expected)).equals("initializer_state 0"));
        }
        try {
            Class.forName(NullDependency.class.getName());
            throw new AssertionError();
        } catch (ExceptionInInitializerError expected) {
            check(out.failure(new InvocationTargetException(expected)).equals("initializer_null 0"));
        }
        check(out.failure(new ExceptionInInitializerError("private")).equals("initializer 0"));
        check(initializedFailure(out, new Opaque()).equals("initializer_other 0"));
        check(initializedFailure(out, new IllegalArgumentException()).equals("initializer_argument 0"));
        check(initializedFailure(out, new IllegalStateException(new NullPointerException()))
                .equals("initializer_null 0"));
        check(initializedFailure(out, new ExceptionInInitializerError(new SecurityException()))
                .equals("initializer_denied 0"));
        check(initializedFailure(out, new ClassNotFoundException()).equals("initializer_missing_class 0"));
        check(initializedFailure(out, new UnsatisfiedLinkError()).equals("initializer_native 0"));
        check(out.failure(new NoClassDefFoundError().initCause(
                new ExceptionInInitializerError(new NullPointerException()))).equals("initializer_null 0"));
        check(out.failure(new NullPointerException("private")).equals("error 0"));

        Throwable boundary = new ExceptionInInitializerError(new NullPointerException());
        for (int i = 0; i < 14; i++) boundary = new InvocationTargetException(boundary);
        check(out.failure(boundary).equals("initializer_null 0"));
        check(out.failure(new InvocationTargetException(boundary)).equals("initializer 0"));
        UnreadableCause hidden = new UnreadableCause();
        Throwable last = hidden;
        for (int i = 0; i < 15; i++) last = new InvocationTargetException(last);
        check(out.failure(last).equals("initializer 0") && hidden.reads == 0);
        check(out.failure(hidden).equals("initializer 0") && hidden.reads == 1);
        Throwable cyclic = new RuntimeException();
        cyclic.initCause(new ExceptionInInitializerError(cyclic));
        check(out.failure(cyclic).equals("initializer 0"));
        check(out.failure(new InvocationTargetException(new NoSuchMethodError("private")))
                .equals("no_such_method 0"));
        check(out.failure(new LinkageError("private")).equals("linkage 0"));
        check(out.failure(new VerifyError("private")).equals("verify 0"));
        check(out.failure(new IllegalAccessError("private")).equals("access 0"));
        check(out.failure(new IllegalAccessException("private")).equals("access 0"));
        check(out.failure(new InvocationTargetException(new SecurityException("private")))
                .equals("denied 0"));
        check(out.failure(new AssertionError()).equals("invalid 0"));
        check(out.failure(new NoClassDefFoundError("Failed resolution of: Lexample/Private;"))
                .equals("missing_class 0"));
        check(out.failure(new ClassNotFoundException("example.Private")).equals("missing_class 0"));
        check(out.failure(new UnsatisfiedLinkError("dlopen failed: library \"libexample.so\" not found"))
                .equals("native 0"));
        check(out.failure(new ClassNotFoundException() {
            @Override public String getMessage() { throw new AssertionError(); }
        }).equals("missing_class 0"));

        Throwable nested = new NoSuchMethodError();
        for (int i = 0; i < 15; i++) nested = new InvocationTargetException(nested);
        check(out.failure(nested).equals("no_such_method 0"));
        check(out.failure(new InvocationTargetException(nested)).equals("error 0"));

        out.write(new byte[]{1, 2}, 1, 1);
        check(out.written());
        check(out.failure(new RuntimeException("private")).equals("error 1"));
        check(out.failure(new NoSuchMethodError()).equals("no_such_method 1"));
        check(initializedFailure(out, new NullPointerException()).equals("initializer_null 1"));
        Result single = new Result();
        single.write(0);
        check(single.written());
    }
}
