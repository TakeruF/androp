# SPDX-License-Identifier: GPL-3.0-only
"""Offline compatibility check of anDrop ZIP output against the iQOO reader.

Requires previously reviewed JADX 1.5.7 --no-res output. Only the exact three
pinned Java reader files are consumed. Neither an APK nor a phone is started.
"""
import asyncio
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'Sources'))
from android_files import create_archive

REVIEWED = {
    'a.java': 'abe9accea829c6e73d1a15c6f53e5570cc8700baff190851660e93fe8ce35438',
    'b.java': '2d22b28293548b2aa44fbfb0ba762c93e83e1a3e798e2d5896765466d694a9e3',
    'd.java': '0831b251c06a47becae02b335c9b6383d48f4ea59691fe01ea3d5d3ec6c9b4ed',
}

DRIVER = """
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.HexFormat;

class Verify {
    public static void main(String[] args) throws Exception {
        try (var reader = new o1.b(Files.newInputStream(Path.of("files.zip")))) {
            var chunk = new byte[16381];
            for (var entry = reader.i(); entry != null; entry = reader.i()) {
                var check = MessageDigest.getInstance("SHA-256");
                long length = 0;
                int n;
                while ((n = reader.read(chunk, 0, chunk.length)) != -1) {
                    check.update(chunk, 0, n);
                    length += n;
                }
                if (length != entry.f() || entry.h()) throw new AssertionError();
                System.out.println(entry.e() + " " + length + " " + HexFormat.of().formatHex(check.digest()));
            }
        }
    }
}
"""


def run(sources, root):
    for name, digest in REVIEWED.items():
        data = (sources / 'o1' / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Reader source does not match reviewed sample')
        # Resolve Android constants to the literal values from this APK.
        # javac disallows access to protected fields via a cast to the base.
        text = (data.decode('utf-8').replace('import com.vivo.vcodecommon.RuleUtil;', '')
                .replace('import org.spongycastle.asn1.cmc.BodyPartID;', '')
                .replace('RuleUtil.SEPARATOR', '"/"')
                .replace('BodyPartID.bodyIdMax', '4294967295L')
                .replace('com.vivo.upgradelibrary.common.upgrademode.d.DEFAULT_ANNOUNCE_TIME_INTERVAL', '2000L')
                .replace('((InflaterInputStream) this).', 'this.'))
        (root / name).write_text(text, encoding='utf-8')
    (root / 'Verify.java').write_text(DRIVER, encoding='utf-8')
    subprocess.run(['javac', '-encoding', 'UTF-8', '-proc:none', '-classpath', '.', '-d', '.',
                    *REVIEWED, 'Verify.java'], cwd=root, check=True, timeout=30)

    contents = {'写真.jpg': b'synthetic-image' * 20000, '空.jpg': b'', 'anDropFixture.txt': b'anDropFixture',
                '文件.pdf': bytes(range(256)) * 8193}
    for name, data in contents.items():
        (root / name).write_bytes(data)
    asyncio.run(create_archive([root / name for name in contents], root / 'files.zip'))
    result = subprocess.run(['java', '-Dfile.encoding=UTF-8', '-cp', '.', 'Verify'], cwd=root,
                            stdout=subprocess.PIPE, encoding='utf-8', check=True, timeout=30)
    expected = [f'{name} {len(data)} {hashlib.sha256(data).hexdigest()}' for name, data in contents.items()]
    if result.stdout.splitlines() != expected:
        raise ValueError('iQOO archive readback mismatch')
    print('iQOO reader verified file order, names, byte counts and SHA-256 for', len(expected), 'files')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='androp-check-vdfs-') as workspace:
        run(Path(sys.argv[1]), Path(workspace))
