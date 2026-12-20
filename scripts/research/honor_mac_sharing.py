# SPDX-License-Identifier: GPL-3.0-only
"""Read-only checks of the pinned Mac bundle. No application code is run."""
import hashlib
import json
import plistlib
import re
import struct
import subprocess
from pathlib import Path


BASE = Path('/Applications/HonorConnect.app/Contents')
PLUGIN = 'OfficeCenter/plugins/libHonorFileShareServicePlugin.dylib'
ASAR = 'Resources/app.asar'
EXT = 'PlugIns/shareextension.appex/Contents'
PINNED = {
    PLUGIN: '2c8adb67914ccd7220a673d44d41375638d3ae1a7fa6cea52b30a59749d25f58',
    'OfficeCenter/libhonorshare.dylib': 'dacaf57c17770f8a09386720f16e05f962655936ef35e91f4861b76ce4283ebc',
    'OfficeCenter/libHnDeviceAuthSDK.dylib': '9ba66d3dc8c489ec4115fb80033b4dfe8d4131a5300509231521b61a459c871c',
    ASAR: 'a39fa3d72338d6539d8eb45cfa3dc1ceeac33f8180fc779efce14b208d0ad205',
    EXT + '/MacOS/shareextension': 'aa8c44ced615eb84b415e37df247d52ef5c8aba982543cb33461eb287def533b',
}


def check(value, label):
    if not value:
        raise SystemExit('Unverified: ' + label)


def inspect_registration():
    info = plistlib.loads((BASE / 'Info.plist').read_bytes())
    check(info['CFBundleShortVersionString'] == '1.0.1662', 'Mac version')
    schemes = [s for item in info['CFBundleURLTypes'] for s in item['CFBundleURLSchemes']]
    check(schemes == ['honorshareext'] and not info.get('NSServices'), 'host registrations')
    extensions = {p.parent.parent.name: plistlib.loads(p.read_bytes())['NSExtension']
                  for p in (BASE / 'PlugIns').glob('*.appex/Contents/Info.plist')}
    check({k: v['NSExtensionPointIdentifier'] for k, v in extensions.items()} == {
        'shareextension.appex': 'com.apple.share-services',
        'notifextension.appex': 'com.apple.usernotifications.content-extension',
    }, 'extension registrations')
    for target in (BASE.parent, (BASE / EXT).parent):
        # The signed entitlements may be DER-only. Read the decoded display,
        # not the user's group container or the contents of shared files.
        ent = subprocess.check_output(['codesign', '-d', '--entitlements', '-', target],
                                      stderr=subprocess.PIPE, text=True)
        keys = dict(re.findall(r'\[Key\] (\S+)\s+\[Value\](.*?)(?=\[Key\]|\Z)', ent, re.S))
        check('[Bool] true' in keys.get('com.apple.security.app-sandbox', ''), 'sandbox')
        groups = keys.get('com.apple.security.application-groups', '')
        check('[String] group.com.hihonor.hihonornote' in groups, 'share app group')
    return extensions['shareextension.appex']


def inspect_dependencies(arch):
    """Union all @rpath matches by basename, including both libDataReport copies.

    This overestimates the set of possible static dependencies. It says nothing
    about services reached via IPC, dynamic loading or embedded implementation.
    """
    root = BASE / 'OfficeCenter'
    paths = sorted([root / 'HnOfficeCenter', *root.glob('*.dylib'), *root.glob('plugins/*.dylib')])
    check(len(paths) == 107, 'OfficeCenter file count')
    check(not any(p.suffix in {'.h', '.hpp', '.swiftinterface', '.xcframework'}
                  for p in root.rglob('*')), 'OfficeCenter development files')
    data = subprocess.check_output(['otool', '-arch', arch, '-L', *paths], text=True)
    graph = {}
    seen = set()
    for line in data.splitlines():
        if line.endswith(':'):
            path = Path(line[:-1])
            seen.add(path)
            deps = graph.setdefault(path.name, set())
        else:
            name = line.strip().split(' (compatibility version', 1)[0]
            if name.startswith(('/System/', '/usr/')):
                continue
            check(name.startswith('@rpath/') and name.count('/') == 1, 'library path')
            if Path(name).name != path.name:
                deps.add(Path(name).name)
    check(seen == set(paths), arch + ' library inventory')
    start = Path(PLUGIN).name
    auth = 'libHnDeviceAuthSDK.dylib'
    check('libhonorshare.dylib' in graph[start], 'file sharing dependency')
    check({k for k, v in graph.items() if auth in v} == {'libSoftbus.dylib'}, 'auth importers')
    reachable, pending = set(), {start}
    while pending:
        name = pending.pop()
        check(name in graph, 'unresolved dependency ' + name)
        reachable.add(name)
        pending.update(graph[name] - reachable)
    check(len(reachable) == 34 and auth not in reachable, arch + ' sharing dependencies')
    print(f'{arch}: {len(paths)} files, {len(reachable)} names including share plugin, '
          'DeviceAuthSDK only imported by Softbus')


def inspect_ui(file):
    _, size, _, length = struct.unpack('<IIII', file.read(16))
    header = json.loads(file.read(length))

    def read(path):
        entry = header
        for key in path.split('/'):
            entry = entry['files'][key]
        file.seek(8 + size + int(entry['offset']))
        return file.read(entry['size']).decode('utf-8')

    def ordered(path, *markers):
        src = read(path)
        pos = 0
        for word in markers:
            at = src.find(word, pos)
            check(at >= 0, path + ' ' + word)
            pos = at + len(word)

    suits = 'node_modules/@honor/app-suits/js/'
    guide = json.loads(read('node_modules/@honor/app-note-main/locales/zh-CN.json'))
    steps = [guide[f'user_guide_honor_share_{i}'] for i in range(1, 6)]
    check('Mac' in steps[0] and '打开“荣耀分享”开关' in steps[1]
          and '蓝牙' in steps[2] and '同一 WLAN' in steps[2] and 'Finder' in steps[3]
          and '接收端确认' in steps[4], 'manual sharing guide')
    check(all('登录' not in s and '账号' not in s for s in steps)
          and '登录同一账号' in guide['user_guide_trust_circle_6'], 'account wording')
    ordered('dist/ElectronAppWrapper.js', "app.on('open-url'", 'honorshareRouter',
            'SUITS_SWITCH_TAB', 'honorshare_key', 'honorshareFromRight')
    ordered(suits + '1486.js', 'honorshareFromRight', 'clear path', '6e4')
    ordered(suits + '3788.js', 'honorsharePathFromRight', 'onDeviceItemClicked',
            'Y(t,j.summary)', 'dropOnDeviceItem', 'handleShareFileFromRight')
    ordered(suits + '7109.js', 'null!=H&&H.value?', 'hasLogin:L', 'BUILD_TYPE_MAC',
            'startPublishMsg', 'WlanBtSwitchView:clearTimeout', 'ScanningView:',
            '3e4', 'D_()', '!Ir&&', 'allow to be found view', 'Ir&&', 'honor-share-header',
            'IDS_HONOR_SHARE_HELP_15', 'IDS_HONOR_SHARE_HELP_16')
    ordered('node_modules/@honor/app-independ/dist/js/index.js',
            'honor-share-receive-btn-wrapper', 'SAVE_AS', 'REFUSE', 'RECEIVE',
            'case hp.READY:return b.isSameAccount?null:')


def main():
    for path, digest in PINNED.items():
        h = hashlib.sha256()
        with (BASE / path).open('rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        check(h.hexdigest() == digest, path)
    ext = inspect_registration()
    for arch in ('arm64', 'x86_64'):
        inspect_dependencies(arch)
    rule = ext['NSExtensionAttributes']['NSExtensionActivationRule']
    check(all(s in rule for s in ('public.file-url', 'public.image', 'public.movie',
                                  '@count > 0', '@count < 1000')), 'activation')
    with (BASE / ASAR).open('rb') as f:
        inspect_ui(f)
    asm = subprocess.check_output(['otool', '-arch', 'arm64', '-Vt', BASE / PLUGIN])
    text = subprocess.check_output(['c++filt'], input=asm).decode('utf-8', 'replace')
    login_calls = re.findall(r'^([0-9a-f]+)\tbl\t[^\n]*::IsAccountLogin\(\)$', text, re.M)
    check([int(s, 16) for s in login_calls] == [0x44884, 0x97e34], 'direct login checks')
    check(re.search(r'^0000000000044888\tcbz\tw0, 0x448a4$', text, re.M), 'preview branch')
    for address, marker in {
        0x3e73c: 'HonorShareDtcpAdapter::Init() (.cold.2)',
        0x969a0: 'SetAllowDiscoverRegistry', 0x969b0: 'StartAllowDiscoverByOtherDevice',
        0x3eb38: 'DtcpApi::RegisterReceiveListener', 0x3f2e4: 'DtcpApi::Publish',
        0x44024: 'GetAllowDiscoverSwitchStatus', 0x44884: 'IsAccountLogin',
        0x448a4: 'HonorShareTasksMgr::GetInstance', 0x97e34: 'IsAccountLogin',
        0x448c0: 'HonorShareTasksMgr::OnPreviewReceive', 0x6a374: '::PostPreviewReceive',
        0x6ea00: 'HonorShareDtcpAdapter::OnRecvConfirm', 0x6eab4: '::OnRecvReject',
        0x67128: '::SendTaskToRemote', 0x40854: 'DtcpApi::SendFile',
    }.items():
        line = text.partition(f'{address:016x}\t')[2].partition('\n')[0]
        check(marker in line, hex(address))
    print('HonorConnect 1.0.1662 arm64: extension, picker, consent UI and DTCP call sites match')


if __name__ == '__main__':
    main()
