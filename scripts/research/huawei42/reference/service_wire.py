# SPDX-License-Identifier: GPL-3.0-only
"""Run the pinned NSTACKX service request and callback without opening sockets."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from service_msg import DEFAULT_SOURCE, HERE, REVISION, SOURCES


CTRL = 'nstackx_ctrl'
UTIL = 'nstackx_util/interface/nstackx_struct.h'
FULL = f'{CTRL}/core/coap_discover'
MINI = f'{CTRL}/core/mini_discover/coap_adapter.c'
CUTS = (
    (UTIL, ((1, 15), (28, 32))),
    (f'{CTRL}/include/coap_discover/coap_discover.h', ((1, 15), (25, 27), (34, 61))),
    (f'{CTRL}/include/coap_discover/coap_client.h', ((1, 15), (28, 28), (31, 34))),
    (f'{CTRL}/include/coap_discover/coap_app.h', ((1, 15), (29, 29))),
    (f'{CTRL}/include/json_payload.h', ((1, 15), (25, 25))),
    (f'{CTRL}/core/nstackx_common.c', ((1, 15), (2182, 2192))),
    (f'{FULL}/coap_client.c', ((1, 15), (41, 41), (49, 102), (257, 371))),
    (f'{FULL}/coap_discover.c', ((1, 15), (87, 237), (513, 652), (959, 1038))),
)
DIGESTS = {name: digest for name, digest, _ in SOURCES} | {
    f'{CTRL}/include/coap_discover/coap_client.h': '1aa7edb33f9440a887757249334494009b17f2b4897b3becea751857f21c819d',
    f'{CTRL}/include/coap_discover/coap_app.h': '7619348a7d6bcdbf660090cb1ad55fc4fe920c297c26fcc4d8e337a3ebb66aa1',
    f'{CTRL}/include/json_payload.h': '76b5689040932f2fcda75ee2b7477a5dd297a253dde9ed0c5aa648a1326ba78e',
    f'{CTRL}/core/nstackx_common.c': '255bc494b7cd45c681b79271284d8079ab17e9b12f69e2914a13f7ef8880fd22',
    f'{FULL}/coap_client.c': '20419fd58b3acf0c9780595ed4c5e85dbe163d73e33e1e078cd4598e37979932',
    MINI: '504ffb1fb6b8f7528470b70cd346f5454d3d9001ee6f528e2411e3131fb039f3',
}


def pinned(source, name):
    data = (source / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGESTS[name]:
        raise ValueError(f'expected {name} from communication_t2stack {REVISION}')
    return data


@contextmanager
def reference(source=DEFAULT_SOURCE):
    with TemporaryDirectory(prefix='androp-service-wire-') as temporary:
        root = Path(temporary)
        pinned(source, MINI)
        with (root / 'wire.inc').open('wb') as out:
            for name, ranges in CUTS:
                lines = pinned(source, name).splitlines(keepends=True)
                for first, last in ranges:
                    out.write(f'#line {first} "{name}"\n'.encode())
                    out.writelines(lines[first - 1:last])
        # The included Mini codec reaches only the secure memory and logging
        # adapters already defined in the driver.
        for header in ('securec.h', 'nstackx_statistics.h', 'nstackx_dfinder_log.h'):
            (root / header).touch()
        executable = root / 'service-wire'
        # 5684 is the HBN fixture's port. The full sender gets the destination
        # constant from its platform libcoap, which this adapter replaces.
        subprocess.run([
            'cc', '-std=c11', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
            '-DCOAP_DEFAULT_PORT=5684',
            '-I', root, '-I', source / f'{CTRL}/include', '-I', source / f'{CTRL}/include/mini_discover',
            '-I', source / f'{CTRL}/core', HERE / 'service_wire.c', '-o', executable,
        ], check=True, env=os.environ | {'TMPDIR': str(root), 'CLANG_MODULE_CACHE_PATH': str(root)})
        yield executable


def exchange(executable, module, identity, body):
    output = subprocess.run([executable, module, identity], input=body, stdout=subprocess.PIPE,
                            check=True, timeout=5).stdout.decode('ascii')
    return dict(line.split('=', 1) for line in output.splitlines())
