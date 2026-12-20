#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Compare anDrop's DTCP blocks with bounded offline ARM64 serialization.

Requires Unicorn and the owner's exact local HarmonyOS 7 binary. This exercises
one image's block writer, header reader and receive-length checks, not a device,
older firmware, authentication, sockets, storage, or a complete transfer. No
vendor code or data is written out. Only synthetic test inputs are used.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys


SUPPORTED_SHA256 = '59c798c005be435fac0879b1eaedd4a4030ef34e6e05235ccf866ca3ced9ce85'
FRAME = 8192
MAX_PAYLOAD = FRAME - 6
INPUT, VECTOR, MAGIC = 0x400000, 0x404000, 0x405000
HEAP, STACK = 0x500000, 0x608000


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class Reference:
    def __init__(self, binary):
        from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
        from unicorn import arm64_const as arm

        require(hashlib.sha256(binary).hexdigest() == SUPPORTED_SHA256, 'unrecognized reference binary')
        require(binary[:6] == b'\x7fELF\x02\x01' and struct.unpack_from('<H', binary, 18)[0] == 183,
                'expected little-endian AArch64 ELF')
        self.arm = arm
        self.x = [getattr(arm, f'UC_ARM64_REG_X{i}') for i in range(31)]
        self.hook_code = UC_HOOK_CODE
        self.uc = uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.mem_map(0, 0x290000)
        phoff = struct.unpack_from('<Q', binary, 32)[0]
        stride, count = struct.unpack_from('<HH', binary, 54)
        for index in range(count):
            kind, _, offset, address, _, size, _, _ = struct.unpack_from(
                '<IIQQQQQQ', binary, phoff + index * stride)
            if kind == 1:
                uc.mem_write(address, binary[offset:offset + size])
        for start in (INPUT, HEAP, STACK - 0x8000):
            uc.mem_map(start, 0x10000)

    def run(self, start, registers, allowed, stops, stubs):
        """Stop on every unreviewed transition. No guest calls reach host APIs."""
        uc = self.uc
        for n, register in enumerate(self.x):
            uc.reg_write(register, registers.get(n, 0))
        uc.reg_write(self.arm.UC_ARM64_REG_SP, STACK)
        reached = []

        def step(machine, pc, size, _):
            if pc in stops:
                reached.append(pc)
                machine.emu_stop()
            elif pc in stubs:
                args = [machine.reg_read(r) for r in self.x[:4]]
                result = stubs[pc](*args)
                if result is not None:
                    machine.reg_write(self.x[0], result)
                machine.reg_write(self.arm.UC_ARM64_REG_PC, machine.reg_read(self.x[30]))
            elif not any(lo <= pc < hi for lo, hi in allowed):
                raise ValueError(f'unexpected reference control flow at {pc:#x}')

        hook = uc.hook_add(self.hook_code, step)
        try:
            uc.emu_start(start, 0x28fffc, count=256)
        finally:
            uc.hook_del(hook)
        require(len(reached) == 1, 'reference did not reach a recognized boundary')
        return reached[0]

    def encode(self, data):
        require(1 <= len(data) <= MAX_PAYLOAD, 'invalid synthetic input')
        uc = self.uc
        uc.mem_write(INPUT, data)
        # Fixed-capacity replacements for libc++ vectors. Nonzero backing memory
        # makes missing explicit fill bytes observable, even across test cases.
        uc.mem_write(HEAP, b'\xa5' * 0x10000)
        vectors = {}

        def append(obj, content):
            if obj not in vectors:
                require(len(vectors) < 4, 'unexpected vector count')
                ptr = HEAP + FRAME * len(vectors)
                vectors[obj] = (ptr, ptr)
            base, end = vectors[obj]
            require(end + len(content) <= base + FRAME, 'oversized reference vector')
            if content:
                uc.mem_write(end, content)
            end += len(content)
            vectors[obj] = (base, end)
            uc.mem_write(obj, struct.pack('<QQQ', base, end, base + FRAME))

        def push(obj, value, *_):
            append(obj, bytes(uc.mem_read(value, 1)))

        def insert(obj, position, first, last):
            require(position == vectors[obj][1], 'unexpected middle insertion')
            require(0 <= last - first <= FRAME, 'invalid reference range')
            append(obj, bytes(uc.mem_read(first, last - first)) if last > first else b'')

        def copy(obj, first, last, _):
            require(first == INPUT and last == INPUT + len(data), 'unexpected payload range')
            append(obj, bytes(uc.mem_read(first, last - first)))

        def fill(obj, count, value, _):
            require(count <= FRAME, 'invalid fill count')
            append(obj, bytes(uc.mem_read(value, 1)) * count)

        self.run(0x17afac, {1: INPUT, 2: len(data), 8: VECTOR},
                 [(0x17afac, 0x17b09c), (0x17b5dc, 0x17b5e8), (0x17b618, 0x17b628)],
                 {0x17b09c}, {0x12d524: push, 0x17b15c: insert, 0x17b2c0: copy, 0x17b350: fill})
        base, end = vectors[VECTOR]
        return bytes(uc.mem_read(base, end - base))

    def set_expected_magic(self, magic):
        # The service normally initializes this vector during startup. Populate
        # it using the native writer's two bytes, not a second independent claim
        # about the value of an uninitialized global.
        require(len(magic) == 2, 'unexpected marker length')
        self.uc.mem_write(MAGIC, magic)
        self.uc.mem_write(0x266668, struct.pack('<QQQ', MAGIC, MAGIC + 2, MAGIC + 2))

    def decode(self, frame, remaining):
        require(len(frame) == FRAME and remaining > 0, 'invalid synthetic frame or budget')
        payloads = []
        requests = []

        def read_frame(_, buffer, size, unused):
            requests.append(size)
            require(buffer == INPUT and size == len(frame), 'unexpected reference read')
            self.uc.mem_write(buffer, frame)
            return len(frame)

        def write_data(_, fd, pointer, size):
            require(pointer == INPUT + 6 and 1 <= size <= MAX_PAYLOAD, 'unexpected reference write')
            payloads.append(bytes(self.uc.mem_read(pointer, size)))
            return size

        # Run one receive-loop iteration up to accounting, including the actual
        # marker check at 0x17a7cc and the big-endian length reader at 0x17a934.
        # Error boundaries stop before any logging or further processing.
        end = self.run(0x17a5ec, {19: remaining, 20: INPUT, 22: VECTOR, 23: VECTOR},
                       [(0x17a5ec, 0x17a650), (0x17a7cc, 0x17a800),
                        (0x17a824, 0x17a82c), (0x17a934, 0x17a940)],
                       {0x17a650, 0x17a800, 0x17a6f8},
                       {0x16d77c: read_frame, 0x17a82c: write_data})
        require(requests == [FRAME], 'receive did not request one full block')
        require(len(payloads) == int(end == 0x17a650), 'inconsistent native result')
        return payloads[0] if payloads else None


def investigate(binary):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'Sources'))
    try:
        from huawei_dtcp import DTCPError, decode_block, encode_block
    finally:
        sys.path.pop(0)

    def require_refusal(frame, remaining):
        try:
            decode_block(frame, remaining=remaining)
        except DTCPError:
            return
        raise ValueError('anDrop accepted an invalid synthetic block')

    ref = Reference(binary)
    sample = ref.encode(b'\x00')
    ref.set_expected_magic(sample[:2])
    lengths = (1, 2, 13, 127, 128, 255, 256, 257, 4095, 4096, 8185, 8186)
    for size in lengths:
        payload = bytes((31 * i + 7) % 256 for i in range(size))
        native = ref.encode(payload)
        local = encode_block(payload)
        require(len(native) == FRAME and native == local, 'different encoded blocks')
        require(ref.decode(local, size) == payload, 'native receive mismatch')
        require(decode_block(native, remaining=size) == payload, 'anDrop receive mismatch')

    malformed = [
        bytes([sample[0] ^ 1]) + sample[1:],
        sample[:1] + bytes([sample[1] ^ 1]) + sample[2:],
        *(sample[:2] + struct.pack('>I', n) + sample[6:] for n in (0, 8187, 8192, 0xffffffff)),
    ]
    for raw in malformed:
        require(ref.decode(raw, 2 * FRAME) is None, 'native length or marker gate changed')
        require_refusal(raw, 2 * FRAME)

    # The isolated native iteration is not the complete service. Our local
    # block decoder additionally refuses to exceed the accepted size, or to
    # ignore nonzero bytes in a writer's normally zero-filled suffix.
    padded = sample[:-1] + b'\x01'
    over_budget = ref.encode(b'xy')
    require_refusal(padded, 1)
    require_refusal(over_budget, 1)
    return {
        'binary_sha256': SUPPORTED_SHA256,
        'scope': 'single-block serializer and receiver, synthetic inputs, vector and I/O stubs',
        'reader_magic_source': 'native writer output supplied to uninitialized global',
        'marker_hex': sample[:2].hex(), 'frame_bytes': len(sample),
        'roundtrip_payload_lengths': list(lengths),
        'malformed_cases_rejected_by_both': len(malformed),
        'reference_would_accept_nonzero_padding': ref.decode(padded, 1) == b'\x00',
        'reference_would_exceed_remaining_one_byte': ref.decode(over_budget, 1) == b'xy',
        'androp_rejects_nonzero_padding_and_overshoot': True,
        'live_transport_verified': False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    report = investigate(parser.parse_args().binary.read_bytes())
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
