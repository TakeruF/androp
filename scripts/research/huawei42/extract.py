# SPDX-License-Identifier: GPL-3.0-only
"""Extract Huawei Share and discovery components offline from the pinned HBN 104.2.0.185 OTA."""

import argparse
import hashlib
import io
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile


ZIP_SIZE = 6_004_774_277
ZIP_SHA256 = '2760e78caa71c67d8f931c2bb9b5b2927d6bcd25f2d33c6d1e85598a6879407c'
PART_SIZE = 16 << 20
BUFFER_SIZE = 1 << 20

# UPDATE.APP contains two sparse SUPER images. The first holds the complete
# SYSTEM extent. Offsets are specific to the ZIP verified before extraction.
SUPER_OFFSET = 529_825_700 + 2_017_182  # entry start + Huawei header size
SUPER_SIZE = 4_130_985_144
SYSTEM_START = 2_097_152
SYSTEM_END = 3_869_245_440
SYSTEM_SHA256 = 'a2133f0dabe62e26d20bf3c3322131531da6be88231ac5e41b94991e12ac9b3c'
FILES = {
    '/system/app/HuaweiShare/HuaweiShare.apk':
        'c7902958f29270a141aecd3a2d81526c518b057c31a66489305bff5790852827',
    '/system/app/HuaweiShare/oat/arm64/HuaweiShare.vdex':
        '4eb0022e4185fd1e1c124bb549da1ad89eded239928bf3f71d35bb63a517d163',
    '/system/app/HwNearby/HwNearby.apk':
        'f169277eae7e03c46d55b4e2f54ca5462adc52aa8815f603568b6d6d5595e42e',
    '/system/app/HwNearby/oat/arm64/HwNearby.vdex':
        '2531b2315d58f6874e0c8c8c38ca1a8bf6da6e7d326a40f42c3c9a363708e185',
    '/system/framework/nearbysdk.vdex':
        '216b61a1d9d7c4d530ed7349b8e7cb695c5495e56397c9362bdfd155833e0ae2',
    '/system/framework/hwframework.jar':
        '989438f95a80590246ecb67a806a83d7c61850597a2e530c9c75c5ee15d1ad29',
    '/system/priv-app/HwSystemServer/Hicom.apk':
        '3af9d6b36544c730191764741fc3aa8098461fa37f21c4321f09146fde7e62e8',
    '/system/lib64/libnstackx_ctrl.so':
        'e6d9accce6875a2b8c8ff1f499280e5cd83a2046a4539908f704b500ec3c7133',
    '/system/lib64/libnf_onehop.so':
        '24eca5ef7d568d08699b4c93f2fa191f45ef759ac798d50f8ff8e86857416132',
    '/system/lib64/libc++.so':
        'b8d6a9787501e48073418ad703bc27441f2b78155f45e22ee333706c8c70c811',
    '/system/lib64/libc_secshared.so':
        'b2205e864f8e0f4244329d3858d52f0d41aa3252ca7d3d2a4a5a23ad22358e8c',
    '/system/lib64/libcrypto.so':
        'eaf20b6db677469c388d7af0d3cced02a6d40fae9c0d7c9beffbc97cb092a43b',
    '/system/lib64/libhmtp_jni.so':
        '77ce3f5b55ead0f4b2a4a2cd76e725e0de2db4e1fc4be54ff34c3ef54d0f3c23',
    '/system/lib64/libnstackx_dfile.so':
        'bfc191d251da323b1bb3f58e6d14c1de3478f9528e620a698bf55696ee63d417',
    '/system/lib64/libnstackx_dmsg.so':
        '040cb389b61cddcb092bead6faeda76d59b9ac656ac294d317c36b6e972961be',
    '/system/lib64/libnstackx_dmsg2.so':
        '021855f4577f8aa88c74c857afccf140b8de9c837fcca13b298ef07d00c07d1e',
    '/system/lib64/libnstackx_util.so':
        'ec5f873454b135216c137817d927907d12ae1ed856da962466a60f5f7d1f384c',
    '/system/lib64/libssl.so':
        '5eee37f549dd4e4db545410ffba12524e286a924dba1db78d1c0d91dc710d551',
    # Additional library dependencies of the isolated DFile test.
    '/system/lib64/libbase.so':
        '0fc9ad54f83f371342939672fe422ae920bb33c62a4a1920b2eca8ca3705bcef',
    '/system/lib64/libcgrouprc.so':
        '061325b1dd7b6b2516311c3eafe8cb253fa2259d2135d9b222ba683a66cb216d',
    '/system/lib64/libcutils.so':
        '3eaa9c719e3a8f55d43423e45d6601594a3052893eab5c913b31da963097b629',
    '/system/lib64/libhilog.so':
        '434d8af40ec40bfd45394f9040673d357c0fe0c87c556c6c6102b27ec904e97e',
    '/system/lib64/libhitrace.so':
        'ba69e16653db8502d46ffb7a99432f77001bf95eabcf1c8031b808a6ae370974',
    '/system/lib64/libhiview.so':
        '0f95b9236444bb7203a5bbc7a9d52cb5de0449e97f7a3ae3fd69641243765ef2',
    '/system/lib64/libjsoncpp.so':
        '6a586a86785331a04724a601567faa67814214aa0e13e6eba3f746fc60fdbf7b',
    '/system/lib64/libnl.so':
        '2be1e7369852600d4f7d5abdaca628eb026e6270f41636a3841f2cb611777635',
    '/system/lib64/libnstackx_congestion.so':
        '493adef93ea399794024defff6cc1d45ab963d8e8a883b21da2b40448b798c32',
    '/system/lib64/libprocessgroup.so':
        'c7499fb644956393bdbb91c6e8d0a911a15ccf0a2cd48cab84bea213e20480c2',
    '/system/lib64/libutils.so':
        'c0bc0955f37a5d8d27838482b31d5125868b2998c27e4b05f29a8a2fd7791a28',
    '/system/lib64/libvndksupport.so':
        '3eaae39ca962d0af7dbca4ccfc93e2bf3b97f5085cae5f94c1e9962031c7b619',
}


class SplitZip(io.RawIOBase):
    """Expose the original ZIP offsets without joining the parts on disk."""

    def __init__(self, directory):
        self.position = 0
        self.parts = []
        for start in range(0, ZIP_SIZE, PART_SIZE):
            part = directory / f'ota-{start:010d}'
            if not part.is_file() or part.stat().st_size != min(PART_SIZE, ZIP_SIZE - start):
                raise ValueError(f'Missing or incorrectly sized part: {part}')
            self.parts.append(part)

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        position = (0, self.position, ZIP_SIZE)[whence] + offset
        if position < 0:
            raise ValueError('Negative ZIP offset')
        self.position = position
        return position

    def readinto(self, buffer):
        if self.position >= ZIP_SIZE:
            return 0
        index, offset = divmod(self.position, PART_SIZE)
        with self.parts[index].open('rb') as part:
            part.seek(offset)
            count = part.readinto(buffer)
        self.position += count
        return count


def verify(stream, name, expected):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(BUFFER_SIZE), b''):
        digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError(f'SHA-256 mismatch for {name}: {digest.hexdigest()}')
    print(expected, name, flush=True)


def consume(stream, size, output=None):
    """Discard or copy exactly size bytes without materializing UPDATE.APP."""
    while size:
        data = stream.read(min(BUFFER_SIZE, size))
        if not data:
            raise ValueError('Unexpected end of UPDATE.APP')
        if output is not None:
            output.write(data)
        size -= len(data)


def extract_system(update, image):
    consume(update, SUPER_OFFSET)
    header = struct.unpack('<I4H4I', update.read(28))
    if header[:6] != (0xed26ff3a, 1, 0, 28, 12, 4096):
        raise ValueError('Unexpected Android sparse SUPER header')
    _, _, _, _, _, block_size, blocks, chunks, _ = header
    image.truncate(SYSTEM_END - SYSTEM_START)
    offset = 0
    for _ in range(chunks):
        kind, _, count, size = struct.unpack('<2H2I', update.read(12))
        end = offset + count * block_size
        left, right = max(offset, SYSTEM_START), min(end, SYSTEM_END)
        # RAW, FILL, DONT_CARE and CRC32 sizes include the chunk header.
        sizes = {0xcac1: 12 + end - offset, 0xcac2: 16, 0xcac3: 12, 0xcac4: 16}
        if sizes.get(kind) != size:
            raise ValueError('Invalid sparse chunk')
        if left < right and kind == 0xcac1:
            consume(update, left - offset)
            image.seek(left - SYSTEM_START)
            consume(update, right - left, image)
            consume(update, end - right)
        elif left < right and kind == 0xcac2:
            if update.read(4) != bytes(4):
                raise ValueError('Unexpected non-zero SYSTEM fill')
        else:
            consume(update, size - 12)
        offset = end
    if offset != blocks * block_size or update.tell() != SUPER_OFFSET + SUPER_SIZE:
        raise ValueError('Unexpected SUPER length')


def extract(source, output):
    if output.exists() or output.is_symlink():
        raise ValueError('Choose a new output directory')
    if source.is_dir():
        stream = io.BufferedReader(SplitZip(source), PART_SIZE)
    else:
        if not source.is_file() or source.stat().st_size != ZIP_SIZE:
            raise ValueError('Expected the HBN 104.2.0.185 OTA ZIP or its split parts')
        stream = source.open('rb')

    files = {}
    with stream, tempfile.TemporaryDirectory(prefix='androp-hbn-') as temp:
        verify(stream, 'OTA ZIP', ZIP_SHA256)
        image = Path(temp) / 'system.img'
        with zipfile.ZipFile(stream) as ota, ota.open('UPDATE.APP') as update:
            with image.open('x+b') as system:
                extract_system(update, system)
                system.seek(0)
                verify(system, 'SYSTEM', SYSTEM_SHA256)
        for path, digest in FILES.items():
            data = subprocess.check_output(['dump.erofs', '--cat', '--path=' + path, image])
            verify(io.BytesIO(data), path, digest)
            files[Path(path).name] = data

    # Publish only after the source, partition and all files match.
    output.mkdir(parents=True)
    for name, data in files.items():
        with (output / name).open('xb') as target:
            target.write(data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='OTA ZIP or directory of 16 MiB ota-<10-digit byte offset> parts')
    parser.add_argument('output', type=Path, help='New directory for the verified components')
    args = parser.parse_args()
    try:
        extract(args.source, args.output)
    except (OSError, ValueError, zipfile.BadZipFile, struct.error, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Extraction failed: {error}\n')
