// SPDX-License-Identifier: GPL-3.0-only
package com.takeruf.androp.unionscan;

import java.util.List;

public final class ObservationTest {
    public static void main(String[] args) {
        byte[] raw = new byte[62];
        raw[23] = 1;
        raw[30] = -1;
        raw[34] = 1;
        raw[45] = 1;
        assert Observation.summarize(raw, List.of(new byte[6], new byte[27])).equals(
            "{\"match\":true,\"length\":62,\"nz23\":true,\"nz24\":false,\"nz25_30\":true,"
            + "\"nz35_44\":false,\"nz45_60\":true,\"nz61\":false,\"service6\":true,\"service27\":true}");
        assert Observation.summarize(new byte[31], List.of()).equals(
            "{\"match\":true,\"length\":31,\"nz23\":false,\"nz24\":false,\"nz25_30\":false,"
            + "\"nz35_44\":null,\"nz45_60\":null,\"nz61\":null,\"service6\":false,\"service27\":false}");
        for (int end : new int[]{23,24,30,44,60,61}) {
            assert Observation.nonzero(new byte[end], 0, end) == null;
            byte[] bytes = new byte[end+1];
            assert !Observation.nonzero(bytes, 0, end);
            bytes[end] = 1;
            assert Observation.nonzero(bytes, 0, end);
        }
        System.out.println("Observation range, redaction and service-data checks passed.");
    }
}
