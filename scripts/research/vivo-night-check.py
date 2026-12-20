# SPDX-License-Identifier: GPL-3.0-only
"""Read pinned X300 APK code only. Check the handoff, UI and refusal paths.

Offsets are 16-bit code units within a method. Strings identify invoked
methods by qualified suffix, or string constants when prefixed with '='.
Tuples are exact instruction words including registers and jump offsets.
No Android code, system service, socket or vendor application is started.
"""
import argparse
import hashlib
import json
import operator
from pathlib import Path
import struct
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'Sources'))
from vivo_connbase import parse_connection_frame, pc_connection_request
from vivo_discovery import pc_search_packet


PINS = json.loads(Path(__file__).with_name('rom-share-evidence.json').read_text())['vivo']['apks']
CORE = 'com.vivo.handoff.core.'
WLAN = CORE + 'n5.u2'
NOTIFY = CORE + 'q7.e'
PC = 'com.vivo.pcsuite.'
MODEL = PC + 'connect.ConnectControlModel'
SDK = 'com.vivo.connect.sdk.a.a'
CLIENT = 'com.vivo.connbase.VivoConnectService$Client'
SESSIONS = 'com.vivo.connbase.connect.ConnectSessionManagerImpl'
SUITE = 'com.vivo.pcsuite.SERVICE'
SHARE = 'com.vivo.share.CONNECT_PC'


CONNBASE = {
    CORE + 'e7.c.<init>': {5: (0x0113, 2200), 7: 'MulticastSocket.<init>'},
    CORE + 'e7.c.c': {4: (0x0113, 2200), 0x2c: 'MulticastSocket.send'},
    CORE + 'd7.d.c': {0x48: '=M-SEARCH * HTTP/1.1', 0x4c: 'd7.d.T', 0x53: 'd7.d.R'},
    CORE + 'd7.d$b.handleMessage': {
        0xad: 'App.getDeviceId', 0xc3: 'e7.b.a', 0x1e1: 'SSDPResponseMsg.setService',
        0x1f7: 'App.getDeviceId', 0x1fb: 'SSDPResponseMsg.setDeviceid', 0x20e: (0x0313, 10179),
        0x210: 'SSDPResponseMsg.setPort', 0x253: (0x4312,), 0x254: 'SSDPResponseMsg.setVersion',
        0x268: 'SSDPResponseMsg.build', 0x2df: 'e7.c.c'},
    CORE + 'd7.d$a.run': {0x4c: 'DatagramPacket.getAddress', 0x449: 'm5.l.n', 0x44d: 'TextUtils.equals',
                          0x46e: 'SSDPResponseMsg.getDeviceid', 0x472: (0x0d13, 10191),
                          0x47e: 'd7.e.r', 0x481: 'd7.e.s', 0x4af: 'd7.c$a.o'},
    'com.vivo.connbase.App.onCreate': {0xdf: 'ConnectSessionManagerImpl.<init>'},
    SESSIONS + '.D': {0x14: 'ConnectSessionManagerImpl.F'},
    SESSIONS + '.F': {0x32: 'ConnectSessionManagerImpl.u0', 0x38: 'Map.containsKey',
                      0x7c: 'connect.a$a.a', 0x86: 'Map.put', 0x89: (0x0511,)},
    SESSIONS + '.N': {0: 'ConnectSessionManagerImpl.u0', 4: 'ConnectSessionManagerImpl.g'},
    SESSIONS + '.u0': {0x13: 'connect.b.a'},
    WLAN + '$b.onReceivedPayload': {0xde: 's6.c.p', 0xe2: 'n5.u2.S', 0xe8: (0x0039, 0x17), 0xfb: 'n5.u2.T'},
    WLAN + '.S': {0: (0x0061, 0xc6ae, 0x0010)},
    WLAN + '.T': {0: 'n5.u2.z0'},
    WLAN + '.z0': {0x2b: (0x0048, 0x0200), 0x41: (0x0038, 0x41), 0x82: 'n5.u2.u0',
                   0x47: (0x3312, 0x3032, 0x32), 0x7a: 'n5.u2.t0'},
    WLAN + '.a1': {8: 'w4.n.a', 0xd: (0x0139, 0x6e), 0x22: '=isAutoConnect', 0x28: '=1',
                   0x2e: (0x0138, 0x35), 0x63: (0x020f,)},
    CORE + 'w4.n.a': {8: 'PowerManager.isScreenOn'},
    WLAN + '.b1': {0: '=com.vivo.gamecast.SERVICE', 7: (0x0038, 0x3f)},
    # Check the original decision and both return values. No credential,
    # authentication operation or automatic-connection input is generated.
    WLAN + '.h0': {2: (0x0112,), 5: 'JSONObject.optString', 0xb: 'JSONObject.optString',
                   0xf: 'TextUtils.isEmpty', 0x13: (0x1512, 0x0439, 0x81),
                   0x95: (0x050f,), 0xab: (0x010f,)},
    WLAN + '.u0': {4: '=authentication failed', 6: 'n5.u2.a1', 0x1c: 'n5.u2.b1',
                   0x3a: 'n5.u2.n0', 0x4a: 'finddevice.c.w',
                   0x4d: 'n5.u2.n0', 0x97: 'x4.f.D', 0x9b: (0x0539, 8),
                   0xa2: (0x000e,), 0xa6: 'Socket.getInetAddress', 0xb1: 'connect.a.v1',
                   0x10d: (0x0039, 0x46), 0x113: 'JSONObject.<init>', 0x116: 'n5.u2.h0',
                   0x11a: (0x0839, 0xd), 0x11f: (0x0013, 28),
                   0x123: 'n5.u2.f1', 0x126: (0x000e,), 0x162: (0x4312,), 0x163: 'm5.p$a.g',
                   0x17f: 'm5.p$a.e', 0x187: 'w4.i.u', 0x18b: 'm5.p$a.n', 0x1b7: 'm5.p$a.d',
                   0x1cb: 'w4.t.b', 0x1ed: 's6.g.u', 0x1fc: 'x4.e.s', 0x200: 'n5.u2.Y0'},
    CORE + 'w4.i.u': {0: 'TextUtils.isEmpty', 4: (0x0038, 4, 0x0112, 0x010f)},
    CORE + 'x4.e.<init>': {6: (0x0016, 30000)},
    WLAN + '.Y0': {0x66: 'Handler.postDelayed'},
    WLAN + '$j.run': {0x49: (0x2712, 0x0812), 0x4b: 'n5.u2.X'},
    WLAN + '.X': {0: 'n5.u2.p0'},
    'com.vivo.finddevice.c.w': {0xa: 'x4.f.S'},
    'com.vivo.finddevice.c.O': {0x7f: 'r7.b.isEnabled', 0x8f: 'r7.c.g', 0x96: 'finddevice.c.y',
                                0xb5: 'finddevice.c.v'},
    'com.vivo.finddevice.c.v': {2: 'r7.e.z', 6: 'Map.put'},
    'com.vivo.finddevice.c.D': {0xa: 'Map.get'},
    CORE + 'w4.t.b': {6: 'DeviceScanManager.getBleDeviceScanner', 0xf: (0x0338, 0x8f),
                      0x11: 'finddevice.a.d', 0x15: (0x0539, 4, 0x0029, 0x87),
                      0x1d: 'DeviceScanManager.getServiceScanner', 0x21: 'finddevice.c.D',
                      0x25: (0x0539, 0x49), 0x27: '=com.vivo.gamecast.SERVICE', 0x6d: (0x020f,),
                      0x99: 'q7.e.r', 0x9c: (0x1812, 0x080f), 0xb8: (0x020f,)},
    NOTIFY + '.r': {5: '=type', 7: (0x3112,), 8: 'Bundle.putInt', 0xb: 'w4.h.C',
                    0xf: '=config_json', 0x11: 'Bundle.putString', 0x14: '=timestamp', 0x3b: 'q7.e.n'},
    NOTIFY + '.n': {4: 'r7.a.getPkg', 8: 'TextUtils.isEmpty', 0x56: 'q7.e$b.b'},
    NOTIFY + '$b.b': {0: 'q7.e$b.r'},
    NOTIFY + '$b.r': {0: 'q7.e$b.i', 3: (0x1012,), 4: 'q7.e$b.t'},
    NOTIFY + '$b.i': {0x2d: '=com.vivo.find.device.sdk.SCAN_RESULT_SERVICE',
                      0x34: 'Intent.setPackage', 0x55: 'Context.bindService', 0x59: (0x0438, 0x1a)},
    NOTIFY + '$b.t': {0x38: 'Handler.obtainMessage', 0x3c: 'Message.sendToTarget'},
    NOTIFY + '$b$b.handleMessage': {5: (0x1112, 0x1032, 0x26), 0x36: 'q7.e$b.g',
                                    0xb: (0x3112, 0x1032, 0xc), 0x22: 'q7.e$b.c'},
    NOTIFY + '$b.g': {0: 'q7.e$b.l'},
    NOTIFY + '$b.l': {9: (0x0038, 0xe5), 0xf: 'IBinder.isBinderAlive', 0x13: (0x0038, 0xd0),
                      0x7e: 'IFoundDevice.onDevice', 0x102: 'CopyOnWriteArrayList.add'},
    NOTIFY + '$b.onServiceConnected': {0: (0x3112,), 1: 'q7.e$b.t'},
    NOTIFY + '$b.c': {0: 'q7.e$b.n'},
    NOTIFY + '$b.n': {0x31: 'IFoundDevice$Stub.asInterface', 0x60: 'CopyOnWriteArrayList.iterator',
                      0x70: 'q7.e$b.l'},
    CLIENT + '.rejectConnectionParamError': {2: 'VivoConnectService.access$1800', 0x13: (0x000e,),
                                             0x54: 'x4.f.N', 0x58: (0x0039, 0x46),
                                             0xad: 'VivoConnectService$Client$7.<init>'},
    CLIENT + '$7.run': {9: 'f6.a.h', 0xd: (0x0139, 0x16), 0x33: 'Integer.intValue', 0x37: 'l5.c.D'},
    CORE + 'l5.c.D': {0: 'l5.c.K', 6: 'm5.n.D'},
    WLAN + '.D': {5: 'x4.f.N', 0x3c: 'PCDiscoveryManager.isPcSuiteConnect',
                  0x42: 'connect.a.U', 0x46: 'n5.u2.f1'},
    WLAN + '.f1': {0x26: (0x1012, 0x0123), 0x29: (0x448d, 0x0212, 0x044f, 0x0201),
                   0x2d: 's6.c.e', 0x33: 's6.c.E', 0x36: 's6.c.I', 0x3c: 's6.c.B',
                   0x5b: 'n5.u2.i1', 0x5e: (0x0738, 8), 0x62: 's6.g.z'},
    WLAN + '.i1': {0x22: '=connbaseVersion', 0x29: '=mobilePcsuiteVersion', 0x50: 's6.c.D'},
    CORE + 'u6.c.run': {0x7f: 'App.getDeviceId', 0x83: 's6.c.K', 0x8d: 'w4.h.z',
                        0xe7: '=PAY_LOAD_', 0x147: 'OutputStream.write'},
    # Reverse direction, scan filter and delivery to a manual scanner.
    WLAN + '.o': {6: 'w4.i.u', 0x58: 'n5.u2.E0', 0xe3: 'n5.u2.B0'},
    WLAN + '.B0': {0x16: 'm5.l.o'},
    CORE + 'm5.l.o': {0x47: 'TextUtils.equals', 0x4b: (0x0039, 3), 0x56: 'App.getDeviceId',
                      0x5e: (0x0038, 3), 0x69: 'm5.l$a.a', 0x6d: (0x0039, 3),
                      0xc6: '=pc', 0xce: (0x4012,), 0x1ce: 'm5.l.u'},
    CORE + 'm5.l$a.a': {0: 'm5.q.t', 4: (0x0038, 6, 0x0339, 4, 0x0112, 0x010f)},
    CORE + 'm5.l.u': {0x57: (0x0238, 0x3d), 0x88: 'w4.h.C', 0x8c: 'IScanCallback.onFound'},
    WLAN + '.m0': {0: '=port', 0x24: 'PCDiscoveryManager.isPcSuiteConnect',
                   0xcd: 'JSONObject.optString', 0xd7: 'JSONObject.put'},
    WLAN + '.t0': {2: 's6.c.u', 6: 's6.c.s', 0xa: 'x4.f.N', 0x17: (0x000e,),
                   0x26: 'x4.l.J', 0x67: 'IConnectionCallback.onConnectionResult'},
}

PCS = {
    'com.vivo.aiengine.find.device.sdk.impl.FoundDeviceService.onBind': {0xd: 'sdk.a.a.<init>'},
    SDK + '.onDevice': {5: (0x1012,), 6: 'Message.obtain', 0xa: 'Message.sendToTarget'},
    SDK + '$c.handleMessage': {0x21: '=type', 0x3c: '=config_json', 0x40: '=timestamp',
                               0x88: (0x3412, 0x4233, 0x11), 0x8b: 'BaseBundle.getString',
                               0x8f: 'BaseBundle.getLong', 0x95: 'sdk.a.a.a'},
    SDK + '.a': {0x15: 'Gson.fromJson', 0x4d: (0x0338, 0x16), 0x5f: 'sdk.a.a$b.a'},
    SDK + '$b.a': {8: 'k1.a$a.onFoundService'},
    PC + 'PcSuiteApplication.onCreate': {0x103: (0x0138, 0x15b), 0x150: 'PcSuiteApplication$f.<init>',
                                        0x153: 'm1.a.a'},
    'm1.a.a': {0x17: 'sdk.a.a.a'},
    PC + 'PcSuiteApplication$f.onFoundService': {0x80: 'ScanInfo.getCustomizedData',
                                                0x8e: '=businessName', 0xa7: (0x0039, 0x31),
                                                0xdc: 'ConnectControlModel.startConnect'},
    MODEL + '.<init>': {3: (0x0013, 30000), 9: 'Looper.getMainLooper'},
    MODEL + '.startConnect': {
        2: 'util.k.a', 6: (0x0138, 3, 0x000e), 0x3e: 'F1.g.S', 0x47: (0x1312, 0x0139, 0x73),
        0x4a: 'PcSuiteObserver.l', 0x4e: (0x3133, 0xf), 0x59: 'ConnectControlModel.rejectBusyConnect',
        0x61: (0x0139, 0x45), 0x65: (0x0038, 0x34), 0x6f: 'String.equals', 0x73: (0x0038, 0x19),
        0x95: 'ConnectControlModel.rejectBusyConnect',
        0xa2: 'ConnectControlModel.rejectBusyConnect', 0xaa: (0x0413, 50, 0x4133, 0xf),
        0xb7: 'ConnectControlModel.rejectCloudBusyConnect', 0xcd: (0x3412,),
        0xed: '=isAutoConnectNew', 0xf9: '=connectType', 0xfb: 'JSONObject.optInt',
        0x173: 'ScanInfo.isSameOpenId', 0x177: (0x0538, 4), 0x17b: (0x4832, 0x52),
        0x17f: 'PcSuiteApplication.S', 0x183: (0x0138, 3), 0x18a: 'F1.y.N', 0x18e: (0x0138, 0xb),
        0x19d: 'i2.h.v', 0x1a1: (0x0138, 8), 0x1a8: (0x000e,), 0x1b5: 'ConnectControlModel.postDialogRunnable',
        0x1c3: 'ConnectControlModel$10.<init>', 0x1c6: 'H1.b.e', 0x1c9: 'H1.b.d'},
    'H1.b.c': {0x1e: 'LinkedList.pop', 0x43: 'Handler.postDelayed'},
    'H1.b$a.run': {2: 'Runnable.run'},
    MODEL + '$10.run': {4: (0x3112,), 6: 'i2.h.s', 0x1e: 'i2.h.z', 0x26: 'i2.h.y', 0x29: 'i2.h.B'},
    MODEL + '.postDialogRunnable': {0x13: 'Handler.postDelayed'},
    MODEL + '$DialogRunnable.run': {0x28: 'i2.h.o'},
    'i2.h.B': {7: 'F1.y.N', 0xb: (0x0238, 3, 0x000e), 0x10: (0x0238, 0x123),
               0x12: 'Dialog.isShowing', 0x16: (0x0239, 0x11d), 0x91: 'Dialog.show'},
    'com.vivo.connect.sdk.f.c.rejectConnection': {0x29: 'sdk.f.c$o.<init>', 0x2e: 'Handler.post'},
    'com.vivo.connect.sdk.f.c$o.run': {0x36: 'IClient.rejectConnectionParamError'},
}
for method, status in [('rejectBusyConnect', 11), ('rejectCloudBusyConnect', 13)]:
    PCS[MODEL + '.' + method] = {0xf: '=' + SUITE, 0x14: (0x0213, status),
                                 0x1a: 'CommonOptions.setErrorCode', 0x23: 'ConnectClient.rejectConnection'}

PROXY = 'com.vivo.share.proxy.services.'
POOL = 'com.vivo.share.services.VivoShareServicePool'
LINK = 'com.vivo.share.connect.ShareLinkService'
BASE = 'com.vivo.share.connect.connectbase.ConnectBaseService'
VIVOSHARE = {
    PROXY + 'ShareServiceProxy.<init>': {0x54: 'ShareServiceProxy$a.<init>', 0x57: (0x305b, 0xcb95)},
    PROXY + 'ShareServiceProxy.onBind': {0x18: (0x1254, 0xcb95, 0x0211)},
    PROXY + 'ShareServiceProxy$a.queryBinder': {0x52: (0x2012, 0x0432, 0x19), 0x70: 'proxy.services.d.<init>'},
    PROXY + 'd.<init>': {0: 'IVivoShareWholeService$Stub.<init>'},
    PROXY + 'd.registerDeviceCallback': {9: 'ShareServiceProxy.Y'},
    PROXY + 'ShareServiceProxy.Y': {6: (0x0038, 6), 8: 'IVivoShareInnerService.registerDeviceCallback'},
    POOL + '$y.registerDeviceCallback': {0xa: 'VivoShareServicePool.n'},
    POOL + '.n': {0: 'VivoShareServicePool.A0'},
    POOL + '.A0': {7: (0x0338, 8), 0xb: 'e7.c.g'},
    'e7.c.g': {0xf: 'e7.b.k'},
    'e7.b.k': {0x41: 'Map.put'},
    PROXY + 'd.startScan': {9: (0x0112,), 0xa: 'ShareServiceProxy.g0'},
    PROXY + 'd.startTransmit': {0x13: 'ShareServiceProxy.j0'},
    PROXY + 'ShareServiceProxy.g0': {6: (0x0038, 6), 8: 'IVivoShareInnerService.startScan'},
    PROXY + 'ShareServiceProxy.j0': {6: (0x0038, 6), 8: 'IVivoShareInnerService.startTransmit'},
    POOL + '$y.startScan': {0xa: 'VivoShareServicePool.d0'},
    POOL + '.d0': {0: 'VivoShareServicePool.N0'},
    POOL + '.N0': {0x1a: 'e7.j.f1'},
    'e7.j.f1': {6: 'IVivoShareInnerCallback.startScan'},
    LINK + '$m.startScan': {2: 'ShareLinkService.f1'},
    LINK + '.f1': {0x20: 'ShareLinkService.u0', 0x23: (0x0439, 6, 0x3412), 0x26: 'ShareLinkService.u0',
                   0x4a: (0x0438, 0x41), 0x55: 't6.a.d', 0x5c: 'q6.e.c', 0x60: (0x0438, 0xf),
                   0x64: 'connectbase.b.R0', 0x69: 'connectbase.b.B', 0x82: 'connectbase.b.e0'},
    't6.a.d': {4: 'ConnectClient.checkAppAuthorization', 0xd: 'Task.addOnSuccessListener'},
    't6.a$a.a': {0x1a: (0x0338, 8), 0x1e: 't6.a.a', 0x24: 't6.a.i', 0x2e: 't6.a.b'},
    't6.a.b': {0: 't6.a.f'},
    't6.a.f': {9: 'ConnectClient.openAuthorization'},
    'q6.e.c': {0: 'FtBuild.isOverSeas', 0xf: '=com.vivo.pcsuite.onlineId', 0x15: (0x1012, 0x0234, 3)},
    BASE + '$o.R0': {2: 'ConnectBaseService.n0'},
    BASE + '.n0': {0x1c: (0x1112,), 0x1d: 'AdvertiseOptions$Builder.setAdvertiseChannel',
                   0x2b: '=' + SHARE, 0x2f: 'ConnectClient.startAdvertising'},
    BASE + '$o.B': {2: 'ConnectBaseService.m0'},
    BASE + '.m0': {0xc: (0x0112,), 0x16: (0x1212,), 0x1b: 'ScanOptions$Builder.setCheckVivoAccount',
                   0x1f: 'ScanOptions$Builder.setScanChannel', 0x32: '=' + SHARE, 0x34: 'ConnectClient.startScan'},
    BASE + '$o.e0': {2: 'ConnectBaseService.g0'},
    BASE + '.g0': {5: 'List.contains', 0xd: 'List.add'},
    BASE + '$b.onFound': {0: 'String.length', 4: (0x0113, 12, 0x1034, 0x30), 0x14: 'StringBuilder.insert',
                          0x27: 'ScanInfo.getRemoteIp', 0x2c: 'Device.t', 0x32: 'ConnectBaseService.C'},
    'com.vivo.share.connect.Device.t': {0x17: (0x4412,), 0x18: 'Device$b.Y', 0x36: (0x0412,),
                                        0x37: 'Device$b.A', 0x3b: (0x3412,), 0x3c: 'Device$b.A'},
    BASE + '.C': {0: 'ConnectBaseService.a0'},
    BASE + '.a0': {0x15: 'connectbase.a.onDeviceMatch'},
    LINK + '$b.onDeviceMatch': {6: 'connect.c.o'},
    'com.vivo.share.connect.c.o': {8: 'connect.c.f', 0xc: (0x0238, 0x6d),
                                   0x8f: 'connect.c.b', 0x94: (0x0038, 5), 0x96: 'connect.c$b.onDeviceMatch'},
    'com.vivo.share.connect.c.b': {5: 'SimpleArrayMap.put'},
    LINK + '.onCreate': {0xa: 'ShareLinkService$i.<init>', 0xd: 'connect.c.r'},
    LINK + '$i.onDeviceMatch': {2: 'ShareLinkService.b'},
    LINK + '.b': {0: 'ShareLinkService.M0'},
    LINK + '.M0': {0x14: 'Set.retainAll', 0x2d: 'connect.d.k'},
    # Feature 0 discovery returns to the registered device callback.
    'a7.a$a.onServiceConnected': {0x29: 'a7.a.d', 0x2d: (0x0112,), 0x2e: 'IShareLinkManager.registerLinkObserver'},
    LINK + '$m.registerLinkObserver': {6: 'connect.d.a'},
    'com.vivo.share.connect.d.k': {9: 'ArrayMap.get', 0x5e: (0x1412,), 0x5f: 'ShareLinkObserver.onDeviceDiscover'},
    'a7.a$d.onDeviceDiscover': {0x35: 'a7.a$d$i.<init>', 0x3c: 'Handler.post'},
    'a7.a$d$i.run': {0x34: (0x1313, 0), 0x3e: (0x0402, 0x13), 0x46: 'IVivoShareInnerService.onDeviceDiscover'},
    POOL + '$y.onDeviceDiscover': {0x26: 'e7.j.y0'},
    'e7.j.y0': {0xc: (0x1233, 0x18), 0xf5: (0x1038, 0x25), 0xfb: 'e7.a.a',
                0x102: (0x0213, 1000), 0x104: 'e7.c.c'},
    'e7.c.c': {0x1f: (0x042b, 0x73, 0), 0x92: (0x0100, 4, 1000, 0, 0x62, 0),
               0x89: 'e7.a.h', 0x8d: 'e7.b.f'},
    'e7.b.f': {0x96: 'Map.values', 0xb6: 'IDeviceCallback.onDeviceDiscoveryV2', 0xc7: 'IDeviceCallback.onDeviceDiscovery'},
    POOL + '$y.startTransmit': {0xa: 'VivoShareServicePool.j'},
    POOL + '.j': {0: 'VivoShareServicePool.P0'},
    POOL + '.P0': {0x2f: 'e7.j.b0', 0x33: (0x0439, 0x2c), 0x6b: 'e7.j.c0'},
    'e7.j.b0': {6: 'IVivoShareInnerCallback.isDeviceInMatch'},
    LINK + '$m.isDeviceInMatch': {6: 'connect.c.f'},
    POOL + '$s.run': {0x73: (0x0213, 8080), 0x75: 'HttpServer.startSyncWithDynamicPort',
                      0x79: (0x0013, 0xfff6), 0xa9: 'ShareDevice.C', 0xad: (0x4412, 0x4033, 0x2c),
                      0xce: 'e7.j.J0'},
    'e7.j.J0': {0x4d: 'IVivoShareInnerCallback.pcConnectByConnectBase'},
    LINK + '$m.pcConnectByConnectBase': {0x39: 'connect.c.f', 0x3d: (0x0238, 8), 0x41: 'ShareLinkService.L'},
    LINK + '.L': {0: 'ShareLinkService.S0'},
    LINK + '.S0': {0x3d: 'ShareLinkService.N0', 0x57: 'connectbase.b.y0'},
    BASE + '$o.y0': {0x4e: 'Device.K', 0x52: (0x4212, 0x2033, 0x25), 0x6b: 'ConnectBaseService.I'},
    BASE + '.I': {0: 'ConnectBaseService.Q'},
    BASE + '.Q': {0x36: 'String.replace', 0x48: '=port', 0x61: (0x0316, 10000),
                  0x63: 'ConnectOptions$Builder.setAcceptTimeout', 0x67: (0x1112,),
                  0x68: 'ConnectOptions$Builder.setConnectChannel', 0x6c: '=' + SHARE,
                  0x76: 'ConnectOptions$Builder.setExtraInfo', 0x88: 'ConnectClient.connect'},
    BASE + '$k.onConnectionResult': {0: 'ConnectionResult.getStatus', 0x22: (0x0439, 0x56),
                                     0x31: (0x0439, 0xbc), 0x3b: (0x0438, 0xb2),
                                     0x4f: (0x0013, 12, 0x0434, 0x20), 0x6c: 'ConnectBaseService.e0'},
}


class Dex:
    """Read method boundaries and referenced symbols from a pinned DEX, in memory."""

    def __init__(self, data):
        self.data = data
        self.strings, self.types, _, _, self.methods, self.classes = (
            struct.unpack_from('<II', data, offset) for offset in range(56, 104, 8))

    def uleb(self, offset):
        result = 0
        for shift in range(0, 35, 7):
            byte = self.data[offset]
            offset += 1
            result |= (byte & 127) << shift
            if byte < 128:
                return result, offset
        raise ValueError('Bad DEX index')

    def string(self, index):
        pos, = struct.unpack_from('<I', self.data, self.strings[1] + 4 * index)
        _, pos = self.uleb(pos)
        return self.data[pos:self.data.index(0, pos)].decode('utf-8')

    def type_name(self, index):
        name, = struct.unpack_from('<I', self.data, self.types[1] + 4 * index)
        return self.string(name)[1:-1].replace('/', '.')

    def method_name(self, index):
        owner, _, name = struct.unpack_from('<HHI', self.data, self.methods[1] + 8 * index)
        return self.type_name(owner) + '.' + self.string(name)

    def bodies(self, wanted):
        owners = {name.rpartition('.')[0] for name in wanted}
        for i in range(self.classes[0]):
            owner, pos = struct.unpack_from('<I20xI', self.data, self.classes[1] + i * 32)
            if not pos or self.type_name(owner) not in owners:
                continue
            counts = []
            for _ in range(4):
                size, pos = self.uleb(pos)
                counts.append(size)
            for _ in range(2 * (counts[0] + counts[1])):
                _, pos = self.uleb(pos)
            for count in counts[2:]:  # direct and virtual methods have separate index deltas
                index = 0
                for _ in range(count):
                    delta, pos = self.uleb(pos)
                    index += delta
                    _, pos = self.uleb(pos)
                    code, pos = self.uleb(pos)
                    name = self.method_name(index)
                    if code and name in wanted:
                        length, = struct.unpack_from('<I', self.data, code + 12)
                        yield name, struct.unpack_from(f'<{length}H', self.data, code + 16)

    def matches(self, words, at, expected):
        if isinstance(expected, tuple):
            return words[at:at + len(expected)] == expected
        if at + 1 >= len(words):
            return False
        opcode, index = words[at] & 255, words[at + 1]
        if expected.startswith('='):
            return opcode == 0x1a and self.string(index) == expected[1:]
        if not (0x6e <= opcode <= 0x72 or 0x74 <= opcode <= 0x78):
            return False
        return ('.' + self.method_name(index)).endswith('.' + expected)


def check_apk(path, cases):
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != PINS[path.name]['sha256']:
            raise ValueError('Unknown sample: ' + path.name)
        matched = {}
        with zipfile.ZipFile(stream) as archive:
            for entry in archive.namelist():
                if not entry.startswith('classes') or not entry.endswith('.dex'):
                    continue
                dex = Dex(archive.read(entry))
                for name, words in dex.bodies(cases):
                    if all(dex.matches(words, pos, item) for pos, item in cases[name].items()):
                        matched[name] = words
    missing = cases.keys() - matched.keys()
    if missing:
        raise ValueError('Missing DEX evidence: ' + ', '.join(sorted(missing)))
    print(f'{path.name}  {len(matched)} methods, {sum(map(len, cases.values()))} checks')
    return matched


def check_edges(conn, pc, share):
    """Evaluate selected DEX if instructions with synthetic operands, not a DEX VM.

    Each row gives one branch, the left/right operands and expected next PC.
    Results of Android calls and prior state are *inputs*, never a live session.
    """
    comparisons = (operator.eq, operator.ne, operator.lt, operator.ge, operator.gt, operator.le)
    count = 0

    def edges(words, at, cases):
        nonlocal count
        opcode = words[at] & 255
        if not 0x32 <= opcode <= 0x3d:
            raise ValueError(f'Expected DEX if at {at:x}')
        compare = comparisons[(opcode - 0x32) % 6]
        for left, right, expected in cases:
            if opcode >= 0x38 and right != 0:
                raise ValueError('Expected comparison with zero')
            jump = words[at + 1]
            if jump >= 0x8000:
                jump -= 0x10000
            dest = at + (jump if compare(left, right) else 2)
            if dest != expected:
                raise ValueError(f'Unexpected branch at {at:x} to {dest:x}')
            count += 1

    pc_id = '02aabbccddee'
    request = pc_connection_request(pc_id)
    fields = json.loads(request[14:])
    if (b'deviceId:' + pc_id.encode() + b'\r\n' not in pc_search_packet(pc_id)
            or fields['target_id'] != pc_id or fields['service_id'] != SUITE
            or fields['account'] or fields['open_Id'] or fields['extra_info'] != '{}'
            or parse_connection_frame(request, expected_id=pc_id).event != 'request'):
        raise ValueError('Not the anonymous manual request')
    extra = json.loads(fields['extra_info'])
    edges(conn[WLAN + '.z0'], 0x41, [(fields['bytes'][0], 0, 0x82)])
    edges(conn[WLAN + '.a1'], 0x2e, [(extra.get('isAutoConnect') == '1', 0, 0x63)])
    edges(conn[WLAN + '.u0'], 0x10d, [(not fields['extra_info'], 0, 0x10f)])
    edges(conn[CORE + 'w4.i.u'], 4, [(not fields['open_Id'], 0, 6)])
    # Non-null session, scanner, notifier and advertising record. The missing
    # record path tests gamecast separately, not a general fallback for PCs.
    edges(conn[WLAN + '.u0'], 0x9b, [(0, 0, 0x9d), (1, 0, 0xa3)])
    edges(conn[WLAN + '.u0'], 0x11a, [(0, 0, 0x11c), (1, 0, 0x127)])
    wake = conn[CORE + 'w4.t.b']
    edges(wake, 0xf, [(0, 0, 0x9e), (1, 0, 0x11)])
    edges(wake, 0x15, [(0, 0, 0x17), (1, 0, 0x19)])
    edges(wake, 0x25, [(0, 0, 0x27), (1, 0, 0x6e)])
    delivery = conn[NOTIFY + '$b.l']
    edges(delivery, 9, [(0, 0, 0xee), (1, 0, 0xb)])
    edges(delivery, 0x13, [(0, 0, 0xe3), (1, 0, 0x15)])
    # Isolate the PC Suite service dispatch and the normal manual UI.
    edges(pc[SDK + '$c.handleMessage'], 0x89, [(3, 3, 0x8b), (4, 3, 0x9a)])
    edges(pc[PC + 'PcSuiteApplication$f.onFoundService'], 0xa7, [(not extra.get('businessName'), 0, 0xd8)])
    start = pc[MODEL + '.startConnect']
    edges(start, 6, [(1, 0, 8), (0, 0, 9)])
    edges(start, 0x48, [(0, 0, 0x4a), (1, 0, 0xbb)])
    edges(start, 0x4e, [(1, 1, 0x50), (-1, 1, 0x5d)])
    edges(start, 0x61, [(0, 0, 0x63), (-1, 0, 0xa6)])
    edges(start, 0x65, [(0, 0, 0x99), (1, 0, 0x67)])
    edges(start, 0x73, [(0, 0, 0x8c), (1, 0, 0x75)])
    edges(start, 0xac, [(50, 50, 0xae), (-1, 50, 0xbb)])
    edges(start, 0x177, [(0, 0, 0x17b)])
    edges(start, 0x17b, [(extra.get('connectType', 0), 3, 0x17d)])
    edges(start, 0x183, [(0, 0, 0x186)])
    edges(start, 0x18e, [(0, 0, 0x199)])
    edges(start, 0x1a1, [(1, 0, 0x1a3), (0, 0, 0x1a9)])
    show = pc['i2.h.B']
    edges(show, 0xb, [(1, 0, 0xd), (0, 0, 0xe)])
    edges(show, 0x10, [(0, 0, 0x133), (1, 0, 0x12)])
    edges(show, 0x16, [(1, 0, 0x133), (0, 0, 0x18)])
    # Phone-originated sharing needs an eligible, still present PC twice.
    edges(share[LINK + '.f1'], 0x4a, [(0, 0, 0x8b), (1, 0, 0x4c)])
    edges(share['q6.e.c'], 0x16, [(0, 1, 0x19), (1, 1, 0x18)])
    edges(conn[CORE + 'm5.l.o'], 0x4b, [(0, 0, 0x4d), (1, 0, 0x4e)])
    edges(conn[CORE + 'm5.l.o'], 0x5e, [(1, 0, 0x60), (0, 0, 0x61)])
    edges(conn[CORE + 'm5.l$a.a'], 4, [(0, 0, 0xa), (1, 0, 6)])
    edges(share[BASE + '$b.onFound'], 6, [(11, 12, 0x36), (12, 12, 8)])
    edges(share['com.vivo.share.connect.c.o'], 0xc, [(0, 0, 0x79), (1, 0, 0xe)])
    edges(share['com.vivo.share.connect.c.o'], 0x94, [(0, 0, 0x99), (1, 0, 0x96)])
    edges(share['e7.j.y0'], 0xc, [(0, 1, 0x24), (1, 1, 0xe), (3, 1, 0x24)])
    edges(share['e7.j.y0'], 0xf5, [(1, 0, 0xf7), (0, 0, 0x11a)])
    edges(share[POOL + '.P0'], 0x33, [(0, 0, 0x35), (1, 0, 0x5f)])
    edges(share[LINK + '$m.pcConnectByConnectBase'], 0x3d, [(0, 0, 0x45), (1, 0, 0x3f)])
    edges(share[POOL + '$s.run'], 0xae, [(3, 4, 0xda), (4, 4, 0xb0)])
    print(f'{count} conditional edges checked. No Binder, UI, authentication or transfer executed.')


def check_mac():
    """Reuse the two UI code checks without running the app or installation tools."""
    from vivo_mac_sharing import ARCHIVE, PINS as MAC_PINS, check_entry_points

    with ARCHIVE.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != MAC_PINS[ARCHIVE]:
            raise ValueError('Unknown PC Suite archive')
        stream.seek(0)
        _, header, _, size = struct.unpack('<4I', stream.read(16))
        entries = json.loads(stream.read(size))['files']['dist']['files']['electron']['files']

        def code(name):
            item = entries[name]
            stream.seek(8 + header + int(item['offset']))
            return stream.read(item['size']).decode('utf-8')

        check_entry_points(code('components-connection.js'), code('app-connection.js'))
    print('Mac PC Suite 7.2.1 manual connection UI checks passed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--mac', action='store_true', help='also check the pinned local Mac UI scripts')
    args = parser.parse_args()
    folder = args.folder
    check_edges(check_apk(folder / 'ConnBase.apk', CONNBASE),
                check_apk(folder / 'PcSuite.apk', PCS),
                check_apk(folder / 'VivoShare.apk', VIVOSHARE))
    if args.mac:
        check_mac()
