#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Compare synthetic /service_msg payloads with OpenHarmony's nstackx C codec.

The input for encode and output for decode use a JSON object with strings
module, deviceId and messageHex. Binary files contain only the CoAP payload.
No ROM, anDrop imports, networking or on-device code is involved.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
DEFAULT_SOURCE = HERE.parents[3] / 'build/huawei-research/communication_t2stack'
REVISION = '31448e0839d111ff99213c7de15aea6622e7c300'

# https://github.com/openharmony/communication_t2stack
# Keep the original notices, limits, packed CoapMsgUnit, GetServiceMsgFrameLen,
# GetUnitInfo, ParseServiceMsgFrame and CreateServiceMsgFrame verbatim.
SOURCES = (
    ('nstackx_util/interface/nstackx_struct.h',
     '26384bd0b086e1e3781b6cfa745a7b1d85e5d5878b82d5ccc3b622a6e4bb581d', ((1, 15), (28, 30))),
    ('nstackx_ctrl/include/coap_discover/coap_discover.h',
     '855a922cc0f048c981b27bea5b0a6b497f251e44f2414f928e289419a593aa2f', ((1, 15), (25, 27), (34, 40))),
    ('nstackx_ctrl/core/coap_discover/coap_discover.c',
     'cb3ad8e238698a20c6ed6641dbb2a33684539fc0a176de89c461f9fbbb978df0',
     ((1, 15), (513, 601), (959, 1010))),
)


@contextmanager
def reference(source=DEFAULT_SOURCE):
    """Build the pinned C functions once in a temporary directory."""
    with TemporaryDirectory(prefix='androp-t2-') as temporary:
        root = Path(temporary)
        with (root / 'codec.inc').open('wb') as out:
            for name, digest, ranges in SOURCES:
                data = (Path(source) / name).read_bytes()
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError(f'expected {name} from communication_t2stack {REVISION}')
                lines = data.splitlines(keepends=True)
                for first, last in ranges:
                    out.write(f'#line {first} "{name}"\n'.encode())
                    out.writelines(lines[first - 1:last])
        executable = root / 'reference'
        subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-I', root,
                        HERE / 'driver.c', '-o', executable], check=True)
        yield Codec(executable)


class Codec:
    def __init__(self, executable):
        self.executable = executable

    def _run(self, mode, data):
        result = subprocess.run([self.executable, mode], input=data, stdout=subprocess.PIPE, timeout=5)
        if result.returncode == 2:
            raise ValueError(f'reference {mode} rejected input')
        result.check_returncode()
        return result.stdout

    def encode(self, fields):
        module, device = fields['module'].encode(), fields['deviceId'].encode()
        if not module or not device or b'\0' in module or b'\0' in device:
            raise ValueError('expected nonempty module and deviceId without NULs')
        return self._run('encode', b'\0'.join((module, device, bytes.fromhex(fields['messageHex']))))

    def decode(self, data):
        module, device, message = self._run('decode', data).split(b'\0', 2)
        return dict(module=module.decode(), deviceId=device.decode(), messageHex=message.hex())


def selftest(codec):
    # Independent short vector includes a binary zero, not a C string message.
    sample = dict(module='m', deviceId='d', messageHex='00ff')
    frame = bytes.fromhex('0011 01 0002 6d00 02 0002 6400 03 0002 00ff')
    if codec.encode(sample) != frame or codec.decode(frame) != sample:
        raise RuntimeError('reference failed known vector')
    for fields in (dict(module='com.huawei.android.instantshare+hwshare', deviceId='test-42',
                        messageHex='7b7d'),
                   dict(module='m'*63, deviceId='d'*95, messageHex=bytes(range(256)).hex()*2)):
        if codec.decode(codec.encode(fields)) != fields:
            raise RuntimeError('reference round trip failed')
    for bad in (frame[:-1], frame[:2] + b'\2' + frame[3:], frame[:6] + b'x' + frame[7:]):
        try:
            codec.decode(bad)
        except ValueError:
            continue
        raise RuntimeError('reference unexpectedly accepted malformed input')
    print(f'OK communication_t2stack {REVISION} (3 valid, 3 invalid)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=DEFAULT_SOURCE, help=f'local t2stack at {REVISION}')
    commands = parser.add_subparsers(dest='mode', required=True)
    commands.add_parser('selftest')
    for name in ('encode', 'decode'):
        command = commands.add_parser(name)
        command.add_argument('input', type=Path)
        command.add_argument('output', type=Path)
    args = parser.parse_args()
    try:
        with reference(args.source) as codec:
            if args.mode == 'selftest':
                selftest(codec)
                return
            with args.input.open('rb') as stream:
                data = stream.read(8193)
            if len(data) > 8192:
                raise ValueError('oversized test input')
            if args.mode == 'encode':
                result = codec.encode(json.loads(data))
            else:
                result = (json.dumps(codec.decode(data)) + '\n').encode()
            args.output.write_bytes(result)
    except (OSError, ValueError, KeyError, AttributeError, TypeError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
