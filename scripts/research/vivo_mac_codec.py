# SPDX-License-Identifier: GPL-3.0-only
"""Check a public, synthetic SRP vector using PC Suite 7.2.1 data modules only.

No Electron startup, application IPC, private session state or external I/O.
The numerical modules are read locally and never copied into this project.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess

_APP = Path('/Applications/pcsuite.app')
_BUNDLE = 'a890444dd6a39b87e0cd31553fa26e1e6975bc47962bdb0346dfa201e4ac9cd7'
_MODULES = {
    6852: '88a236be5ec222a586fc520681c777ae2bb99bb23200f547a18e7eefffe3ee3f',
    6853: '6200c7a0d0f8eebd8a69c7c6907ebe8746d25f7bc83be398d6ef9067b977bfbd',
    6854: '9665fb3584884b9f46b7a6a687d9133e387100258b35780725b0944cecef588f',
}


def _modules():
    subprocess.run(['/usr/bin/codesign', '--verify', str(_APP)], timeout=20, check=True)
    with (_APP / 'Contents/Resources/app.asar').open('rb') as archive:
        _, header, _, size = struct.unpack('<4I', archive.read(16))
        if not 0 < size < header < 16 << 20:
            raise ValueError('Unexpected PC Suite archive header')
        entry = json.loads(archive.read(size))
        for part in ('dist', 'electron', 'app-modules.js'):
            entry = entry['files'][part]
        archive.seek(8 + header + int(entry['offset']))
        if not 0 < entry['size'] < 32 << 20:
            raise ValueError('Unexpected PC Suite module size')
        bundle = archive.read(entry['size'])
    if hashlib.sha256(bundle).hexdigest() != _BUNDLE:
        raise ValueError('Expected PC Suite 7.2.1 modules')
    parts = []
    for number, expected in _MODULES.items():
        start = bundle.index(f'{number}:function(e,t,i)'.encode('ascii'))
        delimiter = re.compile(rb'},[0-9]+:function\(').search(bundle, start)
        if not delimiter:
            raise ValueError('Missing PC Suite module boundary')
        block = bundle[start:delimiter.start()+1]
        if hashlib.sha256(block).hexdigest() != expected:
            raise ValueError('Unexpected PC Suite arithmetic module')
        parts.append(block.decode('utf-8'))
    return ','.join(parts)


_VERIFY = """
const {createHash, randomBytes, createDecipheriv} = require('node:crypto');
const seen = new Map([[2,{__importStar: x => x}], [37,{createHash,randomBytes}]]);
function load(id) {
    if (seen.has(id)) return seen.get(id);
    if (!Object.hasOwn(modules, id)) throw new Error('unexpected dependency');
    const target = {};
    modules[id](null, target, load);
    seen.set(id, target);
    return target;
}
const {SRP} = load(6852);
const label = 'anDrop offline SRP fixture v1';
const exp = BigInt('0x' + createHash('sha256').update(label + ' exponent').digest('hex'));
const client = SRP.newWithHash(5,2048).newClientWithSecret('vivo-pcsuite', label, exp);
if (client.credentials() !== vector.hello || client.generate(vector.challenge) !== vector.proof
    || client.serverOk('00'.repeat(32)) || !client.serverOk(vector.server))
    throw new Error('PC Suite fixture mismatch');
const data = Buffer.from(vector.sealed, 'hex');
const aes = createDecipheriv('aes-256-gcm', client.rawKey(), data.subarray(0,12));
aes.setAuthTag(data.subarray(-16));
if (!Buffer.concat([aes.update(data.subarray(12,-16)), aes.final()]).equals(Buffer.from('anDropFixture')))
    throw new Error('PC Suite encrypted data mismatch');
console.log('fixture_ok');
"""


def check(fields):
    # The caller has already verified the fixed public fixture in Python.
    patterns = {'hello': '[0-9a-f]{64}:[0-9a-f]{2,512}', 'challenge': '[0-9a-f]{512}:[0-9a-f]{512}',
                'proof': '[0-9a-f]{64}', 'server': '[0-9a-f]{64}', 'sealed': '[0-9a-f]{82}'}
    if set(fields) != set(patterns) or any(not re.fullmatch(rx, fields[k]) for k, rx in patterns.items()):
        raise ValueError('Unexpected PC Suite fixture')
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node.js 22.13+ required')
    body = "'use strict';\nconst modules={" + _modules() + "};\nconst vector=" + json.dumps(fields) + ";\n"
    result = subprocess.run([node, '--permission', '--disallow-code-generation-from-strings', '-'],
                            input=body + _VERIFY, capture_output=True, text=True, timeout=10, env={})
    if result.returncode or result.stdout.strip() != 'fixture_ok':
        raise RuntimeError('Mac PC Suite fixture check failed')
    print('vivo Mac 7.2.1: hello, both proofs, rejection and 13-byte fixture verified', flush=True)
