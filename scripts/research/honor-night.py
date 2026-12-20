# SPDX-License-Identifier: GPL-3.0-only
"""Offline evidence for honor-night.md. Only read pinned application code.

DEX addresses are byte offsets of insns[], followed by code-unit offsets.
Mach-O addresses are relative to the arm64 slice. No SDK or app is loaded.
"""
import hashlib
import json
from pathlib import Path
import struct
import sys
from zipfile import ZipFile

from honor_mac_sharing import ASAR, BASE, PINNED, PLUGIN

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'Sources'))
from honor_contact import _WAIT
from honor_discovery import mac_advertisement


def require(value, label):
    if not value:
        raise ValueError(f'Changed or missing evidence at {label}')


def words(data, start, *expected, width='H'):
    actual = struct.unpack_from('<' + width * len(expected), data, start)
    require(actual == expected, hex(start))


def dex(path, name, digest):
    with ZipFile(ROOT / 'build' / path) as apk:
        data = apk.read(name)
    require(hashlib.sha256(data).hexdigest() == digest, name)
    return data


def calls(data, sites):
    """Resolve invoke operands through method_ids, type_ids and string_ids."""
    def uint(pos):
        return struct.unpack_from('<I', data, pos)[0]

    def string(index):
        pos = uint(uint(60) + 4 * index)
        while data[pos] & 128:
            pos += 1
        return data[pos + 1:data.index(0, pos + 1)].decode('ascii')

    for base, methods in sites.items():
        size = uint(base - 4)
        for offset, target in methods.items():
            pos = base + 2 * offset
            require(offset + 3 <= size and data[pos] in (*range(0x6e, 0x73), *range(0x74, 0x79)),
                    hex(pos))
            index = struct.unpack_from('<H', data, pos + 2)[0]
            owner, _, name = struct.unpack_from('<HHI', data, uint(92) + 8 * index)
            cls = string(uint(uint(68) + 4 * owner))[1:-1].split('/')[-1]
            require(cls + '.' + string(name) == target, target)


def nearby():
    data = dex('lightweight-13907/BKQ-HnNearby.apk', 'classes3.dex',
               '64f5cc20374b639a1011506603239f2ac60be01c33e856d40ff962a6e73df2ac')
    calls(data, {
        0x45faa8: {0x38: 'NearbyAdapter.publish'},
        0x196bd0: {0x14b: 'InnerNearbyDevice.setDiscoveryInfo', 0x1aa: 'na2.d',
                   0x1b3: 'mb1.d', 0x1d2: 'InnerNearbyDevice.setDiscoveryInfo'},
        0x1f52d0: {0x46: 'na2.p'},
        0x1f5538: {0x4e: 'Handler.sendMessageDelayed'},
        0x1f4fb0: {0x27: 'na2.a', 0x3d: 'na2.p'},
        0x1f509c: {0: 'na2.e'},
        0x1f50d0: {0x36: 'InnerNearbyDevice.removeTimeoutDisInfo',
                   0x3b: 'InnerNearbyDevice.checkIfDiscoveryInfosEmpty',
                   0x45: 'Iterator.remove', 0x4c: 'mb1.e'},
        0x49f338: {0x15: 'InnerNearbyDevice$a.h', 0x68: 'Iterator.remove'},
        0x49f538: {0x38: 'System.currentTimeMillis', 0x3c: 'InnerNearbyDevice$a.m'},
        0x19715c: {0x29: 'na2.s'},
        0x4a0b2c: {0x5d: 'DeviceStore.getDeviceInTable', 0xad: 'IPublishListener.onDeviceFound',
                   0xd0: 'IPublishListener.onDeviceLost'},
        0x4a3804: {0x110: 'InnerNearbyDevice.getNearbyVersion', 0x114: 'NearbyDevice.setNearbyVersion'},
        0x45fdc8: {0x52: 'IPublishListener.onDeviceFound'},
        0x45feb0: {0x52: 'IPublishListener.onDeviceLost'},
        0x479440: {0x6c: 'SendSession.E1'},
        0x474dec: {0x11: 'DeviceStore.getDeviceInTable', 0x32: 'InnerNearbyDevice.getDiscoveryInfoList',
                   0x45: 'List.isEmpty', 0x16b: 'SendSession.G1'},
        0x47517c: {0x1a: 'DeviceStore.getDeviceInTable', 0xcb: 'NearbyAdapter.openNearbySocket'},
        0x1cb6dc: {0x28: 'yo.f', 0x2e: 'yo.g', 0x42: 'yo$g.a'},
        0x1cb594: {0: 'z83.k0', 0x13: 'yo.p', 0x1b: 'yo.q', 0x25: 'yo.o', 0x41: 'yo.o'},
        0x1cb814: {0: 'yo.A'}, 0x1cb830: {0: 'yo.E'}, 0x1cb84c: {0: 'yo.B'},
        0x1cb8b0: {7: 'yo.D'}, 0x1cb964: {0x34: 'yo.A'},
    })
    # yo$g.b: state 1 branches to return true. With no USER_ID, yo.D
    # sends states 0 and 2 to the history check and state 3 to false.
    words(data, 0x1cb594 + 2 * 6, 0x1112, 0x1032, 0x37)
    words(data, 0x1cb594 + 2 * 0x3e, 0x010f)
    words(data, 0x1cb964 + 2 * 9, 0x0038, 0x26, 0x1112, 0x1032, 0x1d,
          0x2312, 0x3032, 0x20, 0x3412, 0x4032, 0x27)
    words(data, 0x1cb964 + 2 * 0x3e, 0x0412, 0x040f)
    # PC version/type in kx0.Q. Match the ordinary advertisement, never alter it.
    words(data, 0x1de960 + 2 * 7, 0x12d5, 0xf0, 0x02e1, 0x0402, 0x3259, 0xf1e1, 0x01dd, 0x0f01)
    for wlan in (0, 1):
        require(divmod(mac_advertisement(wlan=wlan)[2], 16) == (5, 7), 'PC version/type')
    # c2.d0 clamps the interval passed to na2.s. The timer and pruning
    # comparison read the very same static field (field_id 0xf389).
    start = 0x19715c + 2 * 0x16
    words(data, start, 0x0213, 4000, 0x2135, 4, 0x2301, 0x0228, 0x1301,
          0x0413, 10000, 0x4337, 3, 0x4301)
    words(data, 0x1f561c, 0x0067, 0xf389)
    words(data, 0x1f5538 + 2 * 0x21, 0x0160, 0xf389)
    # sub-long v2, v8, v2; sget v4; int-to-long; cmp-long; if-ltz back to iterator.
    words(data, 0x49f338 + 2 * 0x19, 0x029c, 0x0208, 0x0460, 0xf389, 0x4481,
          0x0231, 0x0402, 0x023a, 0xffe9)
    words(data, 0x1f50d0 + 2 * 0x3f, 0x0639, 3, 0x020f, 0x1212, 0x0238, 0x2c)
    # Synthetic clock model of one CHECK_ALIVE pass. No real-time guarantees.
    for interval in struct.unpack_from('<H12xH', data, start + 2):
        for now, last_seen, lost in ((interval-1, [0], False), (interval, [0], True),
                                     (interval+1, [0], True), (interval, [1], False),
                                     (interval, [0, 1], False)):
            remaining = [t for t in last_seen if now - t < interval]
            require((not remaining) == lost, 'route expiry')
        require(interval < _WAIT * 1000, 'TCP window is independent')
    print('HnNearby: anonymous visibility branch, store lookup, WLAN selection, 10 expiry cases OK')


def share():
    data = dex('beta-checks/honor-visibility-1219/BKQ-HonorShare.apk', 'classes.dex',
               '88fe70f01e3b0c9fbdffbb95f1c8f91f1258408e8df2d9cd0f82f9d4c5a28a6e')
    calls(data, {
        0x23e658: {0x21: 'l$e.onDeviceFound'}, 0x23e6b4: {0x21: 'l$e.h'},
        0x261630: {0x16: 'n.Q', 0x7f: 'WidgetService.f1'},
        0x3eb000: {0: 'TextUtils.isEmpty', 0x29: 'NearByDeviceEx.getBtMac', 0x4f: 'String.equals'},
        0x2622f0: {0xe: 'WidgetService.K0'},
        0x260534: {7: 'WidgetService.S0', 0x21: 'RemoteCallbackList.beginBroadcast',
                   0x41: 'IWidgetCallback.onDeviceFound'},
        0x2613f0: {0x19: 'NearByDeviceEx.setDisappeared', 0x1d: 'WidgetService.d1'},
        0x262210: {0x26: 'WidgetService.I0'}, 0x260300: {0x6a: 'IWidgetCallback.onDeviceDisappeared'},
        0x27a1cc: {0xb: 'IInstantshareWidgetService.registerWidgetCallback'},
        0x278b4c: {0x19: 'g0$h.h2'}, 0x278aac: {0x19: 'g0$h.g2'},
        0x277be8: {0xef: 'InstantshareView.j', 0xcc: 'InstantshareView.H',
                   0xb5: 'InstantshareView.setEnabled'},
        0x27af78: {0x6b: 'NearByDeviceEx.getIsFileCirculation', 0xc6: 'W.d'},
        0x27be74: {0x21: 'NearByDeviceEx.getIsFileCirculation', 0x66: 'W.f'},
        0x26853c: {0x32: 'Map.containsKey', 0xd5: 'ViewGroup.addView'},
        0x264e24: {0x1f: 'Map.containsKey', 0xdc: 'ViewGroup.addView'},
        0x268bb8: {0x11: 'ViewGroup.removeView'}, 0x265540: {0xe: 'ViewGroup.removeView'},
        0x2665cc: {0x5b: 'b0.d', 0x74: 'b0.e'},
        0x27b4e0: {0x68: 'b0.b'}, 0x277694: {0x11: 'g0.n', 0x48: 'List.isEmpty',
                                           0x55: 'Message.sendToTarget'},
        0x276be0: {0: 'g0$b.z'}, 0x276aa4: {0x38: 'NearbyDevice.getNearbyVersion', 0x69: 'g0.m'},
        0x2771f8: {0x4c: 'DeviceP2PManager.isWifiP2PDisabled', 0x79: 'Message.sendToTarget',
                   0x9e: 'g0$b.A', 0xa4: 'g0$b.F', 0xad: 'g0$b.x'},
        0x276e78: {0x2c: 'g0.x', 0x35: 'g0.y'},
        0x27a10c: {6: 'IInstantshareWidgetService.prepareSend'},
        0x27a2e8: {0x16: 'IInstantshareWidgetService.send'}, 0x2418bc: {0x201: 'IDTCPService.sendFile'},
    })
    words(data, 0x261630 + 2 * 0x1a, 0x0038, 0x26)  # MagicRing duplicate returns before f1
    words(data, 0x3eb000 + 2 * 0x34, 0x3312, 0x1412, 0x3733, 0x19)  # non-type-3 -> +4f
    words(data, 0x278eb8 + 20, 0x2012)  # found, message 2
    words(data, 0x278e80 + 20, 0x4012)  # disappeared, message 4
    # g0$d.handleMessage packed switch: 2 → d8, 4 → ba, 5 → 84.
    words(data, 0x277be8 + 2 * 0xf, 0x002b, 0x14d, 0)
    words(data, 0x277be8 + 2 * 0x15c, 0x100, 11, 1, 0, 0xe4, 0, 0xc9, 0, 0xc2, 0, 0xab, 0, 0x75, 0)
    words(data, 0x27af78 + 2 * 0x6f, 0x0138, 0x55)  # not file circulation → W.d
    words(data, 0x27be74 + 2 * 0x25, 0x0238, 0x3f)  # not file circulation → W.f
    words(data, 0x27b4e0 + 2 * 0x64, 0x0812, 0x0912)  # ordinary URI path, minimum 0
    words(data, 0x276aa4 + 2 * 0x6d, 0x2834, 3, 0x040f)  # if receiver < minimum
    words(data, 0x2771f8 + 2 * 0x5d, 0x0038, 0x20)  # only false reaches action dispatch
    words(data, 0x2771f8 + 2 * 0x7c, 0x000e, 0x0013, 200)
    print('HonorShare: duplicate, callback, list/grid add/remove, URI version and P2P policy gates OK')


def pinned(path):
    file = BASE / path
    with file.open('rb') as stream:
        require(hashlib.file_digest(stream, 'sha256').hexdigest() == PINNED[path], path)
    return file


def arm64(path, sites):
    """Resolve direct B/BL targets, including imports via Mach-O symbol stubs."""
    fat = pinned(path).read_bytes()
    magic, count = struct.unpack_from('>II', fat)
    require(magic == 0xcafebabe, path)
    arches = struct.iter_unpack('>5I', fat[8:8 + count * 20])
    off, size = next((o, s) for cpu, _, o, s, _ in arches if cpu == 0x100000c)
    code = fat[off:off+size]
    pos = 32
    dependencies = []
    for _ in range(struct.unpack_from('<I', code, 16)[0]):
        cmd, length = struct.unpack_from('<II', code, pos)
        if cmd in (12, 0x80000018, 0x8000001f, 0x80000023, 0x20):
            start = pos + struct.unpack_from('<I', code, pos + 8)[0]
            dependencies.append(code[start:code.index(0, start)].split(b'/')[-1])
        elif cmd == 2:  # LC_SYMTAB
            symbols, total, strings = struct.unpack_from('<3I', code, pos + 8)
        elif cmd == 11:  # LC_DYSYMTAB
            indirect = struct.unpack_from('<I', code, pos + 56)[0]
        elif cmd == 25:  # LC_SEGMENT_64
            for i in range(struct.unpack_from('<I', code, pos + 64)[0]):
                section = pos + 72 + 80 * i
                if code.startswith(b'__stubs\0', section):
                    stub, span = struct.unpack_from('<QQ', code, section + 32)
                    first, step = struct.unpack_from('<II', code, section + 68)
        pos += length
    require(b'libHnDeviceAuthSDK.dylib' not in dependencies, 'direct DeviceAuthSDK dependency')
    if path == PLUGIN:
        require(b'libhonorshare.dylib' in dependencies, 'sharing dependency')
    names, targets = [], {}
    for idx, _, section, _, addr in struct.iter_unpack('<IBBHQ', code[symbols:symbols + total * 16]):
        name = code[strings+idx:code.index(0, strings+idx)]
        names.append(name)
        if section == 1 and name:
            targets[addr] = name
    for i in range(span // step):
        targets[stub + i * step] = names[struct.unpack_from('<I', code, indirect + 4 * (first + i))[0]]
    for pc, target in sites.items():
        insn = struct.unpack_from('<I', code, pc)[0]
        displacement = ((insn & 0x3ffffff) ^ 0x2000000) - 0x2000000
        require(insn >> 26 in (5, 37) and target in targets.get(pc + 4 * displacement, b''), hex(pc))
    return code


def mac():
    code = arm64('OfficeCenter/libhonorshare.dylib', {
        0x99f0c: b'ParseTlvData', 0xb6550: b'ParseAndAddData', 0xb7044: b'SetBtName',
        0x9a210: b'ReportDevice', 0x126f28: b'IsDeviceInWhiteList',
        0x127470: b'GetFoundDeviceInTable', 0x12778c: b'FillInnerDevice',
        0x127c90: b'GetBtName', 0x127ca8: b'AddDeviceToTable', 0x127e98: b'InnerDeviceD1',
        0x7de70: b'DtcpServiceImpl19StartAuthenticationEv',
        0x13640: b'NearbyAdapter19StartAuthenticationEv', 0x13148c: b'NearbyService19StartAuthenticationEv',
        0x17d5a8: b'ResourceManager19StartAuthenticationEv', 0x15fb30: b'InnerDevice13GetPeerUserId',
    })
    # Compact tag 3 → container +48 → SetBtName. Ability 4 bit 2 → +608.
    words(code, 0xb653c, 0x53057d01, 0x12001113, width='I')
    words(code, 0xb6620, 0x71000c3f, 0x54000881, 0x9100c275, width='I')
    words(code, 0xb703c, 0x9100c281, width='I')
    words(code, 0xb6bfc, 0x36100068, 0x52800028, 0x39098288, width='I')
    words(code, 0x126d30, 0x39498288, 0x34001228, width='I')
    # New device: short string length zero → destroy, long string nonzero → add.
    words(code, 0x127c94, 0x39ca1fe8, 0x37f80f68, 0x34000fc8, width='I')
    words(code, 0x127e90, 0xb5fff094, width='I')
    # The no-argument operation depends on an adapter and an existing internal device.
    words(code, 0x1363c, 0xb4000040, width='I')
    words(code, 0x15fb2c, 0xb4000620, width='I')
    plugin = arm64(PLUGIN, {
        0x3f2e4: b'DtcpApi7Publish', 0x3eb38: b'DtcpApi23RegisterReceiveListener',
        0x40854: b'DtcpApi8SendFile', 0x448c0: b'OnPreviewReceive', 0x44884: b'IsAccountLogin',
        0x4489c: b'HonorShareDtcpAdapter19StartAuthenticationEv', 0x430d8: b'DtcpApi19StartAuthenticationEv',
    })
    words(plugin, 0x44888, 0x340000e0, width='I')  # cbz w0, 0x448a4 in the preview path
    with pinned(ASAR).open('rb') as stream:
        _, size, _, length = struct.unpack('<4I', stream.read(16))
        header = json.loads(stream.read(length))

        def ordered(path, *markers):
            item = header
            for key in path.split('/'):
                item = item['files'][key]
            stream.seek(8 + size + int(item['offset']))
            source = stream.read(item['size'])
            index = 0
            for marker in markers:
                index = source.index(marker, index) + len(marker)

        ordered('node_modules/@honor/app-honor-share-main/index.js',
                b'RegisterRecvHonorShareDeviceFoundMsg', b'MSG_HONOR_SHARE_DEVICE_FOUND',
                b'SendIPCMsgCreateTask(e,_,E,S,r,t,s){const O=global.getSdkInstance()',
                b'O.SendIPCMsgCreateTask(e,_,E,S,r,t,s)')
        ordered('node_modules/@honor/app-suits/js/7109.js', b'ze=Ir||Dr',
                b'MSG_HONOR_SHARE_DEVICE_FOUND,m_', b'm_=function e(_,n)',
                b'o.isPc!==Vo.TYPE_PC', b'e.summary===o.summary', b'Object.assign(Object.assign({},e),o)',
                b'ze||g.status.bluetooth&&g.status.wifi', b'Q3.DeviceListView')
    print('HonorConnect: new-device BtName gate, scope, summary merge and internal DTCP handoff OK')


if __name__ == '__main__':
    nearby()
    share()
    mac()
