// SPDX-License-Identifier: GPL-3.0-only
package local.androp.radio;

import java.util.Arrays;
import java.util.EnumSet;
import java.util.UUID;
import java.nio.charset.StandardCharsets;

/** Compare one callback's raw AD fields. Keep only diagnostic flags across callbacks. */
enum Sample {
    SHORT(new byte[]{0x48, 0, 0, 0, 0, 0, 0, 9, 8, 7, 6, 5, 4, 3, 2, 1},
            new byte[]{'L', 'a', 'b'}),
    SPLIT(new byte[]{0x21, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1},
            new byte[]{'E', 'B', 'E', 'S'}),
    CONTROL(null, new byte[]{0x7f, 4, 0x17, 1, 0x41, 0x42, 'L', 'a', 'b'}),
    HONOR(null, new byte[]{0x7f, 4, 0x12, 1, 0x41, 0x42, 'L', 'a', 'b'});

    // On-air UUIDs are little-endian. A stack may expand a short Bluetooth UUID.
    private static final byte[] FFF0_16 = {(byte)0xf0, (byte)0xff};
    private static final UUID LAB = UUID.fromString("0000fff0-0000-1000-8000-00805f9b34fb");
    private static final UUID FIRST_ID = UUID.fromString("01020304-0506-0708-0900-000000000048");
    private static final UUID SPLIT_ID = UUID.fromString("01020304-0506-0708-090a-0b0c0d0e0f21");
    private static final byte[] FFF0_32 = {(byte)0xf0, (byte)0xff, 0, 0};
    private static final byte[] FFF0_128 = {(byte)0xfb, 0x34, (byte)0x9b, 0x5f, (byte)0x80,
            0, 0, (byte)0x80, 0, 0x10, 0, 0, (byte)0xf0, (byte)0xff, 0, 0};
    private static final byte[] FCF8_16 = {(byte)0xf8, (byte)0xfc};
    private static final byte[] FCF8_32 = {(byte)0xf8, (byte)0xfc, 0, 0};
    private static final byte[] FCF8_128 = {(byte)0xfb, 0x34, (byte)0x9b, 0x5f, (byte)0x80,
            0, 0, (byte)0x80, 0, 0x10, 0, 0, (byte)0xf8, (byte)0xfc, 0, 0};
    private final byte[] uuid;
    private final byte[] name;

    Sample(byte[] uuid, byte[] name) {
        this.uuid = uuid;
        this.name = name;
    }

    enum Signal { CALLBACK, FFF0, NAME, FFF0_WITH_NAME, PADDED, MALFORMED, EXTRA_UUID }
    enum Union { UUID, FIRST, LOCAL_NAME, PRIMARY, RESPONSE, ID, END, NAME, AMBIGUOUS, EXACT }
    // Ordered by diagnostic priority. A result always describes a single callback.
    enum Honor { NONE, NAME_ONLY, FCF8_ONLY, INVALID, MIXED, EXACT }
    enum Match { UUID, NAME_PRESENT, NAME_EXACT, WITH_FFF0, TOGETHER,
        EXTRA_UUID, MULTIPLE_NAMES, MALFORMED, EXACT, LAST_MATCH, LAST_DIFFERENT }

    static UUID lastNonLab(UUID previous, UUID current) {
        return LAB.equals(current) ? previous : current;
    }

    static final class Scan {
        final EnumSet<Signal> signals = EnumSet.noneOf(Signal.class);
        final EnumSet<Match> first = EnumSet.noneOf(Match.class);
        final EnumSet<Match> split = EnumSet.noneOf(Match.class);
        final EnumSet<Match> control = EnumSet.noneOf(Match.class);
        EnumSet<Union> nativeLab = EnumSet.noneOf(Union.class);
        Honor honor = Honor.NONE;

        boolean observe(byte[] bytes, UUID lastNonLab) {
            boolean changed = signals.add(Signal.CALLBACK);
            if (bytes == null) return changed;
            Frame frame = new Frame();
            if (!frame.parse(bytes)) changed |= signals.add(Signal.MALFORMED);
            if (frame.lab) changed |= signals.add(Signal.FFF0);
            if (frame.names > 0) changed |= signals.add(Signal.NAME);
            if (frame.lab && frame.names > 0) changed |= signals.add(Signal.FFF0_WITH_NAME);
            if (frame.padded) changed |= signals.add(Signal.PADDED);
            Honor observed = frame.honorResult();
            if (observed.compareTo(honor) > 0) {
                honor = observed;
                changed = true;
            }
            // Keep one best report, never the union of observations from different devices.
            EnumSet<Union> candidate = frame.nativeLab.inspect(bytes, frame.valid, frame.names);
            if (score(candidate) > score(nativeLab)) {
                nativeLab = candidate;
                changed = true;
            }
            changed |= SHORT.match(frame, first);
            changed |= SPLIT.match(frame, split);
            changed |= CONTROL.match(frame, control);
            if (lastNonLab != null && frame.valid && frame.lab) {
                if (frame.markers.contains(SHORT)) changed |= first.add(
                        FIRST_ID.equals(lastNonLab) ? Match.LAST_MATCH : Match.LAST_DIFFERENT);
                if (frame.markers.contains(SPLIT)) changed |= split.add(
                        SPLIT_ID.equals(lastNonLab) ? Match.LAST_MATCH : Match.LAST_DIFFERENT);
            }
            if (first.contains(Match.EXTRA_UUID) || split.contains(Match.EXTRA_UUID)
                    || control.contains(Match.EXTRA_UUID)) changed |= signals.add(Signal.EXTRA_UUID);
            return changed;
        }

        private static int score(EnumSet<Union> result) {
            if (result.contains(Union.EXACT)) return 100;
            return result.size() + (result.contains(Union.UUID) ? 20 : 0)
                    + (result.contains(Union.NAME) || result.contains(Union.LOCAL_NAME) ? 5 : 0)
                    - (result.contains(Union.AMBIGUOUS) ? 2 : 0);
        }
    }

    private boolean match(Frame frame, EnumSet<Match> row) {
        boolean marker = frame.markers.contains(this);
        boolean rawName = frame.matches.contains(this);
        if (!marker && !rawName) return false; // A generic FFF0 alone never identifies a sample.
        int previous = row.size();
        if (marker) row.add(Match.UUID);
        if (frame.names > 0) row.add(Match.NAME_PRESENT);
        if (rawName) row.add(Match.NAME_EXACT);
        if (frame.lab) row.add(Match.WITH_FFF0);
        if (frame.names > 1) row.add(Match.MULTIPLE_NAMES);
        if (!frame.valid) row.add(Match.MALFORMED);
        int required = (frame.lab ? 1 : 0) + (marker ? 1 : 0);
        if (frame.uuids > required) row.add(Match.EXTRA_UUID);
        // Use this frame only. Flags remembered from other observations never prove a match.
        if (frame.lab && rawName && (uuid == null || marker)) {
            row.add(Match.TOGETHER);
            // CoreBluetooth can co-advertise other 16-bit services. Additional 128-bit
            // markers could represent another sample, so those remain partial.
            if (frame.valid && frame.uuids - frame.extra16 == required && frame.names == 1)
                row.add(Match.EXACT);
        }
        return previous != row.size();
    }

    private static final class Frame {
        final NativeFrame nativeLab = new NativeFrame();
        final EnumSet<Sample> markers = EnumSet.noneOf(Sample.class);
        final EnumSet<Sample> matches = EnumSet.noneOf(Sample.class);
        int names, uuids, extra16;
        boolean lab, padded, valid, fcf8;

        Honor honorResult() {
            // Compare the nine raw name bytes, including control characters.
            boolean expectedName = matches.contains(HONOR);
            if (!fcf8) return expectedName ? Honor.NAME_ONLY : Honor.NONE;
            if (!valid || names > 1) return Honor.INVALID;
            // HnNearby routes the custom 128-bit Union UUID to MTA first.
            if (nativeLab.discovery != 0) return Honor.MIXED;
            return expectedName ? Honor.EXACT : Honor.FCF8_ONLY;
        }

        boolean parse(byte[] record) {
            for (int i = 0; i < record.length;) {
                int size = record[i++] & 0xff;
                if (size == 0) {
                    // Some controllers return a fixed 31-byte legacy advertising area
                    // followed by scan response AD structures. Allow only that exact gap.
                    while (i < record.length && record[i] == 0) i++;
                    if (i == record.length) break;
                    if (i != 31) return false;
                    padded = true;
                    continue;
                }
                if (size > record.length - i) return false;
                int end = i + size;
                int type = record[i++] & 0xff;
                if (type >= 0x02 && type <= 0x07) {
                    int width = type <= 3 ? 2 : type <= 5 ? 4 : 16;
                    if ((end - i) % width != 0) return false;
                    for (; i < end; i += width) {
                        uuids++;
                        if (width == 16) nativeLab.uuid(record, i, uuids);
                        byte[] labId = width == 2 ? FFF0_16 : width == 4 ? FFF0_32 : FFF0_128;
                        byte[] honorId = width == 2 ? FCF8_16 : width == 4 ? FCF8_32 : FCF8_128;
                        if (equalsAt(record, i, i + width, honorId)) fcf8 = true;
                        if (equalsAt(record, i, i + width, labId)) lab = true;
                        else if (width == 2) extra16++;
                        if (equalsAt(record, i, i + width, SHORT.uuid)) markers.add(SHORT);
                        if (equalsAt(record, i, i + width, SPLIT.uuid)) markers.add(SPLIT);
                    }
                } else if (type == 0x08 || type == 0x09) {
                    names++;
                    nativeLab.localName = i;
                    nativeLab.localLength = end - i;
                    if (equalsAt(record, i, end, SHORT.name)) matches.add(SHORT);
                    if (equalsAt(record, i, end, SPLIT.name)) matches.add(SPLIT);
                    if (equalsAt(record, i, end, CONTROL.name)) matches.add(CONTROL);
                    if (equalsAt(record, i, end, HONOR.name)) matches.add(HONOR);
                } else if (type == 0x16) {
                    nativeLab.serviceData(record, i, end);
                } else if (type == 0x20 || type == 0x21) {
                    // 32- and 128-bit service data also count toward vivo's
                    // two-entry limit. Neither belongs to the lab vector.
                    nativeLab.ambiguous = true;
                }
                i = end;
            }
            valid = true;
            return true;
        }

        private static boolean equalsAt(byte[] record, int start, int end, byte[] expected) {
            return Arrays.equals(record, start, end, expected, 0, expected.length);
        }
    }

    /** Native Lab 0.2. All offsets refer to this callback only. */
    private static final class NativeFrame {
        // 00003331-0000-1000-8000-008123456789, little endian on air.
        private static final byte[] DISCOVERY = {(byte)0x89, 0x67, 0x45, 0x23, (byte)0x81, 0, 0,
                (byte)0x80, 0, 0x10, 0, 0, 0x31, 0x33, 0, 0};
        private static final byte[] PREFIX = "anDrop-".getBytes(StandardCharsets.US_ASCII);
        private int discovery, primary = -1, response = -1, localName = -1, localLength;
        private boolean ambiguous;

        void uuid(byte[] bytes, int start, int position) {
            if (!Frame.equalsAt(bytes, start, start + 16, DISCOVERY)) return;
            if (discovery != 0) ambiguous = true;
            else discovery = position;
        }

        void serviceData(byte[] bytes, int start, int end) {
            if (end - start < 2) { ambiguous = true; return; }
            int key = (bytes[start] & 255) | ((bytes[start + 1] & 255) << 8);
            if (key == 0x02ff) {
                if (primary >= 0 || end - start != 8) ambiguous = true;
                else primary = start + 2;
            } else if (key == 0xffff) {
                if (response >= 0 || end - start != 29) ambiguous = true;
                else response = start + 2;
            } else {
                ambiguous = true;
            }
        }

        private static boolean label(byte[] bytes, int start) {
            if (!Frame.equalsAt(bytes, start, start + 7, PREFIX)) return false;
            for (int i = start + 7; i < start + 11; i++) {
                byte c = bytes[i];
                if (!(c >= '0' && c <= '9' || c >= 'A' && c <= 'F')) return false;
            }
            return true;
        }

        private static boolean hex(byte[] bytes, int start, int length) {
            for (int i = start; i < start + length; i++) {
                byte c = bytes[i];
                if (!(c >= '0' && c <= '9' || c >= 'a' && c <= 'f')) return false;
            }
            return true;
        }

        EnumSet<Union> inspect(byte[] bytes, boolean valid, int names) {
            EnumSet<Union> flags = EnumSet.noneOf(Union.class);
            if (localLength == 11 && label(bytes, localName)) flags.add(Union.LOCAL_NAME);
            if (discovery == 0) return flags;
            flags.add(Union.UUID);
            if (discovery == 1) flags.add(Union.FIRST);
            if (!valid || ambiguous || names > 1) flags.add(Union.AMBIGUOUS);
            if (primary >= 0) flags.add(Union.PRIMARY);
            if (response < 0) return flags;
            flags.add(Union.RESPONSE);
            if (bytes[response + 26] == 1) flags.add(Union.END);
            if (primary >= 0 && hex(bytes, primary, 6) && hex(bytes, response, 10)
                    && bytes[primary] == bytes[response + 8] && bytes[primary + 1] == bytes[response + 9])
                flags.add(Union.ID);
            // The display suffix is the last four digits of the 14-hex seed,
            // before its two repeated characters. A BLE local name alone never suffices.
            int name = response + 10;
            if (!label(bytes, name)) return flags;
            for (int i = 11; i < 16; i++) if (bytes[name + i] != 0) return flags;
            for (int i = 0; i < 4; i++)
                if (bytes[name + 7 + i] != Character.toUpperCase(bytes[response + 4 + i])) return flags;
            flags.add(Union.NAME);
            if (names > 0 && (localLength != 11
                    || !Arrays.equals(bytes, name, name + 11, bytes, localName, localName + 11)))
                flags.add(Union.AMBIGUOUS);
            if (flags.contains(Union.FIRST) && flags.contains(Union.ID) && flags.contains(Union.END)
                    && !flags.contains(Union.AMBIGUOUS)) flags.add(Union.EXACT);
            return flags;
        }
    }
}
