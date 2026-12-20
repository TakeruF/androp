// SPDX-License-Identifier: GPL-3.0-only
package com.takeruf.androp.catlab;

import java.util.HexFormat;

public final class FixtureTest {
    private static void check(String mode, String primary, String response) {
        Fixture f = new Fixture(mode, new byte[]{0x12, (byte) 0x98});
        assert f.primaryKey.toString().startsWith("0000" + primary + "-");
        assert f.responseKey.toString().startsWith("0000" + response + "-");
        assert HexFormat.of().formatHex(f.primary).equals("129800000000");
        assert HexFormat.of().formatHex(f.response).equals(
            "00000000000000001298616e44726f704c61620000000000000001");
        // Legacy BLE budget includes Flags, the 128-bit UUID, and 16-bit data headers.
        assert 3 + 18 + 4 + f.primary.length == 31;
        assert 4 + f.response.length == 31;
    }

    private static void checkSplit(String mode, String primary, String response) {
        Fixture f = new Fixture(mode, new byte[]{0x12, (byte) 0x98});
        assert f.primaryKey.toString().startsWith("0000" + primary + "-");
        assert f.responseKey.toString().startsWith("0000" + response + "-");
        assert HexFormat.of().formatHex(f.primary).equals("414231323938");
        String value = mode.equals("lenovo") ? "41423132393830313233" : "30313233343536374344";
        assert HexFormat.of().formatHex(f.response).equals(value + "616e44726f704c61620000000000000001");
        assert f.primary.length == 6 && f.response.length == 27;
    }

    public static void main(String[] args) {
        check("cat", "01ff", "ffff");
        check("mi", "011e", "0120");
        check("mi-unknown", "011e", "ffff");
        checkSplit("vivo", "0314", "0000");
        checkSplit("iqoo", "0315", "0000");
        checkSplit("honor", "038c", "0000");
        checkSplit("meizu", "0332", "0100");
        checkSplit("nubia", "0342", "0034");
        checkSplit("lenovo", "0164", "0703");
        check("mi-zero", "011e", "0000");
        checkSplit("vivo-ffff", "0314", "ffff");
        checkSplit("honor-ffff", "038c", "ffff");
        byte[] token = {(byte) 0xde, (byte) 0xad};
        for (int i = 0; i < Fixture.COMPARISON.length; i += 2) {
            Fixture a = new Fixture(Fixture.COMPARISON[i], token);
            Fixture b = new Fixture(Fixture.COMPARISON[i+1], token);
            assert a.primaryKey.equals(b.primaryKey);
            assert !a.responseKey.equals(b.responseKey);
            assert java.util.Arrays.equals(a.primary, b.primary);
            assert java.util.Arrays.equals(a.response, b.response);
        }
        try {
            new Fixture("other", new byte[2]);
            throw new AssertionError("Accepted unknown mode");
        } catch (IllegalArgumentException expected) {
            System.out.println("All synthetic advertisement checks passed.");
        }
    }
}
