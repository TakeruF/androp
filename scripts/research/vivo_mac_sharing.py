# SPDX-License-Identifier: GPL-3.0-only
"""Check static PC Suite 7.2.1 sharing evidence on macOS. No application startup.

Only pinned installation files and synthetic packets are read. No Electron
execution, Finder integration, application state, credentials, IPC or network.
"""
import base64
import hashlib
import json
from pathlib import Path
import plistlib
import re
import struct
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'Sources'))
from vivo_discovery import classify_picker_reply, classify_vivo_ssdp, pc_search_packet

RESOURCES = Path('/Applications/pcsuite.app/Contents/Resources')
ARCHIVE = RESOURCES / 'app.asar'
SERVICE = RESOURCES / 'vivoesService/VivoConnService/VivoConnService'
EXT = RESOURCES / 'PlugIns/pcsuite_ex.appex/Contents'
PINS = {
    ARCHIVE: '7dc3666b2af657bb2b30e2b81f77336c4ebc77f5940d10e16dd28fca740f45f8',
    SERVICE: '798df83749821aea1c9d85366354e1a585e9505feb25f37cb9f532d783f94211',
    EXT / 'MacOS/pcsuite_ex': '82bc2890b12cc83edc72440b16a499a952313c8d4ad5a73807b25af5efa4215e',
}


def require(value, label):
    if not value:
        raise ValueError('Evidence mismatch: ' + label)


def check_installation():
    for path, digest in PINS.items():
        with path.open('rb') as stream:
            require(hashlib.file_digest(stream, 'sha256').hexdigest() == digest, path.name)
    with (RESOURCES.parent / 'Info.plist').open('rb') as stream:
        info = plistlib.load(stream)
    require(info['CFBundleShortVersionString'] == '7.2.1', 'version')
    require(not any(key in info for key in ('NSServices', 'NSScriptingDefinition',
                                           'NSAppleScriptEnabled', 'CFBundleDocumentTypes')), 'handlers')
    with (EXT / 'Info.plist').open('rb') as stream:
        extension = plistlib.load(stream)['NSExtension']
    require(extension['NSExtensionPointIdentifier'] == 'com.apple.FinderSync', 'extension')


def sequence(source, begin, end, *anchors):
    # Source positions are character indices in decoded UTF-8, not
    # byte offsets. Only report anchor names, never bundled content.
    for anchor in anchors:
        index = source.find(anchor, begin, end)
        require(index >= 0, anchor)
        begin = index + len(anchor)


def check_entry_points(ui, connections):
    """Check which UI is requested by the 7.2.1 handlers, not just their names."""
    sequence(ui, 281240, 282230, 'get openQrcodeContext()', 'opentype:"qrcode"',
             'this.netStatus||', 'opentype="usb"', 'openQrcode(e=', 'showMultiConnectModal({type:e}')
    sequence(ui, 451378, 451680, 'no-login-btn', 'openQrcode(e.openQrcodeContext.opentype)')
    sequence(ui, 450450, 450750, 'connect-dialog-scan', 'QRCode2')
    require(ui[398518:399650].count('"VTabPane"') == 2, 'connection tab count')
    sequence(ui, 398518, 399650, '"VTabs"', '"VTabPane"', 'value:"qrcode"', '"VTabPane"', 'value:"usb"')
    sequence(connections, 423118, 423642, 'showMultiConnectModal(', '"deviceScan"==e.type?',
             'showConnectionGeneralModal(d.MULTI_CONNECT.name', 'type:"qrcode"')
    sequence(connections, 423642, 424011, 'showDeciveScanModal(',
             'showConnectionGeneralModal(d.MULTI_CONNECT.name', 'type:"qrcode"')
    sequence(connections, 430321, 430625, 'showPhoneScanModal(', 'showMultiConnectModal({type:"qrcode"')
    sequence(connections, 941600, 941957, 'else s=[]', 'setPreConnectDevicesList(s)', 'because not login')
    sequence(connections, 178552, 178969, '1==', 'forwardData', 'connect_status',
             'show_phoneNeedAgree_modal', 'show_connecting_modal')


def check_ui():
    with ARCHIVE.open('rb') as stream:
        _, header, _, size = struct.unpack('<4I', stream.read(16))
        require(0 < size < header < 16 << 20, 'archive header')
        items = json.loads(stream.read(size))['files']['dist']['files']['electron']['files']

        def read_entry(entry):
            stream.seek(8 + header + int(entry['offset']))
            raw = stream.read(entry['size'])
            require(len(raw) == entry['size'], 'truncated script')
            return raw

        def code(name):
            return read_entry(items[name + '.js']).decode('utf-8')

        def scripts(tree):
            for name, item in tree.items():
                if 'files' in item:
                    yield from scripts(item['files'])
                elif name.endswith('.js') and not item.get('unpacked'):
                    yield read_entry(item)

        # Literal references only. A dynamic call cannot be ruled out.
        references = {b'showBleScanModal': 1, b'showWlanScanModal': 1,
                      b'BLE_SCAN.name': 1, b'WLAN_SCAN.name': 1,
                      b'DEVICE_SCAN.name': 0, b'PHONE_SCAN.name': 0}
        count = 0
        for script in scripts(items):
            count += 1
            for key in references:
                references[key] -= script.count(key)
        require(count == 419 and not any(references.values()), 'scan UI references')

        renderer = code('renderer')
        sequence(renderer, 14589000, 14590100, 'initRightMenu()', 'currentShowPhone', 'currentShowPad',
                 'getPreConnectDevicesList()', 'isSupportFree', 'isConnected:!1', 'WINDOW_RIGHT_MENU')
        sequence(renderer, 14592800, 14593620, 'getPreDevices()', 'rescanDeviceList()', 'isLogin()',
                 'delay(2e3)', 'isLogin()', 'analysisPreConnectDeviceListFailResason', 'setPreConnectDevicesList')
        sequence(renderer, 19744200, 19747850, 'RIGHT_MENU_TRANSFER', 'openFileManager(e)',
                 'feelFreeTransfHandler(e,a,n,t)', 'getPreConnectDevicesList()', 'getRightMenuFiles',
                 'FEEL_TRANSF_RIGHT_MENU', 'showQRcodeScanModal', 'EVOKE_LOGIN', 'getMobileDevice',
                 'deviceNotConnected', 'OPEN_FILE_MANAGER')
        sequence(renderer, 14576200, 14577400, 'openFilemanger(e)', 'fileManagerReady',
                 'FM_UPLOAD_FILES', 'FM_READY', 'FM_UPLOAD_FILES')
        sequence(renderer, 14943800, 14945400, 'FM_UPLOAD_FILES', 'onHandleOuterUploadFiles(e)',
                 'handleOuterUploadFiles')
        sequence(renderer, 19836280, 19838100, 'handleOuterUploadFiles=', 'getMobileDevice',
                 'device not connect', 'dedup:', 'uploadWhenPcRightClickShare')
        modules = code('app-modules')
        sequence(modules, 1603970, 1604330, 'uploadWhenPcRightClickShare=', 'createUploadTask(e)')
        sequence(modules, 3590640, 3591300, 'createUploadTask(e)', 'getUploadPath',
                 'isHasDirectoryByPaths', 'createTask', 'type:"upload"')
        sequence(renderer, 0, len(renderer), 'OPEN_URL_PATH.SHARE_IMPORT', 'MODULE_TYPE.NOTE')
        ui = code('components-connection')
        sequence(ui, 105500, 106800, 'refreshClick()', 'start_ble_scan()', 'startLocalNetworkScan()')
        sequence(ui, 113100, 114600, 'isDeviceInPreDeviceList', 'connectDeviceByDeviceId', 'doWlanConnect')
        sequence(ui, 317000, 318250, 'get deviceList()', 'currentShowPhone', 'currentShowPad',
                 'isLogin', 'netStatus', 'showPreConnectDevices')
        connections = code('app-connection')
        check_entry_points(ui, connections)
        sequence(connections, 430625, 431010, 'showBleScanModal', 'BLE_SCAN.name',
                 'showWlanScanModal', 'WLAN_SCAN.name')
        sequence(connections, 196200, 196820, 'currentRomVersion', 'getOSVersion', 'isSupportFree',
                 'comparisonVersionCode(r,"6.0")')
        sequence(connections, 245000, 250980, 'startLocalNetworkScan()', 'queryAdapter', 'wlan_enable',
                 'wiredNet_enable', 'startSSDPScan', 'SSDPQueryAll', 'setLocalNetworkDevicesList(r.data)',
                 'doWlanConnect', 'makeToken(O)', 'connectSSDP', 'get ip receive', 'setConnectToken(P)',
                 'connect_device2')
        sequence(connections, 43800, 44240, 'getConnectToken()', 'negotiateFingerprintAndToken',
                 'fingerprint', 'newToken')
        main = code('main')
        sequence(main, 1030300, 1030950, 'rightMenuTransfer', 'RIGHT_MENU_TRANSFER', 'SUCCESS')
        sequence(main, 1481900, 1482410, 'drop_files_info', 'drop_file_to_phone')
        sequence(main, 4554800, 4555430, 'API_DROP_FILE_TO_PHONE', 'type:"tar"', 'getPinOptions')


def check_native():
    def section(segment, name):
        raw = subprocess.check_output(['otool', '-arch', 'arm64', '-s', segment, name, str(SERVICE)],
                                      text=True)
        words = {}
        for line in raw.splitlines():
            if re.match(r'^00000001[0-9a-f]{8}\s', line):
                address, *parts = line.split()
                for i, word in enumerate(parts):
                    words[int(address, 16) + 4*i] = int(word, 16)
        return words

    def slot(words, metadata, offset, implementation):
        addr = metadata + offset
        require(words[addr] + (words[addr + 4] << 32) == implementation, hex(addr))

    data = section('__DATA', '__data')
    objc = section('__DATA', '__objc_data')
    slot(data, 0x100345ce0, 0x88, 0x1000991f4)  # notifySubscribers
    slot(objc, 0x100341228, 0xf8, 0x10003a900)  # checkNetWorkStatus
    slot(objc, 0x100341228, 0x108, 0x1000403b4)  # sendSsdp
    slot(objc, 0x100341138, 0x80, 0x1000380cc)  # sendResponseData
    slot(objc, 0x100341138, 0x88, 0x100038ed4)  # sendSearchData
    anchors = {
        0x1000da834: 'WlanDetectedDeviceCompare', 0x1000da84c: '#0x88]',
        0x1000651a4: '#0xf8]', 0x1000651c0: '#0x108]', 0x1000651c8: 'w0, #0x5',
        0x1000651cc: '_sleep', 0x1000651d0: '0x100065188',
        0x10004072c: 'serviceIdO8rawValue', 0x1000407c0: '#0x80]', 0x1000407d0: 'blr',
        0x100038f68: 'M-SEARCH * HTTP/1.1', 0x100038fe0: 'openId:', 0x100039038: 'Service:',
        0x100099878: 'com.vivo.pcsuite.SERVICE', 0x1000998a0: 'com.vivo.share.CONNECT_PC',
    }
    with subprocess.Popen(['otool', '-arch', 'arm64', '-tV', str(SERVICE)],
                          stdout=subprocess.PIPE, text=True, errors='replace') as process:
        for line in process.stdout:
            if line.startswith('00000001'):
                address = int(line[:16], 16)
                if address in anchors and anchors[address] in line:
                    del anchors[address]
        require(process.wait() == 0, 'otool')
    require(not anchors, ', '.join(map(hex, anchors)))


def check_packets():
    suite, share = 'com.vivo.pcsuite.SERVICE', 'com.vivo.share.CONNECT_PC'
    request = pc_search_packet('02aabbccddee')
    require(request.endswith(('Service:' + suite + '--' + share + '\r\n\r\n').encode()), 'service list')
    # Short ConnBase discovery and the compiled Mac search template differ.
    require(b'\r\nopenId:\r\n' in request and b'Host:' not in request, 'anonymous query')
    for device in ('pc', 'mobile', 'pad'):
        for record, label in ((suite, 'pcsuite'), (share, 'share_only'), (suite+'--'+share, 'pc_share')):
            obj = dict(deviceType=device, deviceId='abc123', deviceName='fixture', serviceRecord=record)
            binary = base64.b64encode(json.dumps(obj, separators=(',', ':')).encode())
            raw = b'RESPONSE * HTTP/1.1\r\nDATE:fixture\r\ncompatGsonStr:' + binary + b'\r\n'
            require(classify_vivo_ssdp(raw, detailed=True), 'response')
            expected = None if device == 'pc' else device + '_' + label
            require(classify_picker_reply(raw) == expected, 'picker')


if __name__ == '__main__':
    check_installation()
    check_ui()
    check_native()
    check_packets()
    print('PC Suite 7.2.1: pinned files, QR/USB entry, 3 redirects, 419 scripts, '
          'SSDP dispatch and 9 synthetic replies verified statically')
