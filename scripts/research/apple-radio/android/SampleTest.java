// SPDX-License-Identifier: GPL-3.0-only
package local.androp.radio;

import java.util.HexFormat;
import java.util.UUID;
import static local.androp.radio.Sample.*;
import static local.androp.radio.Sample.Match.*;
import static local.androp.radio.Sample.Signal.*;

public final class SampleTest {
    private static final String LAB = "0303f0ff";
    private static final String EXTRA = "03038188";
    private static final String BOTH = "0503f0ff8188";
    private static final String FIRST = "110748000000000000090807060504030201";
    private static final String NEXT = "1106210f0e0d0c0b0a090807060504030201";
    private static final String NAME = "04094c6162";
    private static final String EBES = "050845424553";
    private static final String RAW = "0a097f04170141424c6162";
    private static final UUID COMMON = java.util.UUID.fromString("0000fff0-0000-1000-8000-00805f9b34fb");
    private static final UUID OTHER = java.util.UUID.fromString("00008881-0000-1000-8000-00805f9b34fb");
    private static final UUID ONE = java.util.UUID.fromString("01020304-0506-0708-0900-000000000048");
    private static final UUID TWO = java.util.UUID.fromString("01020304-0506-0708-090a-0b0c0d0e0f21");

    private static void check(boolean value) {
        if (!value) throw new AssertionError();
    }

    private static byte[] parse(String hex) { return HexFormat.of().parseHex(hex); }

    private static Scan inspect(String hex) {
        Scan scan = new Scan();
        check(scan.observe(parse(hex), null));
        return scan;
    }

    private static void noExact(String hex) {
        Scan scan = inspect(hex);
        check(!scan.first.contains(EXACT) && !scan.split.contains(EXACT) && !scan.control.contains(EXACT));
    }

    private static void malformed(String hex) {
        noExact(hex);
        check(inspect(hex).signals.contains(Signal.MALFORMED));
    }

    private static String pad(String hex, int width) {
        return hex + "00".repeat(width - hex.length() / 2);
    }

    // Reconstruct the field combinations seen on an OPPO PLG110, not the
    // original raw packets. The global name flag can be true for sample 3
    // even when samples 1 and 2 never received any name.
    private static void physicalComparison() {
        Scan concurrent = new Scan();
        concurrent.observe(parse(FIRST + BOTH), lastNonLab(ONE, OTHER));
        concurrent.observe(parse(NEXT + BOTH), lastNonLab(TWO, OTHER));
        concurrent.observe(parse(BOTH + RAW), OTHER);
        check(concurrent.signals.contains(FFF0_WITH_NAME));
        check(concurrent.signals.contains(Signal.EXTRA_UUID));
        for (var row : java.util.List.of(concurrent.first, concurrent.split)) {
            check(row.contains(Match.UUID) && row.contains(Match.EXTRA_UUID));
            check(row.contains(LAST_DIFFERENT) && !row.contains(LAST_MATCH));
            check(!row.contains(NAME_PRESENT) && !row.contains(EXACT));
        }
        check(concurrent.control.contains(EXACT));

        Scan isolated = new Scan();
        isolated.observe(parse(FIRST + LAB + NAME), lastNonLab(ONE, COMMON));
        isolated.observe(parse(NEXT + LAB + EBES), lastNonLab(TWO, COMMON));
        isolated.observe(parse(LAB + RAW), null);
        check(isolated.first.contains(LAST_MATCH) && isolated.split.contains(LAST_MATCH));
        check(!isolated.signals.contains(Signal.EXTRA_UUID));
        for (var row : java.util.List.of(isolated.first, isolated.split, isolated.control))
            check(row.contains(EXACT) && !row.contains(LAST_DIFFERENT));
    }

    private static void nativeLab() {
        // The same fixed seed as NativeLab.swift and test_native_union_radio.py.
        String discovery = "110789674523810000800010000031330000";
        String primary = "0916ff02313233343536";
        String name = "616e44726f702d41424344";
        String local = "0c09" + name;
        String reply = "1e16ffff37383930616263643132" + name + "000000000001";
        String frame = "020106" + discovery + primary + reply;
        check(parse(frame).length == 62);
        check(inspect(frame).nativeLab.contains(Union.EXACT));
        check(inspect(frame + local).nativeLab.contains(Union.EXACT));
        check(inspect(frame.replace("1107", "1106")).nativeLab.contains(Union.EXACT));
        check(inspect(local).nativeLab.equals(java.util.EnumSet.of(Union.LOCAL_NAME)));
        check(inspect("03033133" + local).nativeLab.equals(java.util.EnumSet.of(Union.LOCAL_NAME)));
        check(inspect(discovery + local).nativeLab.contains(Union.FIRST));
        check(!inspect(EXTRA + frame).nativeLab.contains(Union.FIRST));
        for (String invalid : new String[]{local, discovery + local, primary + reply, EXTRA + frame,
                frame + "ff", frame + primary, frame + reply, frame + discovery,
                frame + "04161a1800", frame + "06201a18000000",
                frame + "12218967452381000080001000003133000000",
                frame.replace("ff02", "ff01"), frame.replace("ff02", "02ff"),
                frame.replace("313233", "313333"), frame.replace("343536", "343567"),
                frame.replace("61626364", "61626365"), frame.replace("41424344", "41424345"),
                frame.replace("000000000001", "000000000101"), frame.substring(0, 122) + "02",
                frame.replace(primary,"0816ff023132333435"), frame.substring(0,122).replace("1e16", "1d16"),
                frame + local.replace("4344","4345"), frame + local + local,
                frame.replace("616e44726f702d", "616e44726f702e")})
            check(!inspect(invalid).nativeLab.contains(Union.EXACT));
        Scan separate = inspect(discovery + primary);
        separate.observe(parse(discovery + reply), null);
        separate.observe(parse(local), null);
        check(!separate.nativeLab.contains(Union.EXACT));
        check(!(separate.nativeLab.contains(Union.PRIMARY) && separate.nativeLab.contains(Union.RESPONSE)));
        check(separate.observe(parse(frame), null));
        check(!separate.observe(parse(discovery + local), null));
        check(separate.nativeLab.contains(Union.EXACT));
        for (int i = 0; i < frame.length(); i += 2)
            check(!inspect(frame.substring(0, i)).nativeLab.contains(Union.EXACT));
        System.out.println("Native Lab 0.2 advertisement checks passed");
    }

    private static void honorLab() {
        String fcf8 = "0303f8fc";
        String mta = "110789674523810000800010000031330000";
        String honorName = "0a097f04120141424c6162";
        // The host can announce both HONOR Lab and anDrop's 8881 service.
        for (String ids : new String[]{"0503f8fc8188", "05038188f8fc"}) {
            check(inspect("020106" + ids + honorName).honor == Honor.EXACT);
            check(inspect("020106" + ids + RAW).honor == Honor.FCF8_ONLY);
        }
        // The legacy FFF0 control name must never satisfy the FCF8 check.
        check(inspect(fcf8 + RAW).honor == Honor.FCF8_ONLY);
        check(inspect(fcf8 + RAW.replace("0a09", "0a08")).honor == Honor.FCF8_ONLY);
        check(inspect(LAB + RAW).honor == Honor.NONE);
        check(inspect(LAB + RAW).control.contains(EXACT));
        check(!inspect(LAB + honorName).control.contains(EXACT));
        String shortName = honorName.replace("0a09", "0a08");
        for (String uuid : new String[]{fcf8, "0302f8fc", "0505f8fc0000",
                "1107fb349b5f8000008000100000f8fc0000", "05038188f8fc", "0502f8fc8188"}) {
            check(inspect(uuid + honorName).honor == Honor.EXACT);
            check(inspect(shortName + uuid).honor == Honor.EXACT);
            check(inspect(pad("020106" + uuid, 31) + shortName + "0000").honor == Honor.EXACT);
            check(inspect(mta + uuid + honorName).honor == Honor.MIXED);
            check(inspect(uuid + honorName + mta.replace("1107", "1106")).honor == Honor.MIXED);
        }
        check(inspect(fcf8 + EXTRA + honorName).honor == Honor.EXACT);
        // A short UUID that resembles the Union marker is not the custom 128-bit UUID.
        check(inspect(fcf8 + "03033133" + honorName).honor == Honor.EXACT);
        check(inspect(fcf8 + honorName + NAME).honor == Honor.INVALID);
        check(inspect(fcf8 + honorName + "ff").honor == Honor.INVALID);
        check(inspect(pad(fcf8, 30) + honorName).honor == Honor.INVALID);
        check(inspect(fcf8 + NAME).honor == Honor.FCF8_ONLY);
        check(inspect(fcf8 + honorName.replace("0a09", "0b09") + "00").honor == Honor.FCF8_ONLY);
        check(inspect(fcf8 + honorName.replace("0a09", "0aff")).honor == Honor.FCF8_ONLY);
        check(inspect("0303fcf8" + honorName).honor == Honor.NAME_ONLY);
        check(inspect("0316f8fc" + honorName).honor == Honor.NAME_ONLY);
        check(inspect(mta).honor == Honor.NONE);
        check(inspect(LAB + NAME).honor == Honor.NONE);
        byte[] frame = parse(fcf8 + honorName);
        for (int i = frame.length - 9; i < frame.length; i++) {
            byte[] changed = frame.clone();
            changed[i] ^= 1;
            check(inspect(HexFormat.of().formatHex(changed)).honor == Honor.FCF8_ONLY);
        }
        for (int i = 0; i < frame.length; i++)
            check(inspect(HexFormat.of().formatHex(frame, 0, i)).honor != Honor.EXACT);
        Scan split = inspect(fcf8);
        split.observe(parse(honorName), null);
        check(split.honor != Honor.EXACT);
        check(split.observe(parse(fcf8 + honorName + mta), null));
        check(split.honor == Honor.MIXED);
        check(split.observe(parse(fcf8 + honorName), null));
        split.observe(parse(mta), null);
        check(split.honor == Honor.EXACT);
        System.out.println("HONOR FCF8 advertisement checks passed");
    }

    public static void main(String[] args) {
        honorLab();
        nativeLab();
        physicalComparison();
        Scan empty = new Scan();
        check(empty.observe(null, null) && empty.signals.contains(CALLBACK));
        check(!empty.observe(null, null));
        check(inspect("020106").signals.size() == 1);
        check(inspect(LAB).signals.contains(FFF0));
        check(inspect(LAB).control.isEmpty());
        check(inspect(LAB + "0409546167").signals.contains(FFF0_WITH_NAME));
        check(inspect(LAB + "0409546167").control.isEmpty());
        check(inspect(FIRST).first.contains(Match.UUID));
        check(inspect(NEXT).split.contains(Match.UUID));
        check(inspect(NAME).first.contains(NAME_EXACT));
        check(inspect(EBES).split.contains(NAME_EXACT));
        check(inspect(RAW).control.contains(NAME_EXACT));
        check(inspect(LAB + FIRST + EBES).first.contains(NAME_PRESENT));
        check(inspect("020106" + LAB + FIRST + "020afe" + NAME + "0000").first.contains(EXACT));
        check(inspect(EBES + NEXT + "0302f0ff").split.contains(EXACT));
        check(inspect(RAW.replace("0a09", "0a08") + LAB).control.contains(EXACT));
        check(inspect("0505f0ff0000" + RAW).control.contains(EXACT));
        check(inspect("1107fb349b5f8000008000100000f0ff0000" + RAW).control.contains(EXACT));

        // CoreBluetooth can add another 16-bit service to all three samples.
        check(inspect(BOTH + FIRST + NAME).first.contains(EXACT));
        check(inspect(BOTH + NEXT + EBES).split.contains(EXACT));
        check(inspect(BOTH + RAW).control.contains(EXACT));
        check(inspect(EXTRA + FIRST + LAB + NAME).first.contains(EXACT));
        check(inspect(LAB + NEXT + EBES + EXTRA).split.contains(EXACT));
        check(inspect("05028188f0ff" + RAW).control.contains(EXACT));
        check(inspect(BOTH + FIRST + NAME).signals.contains(Signal.EXTRA_UUID));
        check(inspect(EXTRA + LAB + RAW).signals.contains(Signal.EXTRA_UUID));
        check(!inspect(LAB + RAW).signals.contains(Signal.EXTRA_UUID));
        check(!inspect(EXTRA).signals.contains(Signal.EXTRA_UUID));

        // Real Android list order is checked independently from raw AD matching.
        Scan order = new Scan();
        UUID firstLast = lastNonLab(lastNonLab(lastNonLab(null, OTHER), ONE), COMMON);
        check(order.observe(parse(BOTH + FIRST + NAME), firstLast));
        check(order.first.contains(LAST_MATCH) && order.split.isEmpty());
        check(order.observe(parse(BOTH + NEXT + EBES), lastNonLab(TWO, OTHER)));
        check(order.split.contains(LAST_DIFFERENT) && !order.split.contains(LAST_MATCH));
        check(order.observe(parse(BOTH + NEXT + EBES), lastNonLab(TWO, COMMON)));
        check(order.split.contains(LAST_MATCH));
        check(order.observe(parse(BOTH + RAW), OTHER));
        check(!order.first.contains(LAST_DIFFERENT) && !order.control.contains(LAST_DIFFERENT));

        // The scan response may start after a zero-filled 31-byte legacy region.
        Scan padded = inspect(pad("020106" + BOTH + FIRST, 31) + NAME + "0000");
        check(padded.first.contains(EXACT) && padded.signals.contains(PADDED));
        check(inspect(pad(LAB, 31) + NEXT + EBES).split.contains(EXACT));
        check(inspect(pad(LAB, 31) + RAW).control.contains(EXACT));
        malformed(pad(LAB, 30) + RAW);
        malformed(pad(LAB, 32) + RAW);
        malformed(pad(LAB, 25) + "ff0000000000" + RAW);
        malformed(LAB + RAW + "ff");
        malformed(LAB + RAW.substring(0, RAW.length()-2));
        malformed(LAB + "0403818800" + RAW);
        malformed(LAB + RAW + "00" + NAME);

        // Different callbacks cannot supply the required fields for one another.
        Scan separate = inspect(LAB + FIRST);
        check(separate.observe(parse(NAME), null));
        check(separate.first.contains(NAME_EXACT) && !separate.first.contains(TOGETHER));
        check(!separate.first.contains(EXACT));
        check(separate.observe(parse(RAW), null));
        check(!separate.control.contains(EXACT));
        noExact(FIRST + NAME);
        noExact(NEXT + EBES);
        noExact(LAB + NAME);
        noExact(LAB + FIRST + EBES);
        noExact(LAB + NEXT + "0408454245");
        noExact(LAB + FIRST + "05094c616200");
        noExact(LAB + RAW.replace("1701", "1700"));
        noExact(RAW);
        noExact("0303fff0" + RAW);
        noExact(LAB + LAB + RAW);
        noExact(LAB + "050501020304" + RAW);
        noExact(LAB + FIRST + NEXT + NAME);
        noExact(LAB + FIRST + NAME + NAME);
        noExact(LAB + "110701020304050607080900000000000048" + NAME);
        noExact("0516f0ff0000" + RAW);
        noExact(LAB + "0cff" + RAW);
        noExact("");
        Scan extra = inspect(LAB + "2107" + FIRST.substring(4) + NEXT.substring(4) + NAME);
        check(extra.first.contains(Match.EXTRA_UUID) && !extra.first.contains(EXACT));
        check(extra.split.contains(Match.UUID));
        check(inspect(LAB + RAW + NAME).control.contains(MULTIPLE_NAMES));
        System.out.println("Radio diagnostic checks passed");
    }
}
