# SPDX-License-Identifier: GPL-3.0-only
"""Optional offline check of PC Suite 7.2.1's file type and notification logic.

Run only pinned data/format functions in Node's restricted mode with a fixed
selection. No Electron, OS integration, vendor UI, device or account access.
"""
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'Sources'))
from file_types import file_mime_type
from vivo_pc_formats import offer_fields

_APP = Path('/Applications/pcsuite.app')
_DIGEST = 'a8dac5a73574af98543d3c59db3562a6c73966485710bc64e9857c349f7ae8fe'
# Character ranges in the exact UTF-8-decoded dist/electron/main.js above.
_RANGES = {
    139: (627158, 628689), 679: (1999006, 2000544), 680: (2000545, 2001349),
    1326: (3595564, 3608053), 1327: (3608054, 3617855),
    1718: (4579914, 4579990), 1719: (4579991, 4581132),
    1720: (4581133, 4590670), 1721: (4590671, 4616572),
}
_CHECK = """
const done = new Map([[0, {__importDefault: v => v}]]);
function load(n) {
    if (done.has(n)) return done.get(n);
    if (!Object.hasOwn(modules, n)) throw Error('unexpected dependency');
    const m = {exports: {}};
    modules[n](m, m.exports, load);
    done.set(n, m.exports);
    return m.exports;
}
const display = load(679), mime = load(1718);
const results = probes.map(list => [
    display.getFilesQuantifierAndType(list),
    display.getFilesQuantifierAndType(list.map(f => ({fileName: f.name, fileType: 'UNKNOWN'}))),
    list.map(f => display.getMimeCategoryFromSuffix(f.name)),
    list.map(f => mime.getType(f.name)),
]);
console.log(JSON.stringify(results));
"""

# PC Suite 7.2.1 treats PDF_SET as a document but renders Doc and File
# through the same notification icon code. This does not select a viewer.
_FORMATS = {
    'pdf': ('PDF_SET', 'File'), 'jpg': ('IMAGE_SET', 'Image'),
    'png': ('IMAGE_SET', 'Image'), 'heic': ('IMAGE_SET', 'Image'),
    'webp': ('IMAGE_SET', 'Image'), 'mp4': ('VIDEO_SET', 'Video'),
    'mp3': ('AUDIO_SET', 'Audio'), 'zip': ('ZIP_SET', 'File'),
}


def _modules():
    subprocess.run(['/usr/bin/codesign', '--verify', str(_APP)], check=True, timeout=20)
    with (_APP / 'Contents/Resources/app.asar').open('rb') as stream:
        _, header, _, size = struct.unpack('<4I', stream.read(16))
        if not 0 < size < header < 16 << 20:
            raise ValueError('Unexpected PC Suite archive')
        part = json.loads(stream.read(size))
        for name in ('dist', 'electron', 'main.js'):
            part = part['files'][name]
        if not 0 < part['size'] < 8 << 20:
            raise ValueError('Unexpected PC Suite file size')
        stream.seek(8 + header + int(part['offset']))
        content = stream.read(part['size'])
    if hashlib.sha256(content).hexdigest() != _DIGEST:
        raise ValueError('Expected exact PC Suite 7.2.1 format modules')
    text = content.decode('utf-8')
    return ','.join(f'{key}:{text[start:end]}' for key, (start, end) in _RANGES.items())


def check():
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node.js 22.13+ required')
    cases = [('pdf',), ('jpg',), ('jpg', 'png'), ('jpg', 'pdf'), ('pdf', 'jpg'),
             ('heic',), ('webp',), ('mp4',), ('mp3',), ('zip',)]
    probes = [offer_fields((f'anDrop.{ext}', 1) for ext in case)['file'] for case in cases]
    program = "'use strict';\nconst modules={" + _modules() + "};\nconst probes=" + json.dumps(probes) + ";\n"
    run = subprocess.run([node, '--permission', '--disallow-code-generation-from-strings', '-'],
                         input=program + _CHECK, capture_output=True, text=True, timeout=10, env={})
    if run.returncode:
        raise RuntimeError('Mac format fixture failed')
    results = json.loads(run.stdout)
    for case, entries, row in zip(cases, probes, results, strict=True):
        icons = {_FORMATS[ext][1] for ext in case}
        icon = icons.pop() if len(icons) == 1 else 'File'
        categories = [_FORMATS[ext][0] for ext in case]
        types = [file_mime_type(entry['name']) for entry in entries]
        if row != [icon, icon, categories, types] or types != [item['mimeType'] for item in entries]:
            raise ValueError('Unexpected PC Suite classification for ' + ','.join(case))
    print('vivo Mac 7.2.1: 10 native MIME and notification cases passed')


if __name__ == '__main__':
    check()
