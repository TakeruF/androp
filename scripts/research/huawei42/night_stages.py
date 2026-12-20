# SPDX-License-Identifier: GPL-3.0-only
"""Offline checks for HBN 104.2.0.185. Read code, never load vendor binaries.

Only the signal/cache and size predicates below use synthetic inputs. Other
checks pin the relevant call sites, not successful callbacks or a session.
"""
import ast
import hashlib
from pathlib import Path
import re
import struct
import unittest


HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[2] / 'build'
ROM = BUILD / 'rom-huawei-42'
NEARBY = ROM / 'HwNearby/com/huawei/nearby'
DISC = ROM / 'HwNearby/ohos/softbus/discovery'
SHARE = ROM / 'HuaweiShare/com/huawei/android/hwshare'
HICOM = ROM / 'native/Hicom/com/huawei/systemserver/emcom/nearfieldonehop'
MODULE = 'com.huawei.android.instantshare+hwshare'


def method(path, name):
    text = path.with_suffix('.smali').read_text()
    found = re.findall(r'^\.method (?:[\w-]+ )*' + re.escape(name) + r'\(.*?^\.end method', text, re.M | re.S)
    if len(found) != 1:
        raise ValueError(f'{path.name}.{name} has {len(found)} matches')
    return '\n'.join(s.strip() for s in found[0].splitlines() if s.strip() and not s.strip().startswith('#'))


def literal(body, instruction):
    matches = re.findall(r'^' + re.escape(instruction) + r', (-?0x[0-9a-f]+)', body, re.M)
    value, = matches
    return int(value, 16)


class HbnStages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = ast.parse((HERE / 'extract.py').read_text())
        files = next(ast.literal_eval(n.value) for n in manifest.body
                     if isinstance(n, ast.Assign) and n.targets[0].id == 'FILES')
        hashes = {Path(path).name: digest for path, digest in files.items()}
        for name in ('HwNearby.vdex', 'HuaweiShare.vdex', 'Hicom.apk', 'libnstackx_ctrl.so', 'libnf_onehop.so'):
            if hashlib.sha256((ROM / 'verified' / name).read_bytes()).hexdigest() != hashes[name]:
                raise ValueError(f'unexpected ROM input: {name}')

    def ordered(self, body, *anchors):
        for anchor in anchors:
            _, match, body = body.partition(anchor)
            self.assertTrue(match, f'missing or out of order: {anchor}')

    def test_coap_unicast_is_non_on_hbn_but_con_in_public_40(self):
        data = (ROM / 'verified/libnstackx_ctrl.so').read_bytes()
        # ARM64 .text file offset = VA - 0x1000 in the pinned ELF.
        for va, word in {
            0xeed4: 0x71000ebf, 0xeed8: 0x54000800,  # local bType == 3 -> exit
            0xeedc: 0x71000eff, 0xeee0: 0x540007c0,  # peer bType == 3 -> same exit
            0xf080: 0x7100291f, 0xf0e0: 0xb4000235,  # proactive / absence of remote URI
            0xf124: 0x52800828, 0xf128: 0xb9000688,  # response code 0x41
            0xf148: 0x9400020e, 0xf99c: 0x2a1f03e1,  # CoapResponseService, isBroadcast = 0
            0xf9bc: 0x52800021, 0xf9c8: 0x97fff85e,  # w1 = 1 (NON), BL send
            0xdb70: 0x2a0103f7, 0xdbb0: 0x390163f7,  # w23 = w1, store request type
            0xe2b8: 0x394163f7, 0xe334: 0xb9000297,  # load, write PDU type
            0xebe0: 0x2a1f03e1, 0xebec: 0x97fffbd5,  # service_msg uses 0 (CON)
            0x10e40: 0x52800801, 0x10f38: 0x52801001,  # service and extension buffers, 64/128
        }.items():
            self.assertEqual(struct.unpack_from('<I', data, va - 0x1000)[0], word, hex(va))
        self.assertNotIn(b'seqNo\0', data)
        old = (BUILD / 'beta-checks/huawei-ref-14025/coap_discover-4.0.c').read_text()
        self.ordered(old, 'static int32_t CoapResponseService(', 'PrepareServiceDiscover(NSTACKX_FALSE)',
                     'CoapSendRequest(COAP_MESSAGE_CON, remoteUrl', 'if (businessType == localBusinessType)',
                     'return NSTACKX_EOK;', 'NSTACKX_BUSINESS_TYPE_NEARBY')

    def test_two_local_network_checks_and_recheck_at_selection(self):
        env = DISC / 'environment/EnvironmentManager'
        active = method(env, 'n')
        self.ordered(active, 'getActiveNetwork()', 'getNetworkCapabilities(', 'const/4 v3, 0x1',
                     'hasTransport(I)', 'const/4 v5, 0x3', 'hasTransport(I)')
        quality = method(env, 'r')
        self.ordered(quality, 'const/4 v3, -0x1', 'getRssi()', '"getChload"', 'if-lt v4, v0,',
                     'if-gt v3, v0,', 'const/4 v2, 0x1')
        rssi, load = [int(v, 16) for v in re.findall(r'const/16 v0, (-?0x\w+)', quality)]
        parse = method(DISC / 'protocol/format/product/share/a', 'f')
        self.ordered(parse, 'EnvironmentManager;->r()Z', '"WIFI_RSSI"', 'if-eq v4, v6,', 'if-gt v4, v6,')
        unknown, peer_min = [int(v, 16) for v in re.findall(r'const/16 v6, (-?0x\w+)', parse)]
        self.ordered(method(NEARBY / 'j/f', 'a4'), '->Q()Z', 'the local network is weak',
                     '"DEVICE_ID"', '"SUMMARY"', 'controller/d;->b(')
        wifi = NEARBY / 'wifi/c/c'
        check, cached = method(wifi, 'P'), method(wifi, 'Q')
        self.ordered(check, 'getFrequency()', 'channelquality/r;->m()', 'const/4 v6, 0x0',
                     'SparseArray;->get(', 'getRssi()', 'if-lt v0, v5,', 'cmpl-float', 'if-ltz')
        self.ordered(cached, 'currentTimeMillis()', 'if-lez', 'Util;->f0()', '->P()Z', '->u:Z')
        minimum = literal(check, 'const/16 v5')
        score_min = struct.unpack('>f', struct.pack('>I', literal(check, 'const/high16 v5')))[0]
        expiry = literal(cached, 'const-wide/16 v2')

        def stage(local=-65, chload=500, peer=-64, score=65, age=5001, previous=False, sending=False,
                  selected_score=65):
            # Ordinary, non-debug path, CoAP only. A missing map entry yields 0.
            if local is None or local < rssi or chload > load:
                return 'local'
            if peer != unknown and peer <= peer_min:
                return 'peer'
            strong = local >= minimum and score >= score_min
            if not (previous if sending or age <= expiry else strong):
                return 'callback'
            return 'recheck' if local < minimum or selected_score < score_min else 'channel selection'

        for args, expected in [
            ({}, 'channel selection'), ({'local': None}, 'local'), ({'local': -66}, 'local'),
            ({'chload': 501}, 'local'), ({'chload': -1}, 'channel selection'),
            ({'peer': -65}, 'peer'), ({'peer': -127}, 'channel selection'),
            ({'score': 0}, 'callback'), ({'score': 64.99}, 'callback'), ({'age': 5000}, 'callback'),
            ({'sending': True}, 'callback'), ({'age': 5000, 'previous': True, 'score': 0}, 'channel selection'),
            ({'selected_score': 64.99}, 'recheck'),
        ]:
            with self.subTest(args=args):
                self.assertEqual(stage(**args), expected)

    def test_registration_and_screen_on_both_roles(self):
        adapter = NEARBY / 'j/g'
        for name, role in [('r', 'DISCOVERY'), ('x', 'BE_DISCOVERED')]:
            self.ordered(method(adapter, name), 'EnvironmentManager;->n()Z', 'network disconnected',
                         'DiscRole;->' + role, 'DiscType;->COAP', 'DiscAppServiceImpl;->j3(')
        self.ordered(method(adapter, 'onScreenStateChanged'), 'event/i;->a()Z', '->o(Z)')
        self.ordered(method(adapter, 'o'), 'if-eqz p1,', '->x(', '->C(')
        manager = HICOM / 'NearFieldManager'
        self.ordered(method(manager, 'startDiscovery'), 'nativeRegisterModule(', 'isScreenOn:Z',
                     'isNetConnected()', 'nativeStartDeviceFind(', '-0x6')
        self.ordered(method(manager, 'publish'), 'registerCapability(', 'nativeRegisterModule(', 'startDeviceFindAn(')
        self.ordered(method(manager, 'startDeviceFindAn'), 'isScreenOn:Z', 'isNetConnected()',
                     'nativeStartDeviceFindAn(', '-0x6')
        self.ordered(method(manager, 'setServiceData'), 'sServiceDataInfo:', '->put(', '->entrySet()',
                     '0x40', 'nativeRegisterServiceData(')
        self.assertNotIn('->setServiceData(', method(manager, 'publish'))

    def test_store_to_ui_and_channel_request_are_distinct(self):
        self.ordered(method(NEARBY / 'controller/NearbyController$PublishReceiver$a', 'handleMessage'),
                     '"summary"', 'controller/d;->g(', 'if-nez v2,', 'IPublishListener;->onDeviceFound(')
        self.ordered(method(NEARBY / 'DTCP/f$a', 'onDeviceFound'), 'getNearbyVersion()', 'getState()',
                     'Old Pc and Bluetooth Off', 'IPublishListener;->onDeviceFound(')
        widget = SHARE / 'service/WidgetService'
        self.ordered(method(widget, 'Z'), '->f0()Z', 'share is disable', 'beginBroadcast()', '->onDeviceFound(')
        self.ordered(method(SHARE / 'ui/k0$j', 'onDeviceFound'), 'getNearbyDevice()', 'if-eqz', '->r(')
        resource = (NEARBY / 'transfertype/resource/ResourceManager$a.smali').read_text()
        self.ordered(resource, 'controller/d;->d(', 'controller/d;->c(', '0x3b9aca00', 'wifi/c/c;->P()Z',
                     'network environment is poor and ble not found', 'Coap discovered, build coap control channel')
        self.ordered(method(NEARBY / 'j/g', 'f'), 'ConnectOption$Builder;->strategy(', MODULE, '->connectDevice(')

    def test_registered_module_and_session_provider_call_sites(self):
        # Resolve direct BL instructions against the vendor ELF's own exported
        # functions. No JNI, network, authentication or library execution.
        data = (ROM / 'verified/libnf_onehop.so').read_bytes()
        table, = struct.unpack_from('<Q', data, 40)
        count, = struct.unpack_from('<H', data, 60)
        sections = [struct.unpack_from('<IIQQQQIIQQ', data, table + 64 * i) for i in range(count)]
        dynsym, = [s for s in sections if s[1] == 11]  # SHT_DYNSYM
        strings = sections[dynsym[6]][4]
        names = {}
        for offset in range(dynsym[4], dynsym[4] + dynsym[5], dynsym[9]):
            index, address = struct.unpack_from('<I4xQ', data, offset)
            start = strings + index
            names[address] = data[start:data.index(b'\0', start)]
        for pc, symbol in {
            0x3ecd8: b'OnehopRegManager22FindRegisterModuleList',
            0x3ef9c: b'OnehopMainCtrlManager18ConnectDeviceInner',
            0x38840: b'OnehopMainCtrlManager34CheckAndReleaseDataBlockConnection',
            0x38964: b'OnehopSecureManager19EstablishConnection',
            0x30ccc: b'OnehopDMsgServerManager14StartListening',
            0x30cec: b'OnehopDMsgServerManager20SendStartServerOkMsg',
        }.items():
            op, = struct.unpack_from('<I', data, pc - 0x1000)
            self.assertEqual(op >> 26, 0b100101, hex(pc))
            relative = (op & 0x1ffffff) - (op & 0x2000000)
            self.assertIn(symbol, names[pc + 4 * relative], hex(pc))

    def test_receive_registration_command_first_and_preview(self):
        for path, name in [('j/c', 'onConnectionInit'), ('j/h', 'c0')]:
            self.ordered(method(NEARBY / path, name), MODULE, 'String;->equals(', 'j/g;->c(',
                         'if-nez', 'HwConnection;->acceptConnect(')
        listener = NEARBY / 'DTCP/b'
        self.ordered(method(listener, 'd'), 'BusinessTypeEnum;->Data:', '0x1', '->registerSocketListener(')
        self.ordered(method(listener, 'onConnectRequest'), '"DTCP:Cmd"', '"DTCP:Data"', '->reject()')
        self.ordered(method(listener, 'handleMessage'), 'cmd socket must connected first', '->reject()',
                     'Only support single receiver', '->reject()')
        self.assertIn('->registerReceivelistener(', (SHARE / 'common/d.smali').read_text())
        self.assertIn('->b(', method(SHARE / 'service/h', 'onPreviewReceive'))
        self.ordered(method(SHARE / 'service/k$d', 'b'), '->f(', '->K(')
        self.assertIn('IDTCPReceiver;->confirm(', method(SHARE / 'common/d', 'K'))
        receive = method(SHARE / 'service/k$d', 'f')
        self.ordered(receive, '->E()Z', 'cmp-long', 'if-lez', 'if-nez', 'cut wifi in onReceive', '->setWifiMode(')
        limit = literal(receive, 'const-wide/32 v7')
        self.assertEqual([size > limit for size in (999_999_999, 1_000_000_000, 1_000_000_001)],
                         [False, False, True])


if __name__ == '__main__':
    unittest.main()
