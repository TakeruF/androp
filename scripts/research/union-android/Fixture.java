// SPDX-License-Identifier: GPL-3.0-only
// Synthetic BLE data for local interoperability tests. See README.md and assets.
package com.takeruf.androp.catlab;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.UUID;

final class Fixture {
    static final String NAME = "anDropLab";
    static final UUID DISCOVERY = UUID.fromString("00003331-0000-1000-8000-008123456789");
    static final UUID SERVICE = shortUuid("9955");
    static final UUID STATUS = shortUuid("9954");
    static final UUID P2P = shortUuid("9953");

    // Compare each layout against itself, changing only the response key.
    static final String[] COMPARISON = {"mi-unknown", "mi-zero", "vivo", "vivo-ffff", "honor", "honor-ffff"};

    final UUID primaryKey;
    final UUID responseKey;
    final byte[] primary;
    final byte[] response = new byte[27];

    private static UUID shortUuid(String hex) {
        return UUID.fromString("0000" + hex + "-0000-1000-8000-00805f9b34fb");
    }

    Fixture(String mode, byte[] token) {
        if (token.length != 2) throw new IllegalArgumentException("Expected a two-byte token");
        boolean split = true;
        switch (mode) {
            case "vivo-ffff":
            case "honor-ffff":
            case "vivo":
            case "iqoo":
            case "honor":
                primaryKey = shortUuid(mode.startsWith("honor") ? "038c" : mode.equals("iqoo") ? "0315" : "0314");
                responseKey = shortUuid(mode.endsWith("-ffff") ? "ffff" : "0000");
                break;
            case "meizu":
                primaryKey = shortUuid("0332");
                responseKey = shortUuid("0100");
                break;
            case "nubia":
                primaryKey = shortUuid("0342");
                responseKey = shortUuid("0034");
                break;
            case "lenovo":
                primaryKey = shortUuid("0164");
                responseKey = shortUuid("0703");
                break;
            case "cat":
                split = false;
                primaryKey = shortUuid("01ff");
                responseKey = shortUuid("ffff");
                break;
            case "mi":
            case "mi-zero":
            case "mi-unknown":
                split = false;
                primaryKey = shortUuid("011e");
                responseKey = shortUuid(mode.equals("mi") ? "0120" : mode.equals("mi-zero") ? "0000" : "ffff");
                break;
            default:
                throw new IllegalArgumentException("Unknown fixture");
        }
        if (split) {
            // A lab-only 16-byte sequence, with intentionally different ends.
            // Never read a device ID, owner name, serial number or account.
            String id = String.format(java.util.Locale.ROOT, "AB%02X%02X01234567CD", token[0], token[1]);
            byte[] bytes = id.getBytes(StandardCharsets.US_ASCII);
            primary = Arrays.copyOf(bytes, 6);
            System.arraycopy(bytes, mode.equals("lenovo") ? 0 : 6, response, 0, 10);
        } else {
            primary = Arrays.copyOf(token, 6);
            System.arraycopy(token, 0, response, 8, 2);
        }
        byte[] name = NAME.getBytes(StandardCharsets.UTF_8);
        System.arraycopy(name, 0, response, 10, name.length);
        response[26] = 1;
    }
}
