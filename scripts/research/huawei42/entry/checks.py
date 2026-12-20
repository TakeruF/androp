# SPDX-License-Identifier: GPL-3.0-only
"""Offline characterization of HBN callbacks and pre-confirmation file offers.

No Android process, socket, permission, radio, identity store or user decision.
Static tests inspect the existing disassembly. Only --fixtures writes anything.
"""
import ast
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
OUT = ROOT / 'build/overnight-1219/job44'
sys.path[:0] = [str(HERE.parent), str(ROOT / 'Sources')]
from night_stages import DISC, HICOM, NEARBY, ROM, SHARE, method
import huawei_dtcp as dtcp
from huawei_runtime import legacy_advertisement

SDK = ROM / 'nearbysdk/com/huawei/nearbysdk'
CONTROLLER = NEARBY / 'controller/NearbyController'
TRANSPORT = SDK / 'PublishListenerTransport'
LIST = SHARE / 'ui/ContentUsersListView'
ITEM = SHARE / 'ui/ContentUsersItemView'
RECEIVE = NEARBY / 'DTCP/session/RecvSession$j'
FILES = SDK / 'DTCP/fileinfo/FileShareInfo'
PAIR = (dtcp.OfferedFile('資料📄.pdf', 13), dtcp.OfferedFile('説明.txt', 7))
VIDEO = (dtcp.OfferedFile('clip.mp4', 12),)
THUMB = bytes.fromhex('ffd8 ffc0 000b 08 0001 0001 01 01 11 00 ffd9')


def video_offer():
    return dtcp.encode_preview(VIDEO, local_version=901, peer_version=901, thumbnail=THUMB)


def offer(items):
    return dtcp.encode_preview(items, local_version=901, peer_version=901)


def batch(count):
    return tuple(dtcp.OfferedFile(f'{i}.txt', i) for i in range(count))


def empty_list_frame(count):
    """Keep the preview header intact, ending at the declared item count."""
    frame = offer(PAIR)
    pos = 16  # total, share type and preview type
    for _ in range(5):  # sender, type, content, source, first name
        pos += 2 + struct.unpack_from('>H', frame, pos)[0]
    pos += 12  # total and displayed count
    if struct.unpack_from('>ii', frame, pos - 4) != (2, 2):
        raise ValueError('unexpected list offset')
    return frame[:pos] + struct.pack('>i', count)


def announcement():
    """Read only the synthetic Mac-to-phone HBN reply used by EntryProbe."""
    # Offline replays also load this function alone with an injected encoder.
    from huawei_runtime import unique_json

    packet = legacy_advertisement('192.0.2.1', 2468, 'A' * 64, '試験 Mac',
                                  '192.0.2.2', nearby_summary=bytes(range(20)), onehop_reply=True)
    # CoAP v1 NON POST, TKL 0. Both MID octets are opaque. At byte 4
    # expect Uri-Host (delta 3, length 9), Uri-Path (delta 8, length
    # 13 + 2), then the payload marker at this option boundary only.
    options = b'\x39' b'192.0.2.2' b'\x8d\x02device_discover\xff'
    if (not isinstance(packet, bytes) or packet[:2] != b'\x50\x02'
            or not packet.startswith(options, 4) or not packet.endswith(b'\0')):
        raise ValueError('unexpected HBN entry envelope')
    body = packet[4 + len(options):-1]
    frame = json.loads(body.decode('utf-8'), object_pairs_hook=unique_json)
    if (not isinstance(frame, dict) or frame.get('wlanIp') != '192.0.2.1'
            or 'coapUri' in frame or 'seqNo' in frame
            or any(type(frame.get(key)) is not int or frame[key] != value
                   for key, value in (('type', 12), ('mode', 10), ('bType', 0)))):
        raise ValueError('expected Mac HBN entry reply')
    return frame


def class_defs(data):
    """Resolve actual compact dex class_defs, excluding reference-only strings."""
    dex = data[64:]

    def word(pos):
        return struct.unpack_from('<I', dex, pos)[0]

    strings, types = word(60), word(68)
    count, classes, base = word(96), word(100), word(108)
    for i in range(count):
        type_index = word(classes + 32 * i)
        string_index = word(types + 4 * type_index)
        pos = base + word(strings + 4 * string_index)
        while dex[pos] & 0x80:  # Skip the ULEB128 character count.
            pos += 1
        pos += 1
        yield dex[pos:dex.index(b'\0', pos)]


def verify_inputs():
    source = (HERE / 'SelectEntry.java').read_text()
    tree = ast.parse((HERE.parent / 'extract.py').read_text())
    manifest, = [ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                 and n.targets[0].id == 'FILES']
    for path, expected in manifest.items():
        name = Path(path).name
        if name in ('HwNearby.vdex', 'HuaweiShare.vdex', 'nearbysdk.vdex', 'Hicom.apk'):
            if hashlib.sha256((ROM / 'verified' / name).read_bytes()).hexdigest() != expected:
                raise ValueError(name)
    copies = re.findall(r'copy\(pool, root.resolve\("(\w+).vdex"\),(.*?)\);', source, re.S)
    if sorted(name for name, _ in copies) != ['HuaweiShare', 'HwNearby', 'nearbysdk']:
        raise ValueError('wrong set of samples')
    selected, required = set(), set()
    for name, args in copies:
        digest, prefix, *names = re.findall(r'"([^"]+)"', args)
        data = (ROM / 'verified' / (name + '.vdex')).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest or data[64:72] != b'cdex001\0':
            raise ValueError(name)
        definitions = set(class_defs(data))
        for suffix in names:
            desc = 'L' + prefix + suffix + ';'
            smali = (ROM / name / prefix / (suffix + '.smali')).read_text()
            if (desc.encode() not in definitions or not smali.splitlines()[0].endswith(desc)
                    or re.search(r'-(quick|inline)\b|return-void-no-barrier', smali)):
                raise ValueError(desc)
            selected.add(prefix + suffix)
            declarations = '\n'.join(s for s in smali.splitlines()
                                     if s.startswith(('.super ', '.implements ', '.method ', '.field ')))
            required.update(re.findall(r'L((?:com|ohos|b/a)/[\w$/]+);', declarations))
            if '<clinit>()V' in smali:
                init = smali.split('<clinit>()V', 1)[1].split('.end method', 1)[0]
                required.update(re.findall(r'L((?:com|ohos|b/a)/[\w$/]+);', init))
    if len(selected) != 37 or required - selected:
        raise ValueError((len(selected), sorted(required - selected)))


def fixtures():
    frame = announcement()
    fields = dict(pair.split(':', 1) for pair in frame['extendServiceData'].split(','))
    values = {'TYPE': frame['type'], 'NAME': frame['devicename'], 'VERSION': int(fields['nbVer']),
              'SUMMARY': fields['summary']}
    for name, data in [('VIDEO', video_offer()), ('THUMB', THUMB),
                       ('PAIR', offer(PAIR)), ('LIMIT', offer(batch(500))),
                       ('EMPTY', empty_list_frame(0)), ('OVER', empty_list_frame(50_001))]:
        values[name] = base64.b64encode(data).decode()
    lines = ['package com.huawei.nearbysdk;', 'final class EntryData {']
    for key, value in values.items():
        kind = 'int' if isinstance(value, int) else 'String'
        lines.append(f'    static final {kind} {key} = {json.dumps(value)};')
    OUT.mkdir(exist_ok=True, parents=True)
    (OUT / 'EntryData.java').write_text('\n'.join([*lines, '}', '']), encoding='ascii')


def integer_branch(code, **regs):
    """Follow only local integer branches in a straight smali decision block.

    A caller supplies values at the cut, including prior getter results. Stop
    on every unknown instruction. No general method dispatch or Android VM.
    """
    lines = code.splitlines()
    labels = {s: i for i, s in enumerate(lines) if s.startswith(':')}
    pc = 0
    for _ in range(len(lines)):
        line = lines[pc]
        pc += 1
        if line.startswith(':'):
            continue
        op, *args = line.replace(',', '').split()
        if op.startswith('const/') or op == 'const-wide/32':
            regs[args[0]] = int(args[1], 16)
        elif op == 'iget':
            field = args[2].split('->')[1].split(':')[0]
            regs[args[0]] = regs[args[1]][field]
        elif op == 'cmp-long':
            left, right = regs[args[1]], regs[args[2]]
            regs[args[0]] = (left > right) - (left < right)
        elif op.startswith('if-'):
            cmp = op[3:].removesuffix('z')
            left = regs[args[0]]
            right = 0 if op.endswith('z') else regs[args[1]]
            if {'eq': left == right, 'ne': left != right, 'gt': left > right,
                'lt': left < right, 'le': left <= right, 'ge': left >= right}[cmp]:
                pc = labels[args[-1]]
        elif op == 'goto':
            pc = labels[args[0]]
        elif op == 'move':
            regs[args[0]] = regs[args[1]]
        elif op == 'return':
            return regs[args[0]]
        else:
            raise ValueError(line)
    raise ValueError('no return')


class Entry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs()

    def ordered(self, code, *parts):
        for part in parts:
            _, match, code = code.partition(part)
            self.assertTrue(match, f'missing or out of order: {part}')

    def test_first_local_permissions_and_real_subscription(self):
        for op in ('E', 'O'):
            self.ordered(method(CONTROLLER, op), 'Util;->m()V', 'SparseArray;->get(I)', '->A(I)Z',
                         'j/g;->i(I)I')
        self.ordered(method(NEARBY / 'util/Util', 'm'), 'getCallingUid()', 'getPackagesForUid(',
                     'NEARBY_OPERATOR_FUNCTION', 'checkCallingPermission', 'SecurityException',
                     'getNameForUid', 'unknown application', 'SecurityException')
        self.ordered(method(NEARBY / 'DTCP/b', 'd'), '->Data:', 'const/4 v3, 0x1',
                     '->registerSocketListener(', 'const/4 p1, -0x8', 'return p1')
        self.ordered(method(CONTROLLER, 'I'), 'Util;->m()V', 'registerSocketListener listener already register',
                     'SocketListenerReceiver;-><init>', 'HashMap;->put(', '->linkToDeath(')
        self.ordered(method(CONTROLLER, 'O'), 'SocketListenerReceiver;->c()I', 'if-ne v3, p2',
                     '->m:Landroid/util/SparseArray;', 'must register listener before subscribe',
                     'return v2', '->linkToDeath(', 'j/g;->w(')
        binder = HICOM.parents[1] / 'connection/ConnService$ConnServiceImpl'
        self.ordered(method(binder, 'checkPermission'), 'getCallingUid()', 'isSystemMultiUser',
                     'huawei.permission.ACCESS_CONNSERVICE_PERMISSION', 'checkCallingPermission')
        for op in ('startDiscovery', 'registerDiscoveryCallback', 'publishService', 'connect', 'acceptConnect'):
            self.ordered(method(binder, op), '->checkPermission()Z', op + ' result: permission rejected',
                         'const/4 v0, -0x3', 'return v0')

    def test_third_party_activities_are_local(self):
        self.ordered(method(SHARE / 'ui/ThirdShareActivity', 'g'), 'getIntent()', 'getAction()',
                     '"android.intent.action.SEND"', '"android.intent.action.SEND_MULTIPLE"',
                     'InstantShareContainerView;->k(Landroid/content/Intent;)Z')
        for service, dispatch, op, activity in [
            ('ThirdShareService', 'g', 'o', 'ThirdShareFaActivity'),
            ('DirectArrivalService', 'f', 'n', 'ThirdShareDirectArrivalActivity'),
        ]:
            impl = SHARE / 'permission' / service
            self.ordered(method(impl.with_name(service + '$a'), dispatch), 'Binder;->getCallingUid()',
                         service + ';->c(', 'const/4 p0, 0x0', 'return p0')
            self.assertIn(service + ';->' + op + '(ILandroid/os/Bundle;)V', method(impl, 'c'))
            self.ordered(method(impl, op), 'back app.', 'bundle is null.', 'Boolean;->FALSE:',
                         'Map;->getOrDefault(', 'no permission.', 'return-void', 'ui/' + activity + ';',
                         '->startActivity(')

    def test_hicom_callback_selection(self):
        manager = HICOM / 'NearFieldManager'
        for fn, command, option in [('a', 'c', 'DiscoveryOption'), ('d', 'd', 'PublishOption')]:
            self.ordered(method(DISC / 'protocol/format/product/share/a', fn),
                         '"shareCapability"', 'setCapabilityList(', '"com.huawei.android.instantshare+hwshare"',
                         'setModuleName(')
            self.ordered(method(DISC / 'command/k' / command, 'h'), 'ServiceFilter$Builder;->serviceId(',
                         'Strategy;->COAP:', option + '$Builder;->serviceFilters(')
        init = method(manager, 'initCapabilityBitMap')
        self.ordered(init, 'const/16 v2, 0x8', 'Integer;->valueOf(I)', '"shareCapability"', 'HashMap;->put(')
        self.ordered(method(manager, 'processCapbility'), 'sCapabilityBitInfo:', 'div-int/lit8 v1, v0, 0x20',
                     'rem-int/lit8 v2, v0, 0x20', 'getPowerOf2Value(', 'or-int/2addr v3, v4')
        self.ordered(method(manager, 'startDiscovery'), 'getServiceFilters()', 'sRegisterModuleDiscoveryInfo:',
                     'containsKey(', 'getServiceId()', 'processCapbility(', 'sModuleDiscoveryCapabilityInfo:',
                     'sRegisterModuleDiscoveryInfo:', 'nativeRegisterModule(', 'isScreenOn:', 'isNetConnected()',
                     'nativeStartDeviceFind(')
        self.ordered(method(manager, 'onDeviceListChanged'), 'deviceListFilterbyCapability(', '"discovery"',
                     'sRegisterModuleInfo:', 'onOnehopDeviceListChanged(')
        self.ordered(method(manager, 'deviceListFilterbyCapability'),
                     'isDiscoveryOrSubscribeCallbackValid(', 'isDiscoveryOrSubscribeCapabilityValid(',
                     'const/4 v6, 0x1', 'capabilityBitmap:[I', 'array-length v7, v7',
                     'if-le v7, v6, :cond_5d\nreturn-void', 'and-int/2addr v7, v8',
                     'if-eqz v7, :cond_a9', 'compareOk', 'compareFail', 'sModuleDeviceFilterTypeInfo:',
                     'if-ne v4, v6, :cond_db', 'getDeviceListFilterByHwaccount(', ':cond_db',
                     'getDeviceInfoFromOnehopDeviceInfo(', 'IDiscoveryCallback;->onDeviceFound(')
        self.ordered(method(manager, 'registerDiscoveryCallback'), 'if-ltz p2,', 'const/16 v0, 0xa',
                     'if-le p2, v0,', 'sDiscoveryCallbackRspMap:', 'ConcurrentHashMap;->put(')
        self.ordered(method(manager, 'onDeviceListChangedV2'), 'reservedInfo:', '"businessType"', 'optInt(',
                     'sDiscoveryCallbackRspMap:', 'ConcurrentHashMap;->get(', 'IDiscoveryCallback;->onDeviceFound(')

    def test_share_mask_boundaries_before_optional_filter(self):
        manager = HICOM / 'NearFieldManager'
        init = method(manager, 'initCapabilityBitMap').split('"shareCapability"')[0]
        bit = int(re.findall(r'^const/16 v2, (0x\w+)$', init, re.M)[-1], 16)
        self.ordered(method(HICOM / 'NearFieldUtil', 'getPowerOf2Value'), '0x4000000000000000L',
                     'int-to-double v2, p0', 'Math;->pow(DD)D', 'double-to-int')
        self.ordered(method(manager, 'deviceListFilterbyCapability'), 'if-le v7, v6, :cond_5d\nreturn-void',
                     'if-ge v6, v7, :cond_b1', 'and-int/2addr v7, v8', 'if-eqz v7, :cond_a9',
                     'List;->add(', ':cond_b2', 'IDiscoveryCallback;->onDeviceFound(')
        # Local model for a registered discovery module with only shareCapability.
        # A long array exits before dispatch, even if a prior row matched.
        def matches(rows):
            result = []
            for i, words in enumerate(rows):
                if len(words) > 1:
                    return []
                if words and words[0] & (1 << bit):
                    result.append(i)
            return result

        mac = announcement()['capabilityBitmap']
        self.assertEqual(matches([[], [0], [255], mac, [257], [512]]), [3, 4])
        self.assertEqual(matches([mac, [256, 0]]), [])

    def test_found_descriptor_does_not_supply_a_tcp_endpoint(self):
        self.ordered(method(HICOM / 'NearFieldUtil', 'getDeviceInfoFromOnehopDeviceInfo'),
                     '->deviceId(', 'const-string v2, ""', '{v1, v2}', '->ipv4(', 'const/4 v3, 0x0',
                     '{v1, v3}', '->port(I)', '->capabilityBitmap(', '->reservedInfo(')
        discoverer = ROM / 'HwNearby/b/a/b/a/a/b'
        self.assertIn('HwConnection;->startDiscovery(', method(discoverer, 'e'))
        self.ordered(method(discoverer, 'onDeviceFound'), 'null deviceDesc', 'null discResultCallback',
                     '->h(', 'command/h;->m(')
        self.ordered(method(discoverer, 'h'), 'getIpv4()', '"coapIpv4"', 'getPort()', '"coapPort"',
                     'getReservedInfo()', '"coapReservedInfo"')
        self.ordered(method(DISC / 'protocol/format/product/share/a', 'f'), 'getReservedInfo()',
                     '"extendServiceData"', 'JSONObject;->getString(', '"wifiIpAddr"', 'JSONObject;->getString(',
                     '"WIFI_IP_ADDRESS"')

    def test_reporter_is_selected_by_scene_and_coap_skips_ble_assembly(self):
        self.ordered(method(NEARBY / 'DTCP/f$a', 'b'), '->Data:', 'const/4 v3, 0x1',
                     'const/4 v4, 0x3', '->publish(')
        self.ordered(method(CONTROLLER, 'A'), 'const/4 v1, 0x1', 'if-ne p1, v1', '"car"', 'if-nez v2,')
        self.ordered(method(NEARBY / 'j/g', 'i'), 'if-ne p0, v0', '0x5f767a0', 'return p0')
        self.ordered(method(NEARBY / 'j/g', 'p'), '0x5f767a0', 'if-ne p1, p2', '->r(', '->q(')
        self.ordered(method(DISC / 'common/DiscSceneLibrary$a', '<init>'), '0x5f767b4', '0x5f767a0',
                     '"CoapFormatFactory"', '"CoapDiscCommandFactory"', '"CacheReporter"')
        self.ordered(method(DISC / 'reporter/b/b/a', 'a'), '"DISCOVERY_TYPE"', '"COAP"',
                     'if-eqz v1, :cond_1c', 'reporter/a;->b(', 'goto/16 :goto_2dd',
                     ':cond_1c', 'ShareDiscStructure;', ':goto_2dd\nreturn-void')
        self.ordered(method(DISC / 'service/e', 'a'), 'null callback', 'IDiscCallback;->Y1(')
        self.ordered(method(NEARBY / 'j/f', 'Y1'), '->COAP:', 'isCoAPStopped', 'return-void',
                     '->a4(', 'if-eqz v0,', 'PublishReceiver;->n(')

    def test_found_lost_and_generation(self):
        cycle = method(NEARBY / 'j/g', 'r')
        self.ordered(cycle, '->f:I', 'controller/d;->e(', '->Y3(Z)', '->j3(', 'if-eqz v1,',
                     'return-void', 'add-int/2addr v0, v1', '->f:I', '0x157c', 'sendMessageDelayed')
        self.ordered(method(NEARBY / 'j/f', 'a4'), 'j/g;->k()I', 'm/b;->l(I)V', 'controller/e;->a(')
        self.ordered(method(NEARBY / 'controller/d', 'e'), 'm/b;->d()I', 'if-ne v4, p0, :cond_36',
                     'const/4 v4, -0x1', 'if-ne p0, v4, :cond_13', ':cond_36',
                     'Iterator;->remove()', 'PublishReceiver;->o(')
        self.ordered(method(NEARBY / 'controller/NearbyController$PublishReceiver$a', 'handleMessage'),
                     '0x44e', 'onDeviceFound(', 'controller/d;->d(', 'controller/d;->c(',
                     'if-nez p1, :cond_162', 'if-nez v1, :cond_162', 'onDeviceLost(')
        self.ordered(method(CONTROLLER, 'E'), '0x65', '0x927c0', 'sendMessageDelayed')
        self.ordered(method(NEARBY / 'controller/NearbyController$g', 'handleMessage'),
                     'EVENT_PUBLISH_TIMEOUT', '0x138a', '->S(')

    def test_callback_is_queued_and_ui_uses_a_different_key_from_connect(self):
        adapter = (SDK / 'NearbyAdapter.smali').read_text()
        self.ordered(adapter, 'PublishListener already registered', 'new-instance v3, Lcom/huawei/nearbysdk/PublishListenerTransport;',
                     'INearbyAdapter;->publish(')
        self.ordered(method(TRANSPORT, 'onDeviceFound'), 'const/4 v2, 0x2', '->what:I', '->obj:',
                     'sendMessage(', 'handler quitting')
        self.ordered(method(TRANSPORT, 'handleMessages'), 'const/4 v2, 0x2', 'if-eq v1, v2, :cond_53',
                     ':cond_53\nconst-string', 'PublishListener;->onDeviceFound(')
        widget = SHARE / 'service/WidgetService'
        self.ordered(method(widget, 'p0'), 'NearByDeviceEx;-><init>', '->Z(')
        self.ordered(method(widget, 'Z'), '->f0()Z', 'if-nez v0, :cond_1b', 'return-void',
                     'beginBroadcast()', 'getBroadcastItem(', 'IWidgetCallback;->onDeviceFound(',
                     'finishBroadcast()')
        self.ordered(method(SHARE / 'ui/k0$j', 'onDeviceFound'), 'deviceEx is null', 'return-void',
                     'getNearbyDevice()', 'if-eqz v0, :cond_29', '->r(', ':cond_29\nreturn-void')
        self.ordered(method(SHARE / 'ui/k0$j', 'r'), '0x2', '->what:I', '->obj:', 'sendToTarget')
        self.ordered(method(SHARE / 'ui/k0$d', 'handleMessage'), ':pswitch_38\niget-object',
                     'InstantshareView;->j(', '.packed-switch 0x1\n:pswitch_46\n:pswitch_38')
        self.ordered(method(SHARE / 'ui/b0', 'g'), '->getAddress()', 'return-object p1')
        for op in ('getAddress', 'getCommonDeviceId'):
            self.assertIn('->getSummary()', method(SHARE / 'common/NearByDeviceEx', op))
        self.ordered(method(LIST, 'b'), 'b0;->g(', 'Map;->containsKey(', '->t(', '->setItemClickListener(',
                     '->setEnabled(', '->addView(', '->getAddress()', 'Map;->put(')
        self.assertIn('ContentUsersItemView;->H(', method(LIST, 't'))
        self.ordered(method(CONTROLLER, 'b'), 'withSummary(', 'withDeviceId(', 'withDeviceType(',
                     'withNearbyVersion(', 'withDiscoveryType(')

    def test_coap_device_type_depends_on_version(self):
        model = NEARBY / 'm/b'
        self.assertIn('->c:I', method(model, 'k'))
        self.assertIn('->i:I', method(model, 'm'))
        code = method(model, 'e').split('.registers 4\n')[1].split('\n.end method')[0]
        for version, wire, expected in [(1, 12, 1), (4, 12, 3), (9, 12, 3), (9, 14, 2), (9, 17, 5)]:
            self.assertEqual(integer_branch(code, p0={'i': version, 'c': wire}), expected)
        self.ordered(method(NEARBY / 'DTCP/f$a', 'onDeviceFound'), 'const/4 v6, 0x3', 'const/4 v7, 0x4',
                     'getDeviceType()', 'if-eq v1, v6, :cond_63', 'getNearbyVersion()', 'if-eq v1, v7, :cond_6a',
                     'getDefaultAdapter()', 'getState()', 'const/16 v6, 0xc', 'return-void',
                     'IPublishListener;->onDeviceFound(')

    def test_pc_and_special_ui_boundaries(self):
        frame = announcement()
        self.assertEqual((frame['type'], frame['capabilityBitmap']), (12, [256]))
        self.assertIn('nbVer:9', frame['extendServiceData'].split(','))
        self.ordered(method(SHARE / 'ui/InstantshareView', 'j'), '->d:Z', 'if-eqz v1, :cond_32',
                     'getDeviceType()', 'if-eq v1, v2, :cond_32', 'const/4 v4, 0x2',
                     'if-eq v1, v4, :cond_32', 'const/4 v4, 0x5', 'if-eq v1, v4, :cond_32',
                     'device is not support type', 'return-void', ':cond_32', 'f0;->b(')
        self.ordered(method(ITEM, 'r'), '->e()Z', 'stop send', '->k()Z', 'device can not support send',
                     '0xc8', 'j0;->j(')
        self.ordered(method(ITEM, 'k'), '->J:Z', 'if-eqz v0, :cond_57', 'getNearbyVersion()', 'getDeviceType()')
        # Only the DirectArrival=true tail. p0 and v2 already hold the SDK getter results.
        code = method(ITEM, 'k').split('const/4 v0, 0x7\n', 1)[1].split('\n.end method')[0]
        for kind, version, expected in [(3, 9, 0), (2, 6, 0), (2, 7, 1), (1, 9, 1), (5, 9, 1), (4, 9, 0)]:
            self.assertEqual(integer_branch(code, p0=kind, v0=7, v1=1, v2=version, v4=0, v5=2), expected)

    def test_tap_checks_policy_before_action_and_pc_changes_send_argument(self):
        self.ordered(method(SHARE / 'ui/k0$b', 'j'), 'isWifiP2PDisabled(', 'if-eqz v0, :cond_3e',
                     '0x1f', '->what:I', 'const/4 v0, 0x4', '->arg1:I', '->arg2:I', 'sendToTarget()',
                     'return-void', ':cond_3e', '0xc8', 'ShareView null', 'SendBean;')
        self.ordered(method(SHARE / 'common/d', 'T'), '0x2ee0', 'getDeviceType()', 'const/4 v4, 0x3',
                     'if-ne v3, v4, :cond_1e', '0x4e20', ':cond_1e', 'move v4, v2', 'getSendType()',
                     'const/4 v3, -0x1', 'if-ne v12, v3, :cond_48', 'getUriList()', 'common/n;-><init>',
                     'invoke-interface/range {v2 .. v7}', '->sendFileByPackageName(')

    def test_send_wifi_mode_1005_is_not_a_size_only_decision(self):
        sender = SHARE / 'common/n'
        self.ordered(method(sender, 'onTotalFileLength'), '->getDiscoveryType()', '->get(I)Z',
                     '->getDiscoveryType()', '->get(I)Z', '->q()Z', '->n(ZJZZ)Z', '0x3ed', '->setWifiMode(')
        self.ordered(method(sender, 'q'), '->e:Z', 'if-nez v0, :cond_14', '->d:Z',
                     'if-nez v0, :cond_14', 'getDeviceType()', 'const/4 v0, 0x3', 'if-ne p0, v0,',
                     ':cond_14\n:goto_14\nconst/4 p0, 0x1')
        ordinary = method(sender, 'q').split('move-result p0\n')[1].split('\n.end method')[0]
        self.assertEqual([integer_branch(ordinary, p0=t) for t in (2, 3, 5)], [0, 1, 0])
        tail = method(sender, 'n').split('->c(Ljava/lang/String;[Ljava/lang/Object;)V\n')[1].split('\n.end method')[0]
        # p1 is q() = AP business OR distributed gallery OR device type 3.
        for exempt, coap, ble, size, expected in [
            (1, 1, 1, 1_000_000_001, 0), (0, 1, 0, 1_000_000_001, 0),
            (0, 0, 1, 999_999_999, 0), (0, 1, 1, 1_000_000_000, 0),
            (0, 1, 1, 1_000_000_001, 1), (0, 0, 1, 1_000_000_001, 1),
        ]:
            self.assertEqual(integer_branch(tail, p1=exempt, p2=size, p4=coap, p5=ble, v1=0), expected)

    def test_901_reader_and_session_before_user_confirmation(self):
        self.ordered(method(RECEIVE, 'run'), 'DataInputStream;->readLong()', 'common/base/b;->m(',
                     '->f0(', '->g0(', '->a()Z', '0xc', 'Session;->q(I)V')
        self.ordered(method(RECEIVE, 'a'), 'instance-of', 'FileShareInfo;', 'getFileItemList()',
                     'List;->size()', 'getFileName()', 'getFilePath()', 'getFileSize()', 'getMimeType()',
                     'There is no file')
        self.ordered(method(FILES, 'readFromDTCPStream'), 'BaseShareInfo;->readFromDTCPStream(',
                     'readInt()', 'if-lez', '0xc350', 'if-gt', 'FileShareInfoItem;->readFromDTCPStream(')
        self.ordered(method(FILES, 'writeToParcel'), '0x1f4', 'if-gt p2, v5', 'writeTypedList(', 'marshall()')
        self.ordered(method(NEARBY / 'DTCP/d', 'v'), 'if-eqz v1, :cond_e', 'onPreviewReceive(',
                     ':cond_e', '->reject()I', 'RemoteException', '->cancelReceive()I')
        self.ordered(method(SHARE / 'service/k', 'b'), 'ConcurrentHashMap;->put(', 'Map;->put(',
                     '->I(', 'ConcurrentHashMap;->get(', 'm0;->N(')
        self.ordered(method(SHARE / 'service/k', 'I'), 'getSenderDevice()', 'common/d;->v(')
        self.ordered(method(SHARE / 'common/d', 'v'), '0x1f40', '0x2', 'startAuthentification(', 'Map;->put(')
        self.ordered(method(SHARE / 'service/k', 'w'), 'ConcurrentHashMap;->get(', 'return-void', 'm0;->N(')
        self.ordered(method(SHARE / 'ui/m0', 'N'), 'getPreviewInfo()', 'BaseFilePreviewInfo;', 'getPeerDtcpVersion()',
                     'if-eqz p4, :cond_b6', ':cond_b6\niget-object', '->y(', 'if-nez v3, :cond_f5',
                     '0x190', 'if-lt v2, p2, :cond_f5', 'PreviewInfoActivity;', 'previewSessionID',
                     ':cond_f5\niget-object', 'n0;->C(')

    def test_video_preview_input(self):
        raw = video_offer()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), '81e84bf28986e26ad89b73f92bc5bb990cf90bb8e35a98249eb559c6806dd70f')
        data = io.BytesIO(raw)
        self.assertEqual(dtcp.read_preview(data, local_version=901, peer_version=901).files, VIDEO)
        self.assertEqual(data.read(), b'')

    def test_real_mac_preview_inputs(self):
        raw = offer(PAIR)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         '82449c2e2ba0a40cc46cf031ad2a927f3ed1ce490484e873fcdda0f0b09e0b0f')
        for items in (PAIR, batch(1), batch(500)):
            data = io.BytesIO(offer(items))
            self.assertEqual(dtcp.read_preview(data, local_version=901, peer_version=901).files, items)
            self.assertEqual(data.read(), b'')
        for invalid in ((), batch(501)):
            with self.assertRaises(dtcp.DTCPError):
                offer(invalid)
        for count in (0, 50_001):
            with self.assertRaises(dtcp.DTCPError):
                dtcp.read_preview(io.BytesIO(empty_list_frame(count)), local_version=901, peer_version=901)
        for end in range(len(raw)):
            with self.assertRaises(dtcp.DTCPError, msg=f'truncated at {end}'):
                dtcp.read_preview(io.BytesIO(raw[:end]), local_version=901, peer_version=901)


if __name__ == '__main__':
    write = sys.argv[1:] == ['--fixtures']
    if write:
        sys.argv.pop()
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    if write:
        fixtures()
