# SPDX-License-Identifier: GPL-3.0-only
"""Offline Mac PC Suite 7.2.1 navigation check.

Use only pinned UI functions. Synthetic state replaces the device and login
store. Record requests to display dialogs or start a connection, never run a
transport, Electron, an account service or a real PC Suite process.
"""
import hashlib
import json
import shutil
import struct
import subprocess

from vivo_mac_sharing import ARCHIVE, PINS, require


def _read():
    with ARCHIVE.open('rb') as stream:
        require(hashlib.file_digest(stream, 'sha256').hexdigest() == PINS[ARCHIVE], '7.2.1 archive')
        stream.seek(0)
        _, header, _, size = struct.unpack('<4I', stream.read(16))
        items = json.loads(stream.read(size))['files']['dist']['files']['electron']['files']

        def read(name):
            item = items[name + '.js']
            stream.seek(8 + header + int(item['offset']))
            return stream.read(item['size']).decode('utf-8')

        return read('components-connection'), read('app-connection'), read('renderer')


# Character offsets into the two pinned scripts. Each marked section is run
# verbatim, with its original minified imports resolved to local test doubles.
def _program():
    ui, app, renderer = _read()
    return r"""
'use strict';
const log = [], window = {_log: {info() {}}};
const output = value => log.push(value);
const fake = v => ({default: v}), singleton = v => fake({getInstance: () => v});
const phone = {id: 'sample', deviceType: 'phone', deviceName: 'sample'};
const state = new Proxy({}, {get: (_, key) => key});
const helper = {__awaiter(self, args, P, gen) {
    const steps = gen.call(self);
    const run = ({done, value}) => done ? value : Promise.resolve(value).then(x => run(steps.next(x)));
    return Promise.resolve(run(steps.next()));
}};
const Modal = (() => {
    const o = helper, r = {DeviceType: {PHONE: 'phone'}, CONNECT_DIALOG_SIZE: {}};
    const d = {MULTI_CONNECT: {name:'multi'}, NEED_PHONE_AGREE: {name:'phoneConsent'},
        CONNECTING: {name:'connecting'}, CONNECT_FAILED: {metaData:{phone:{}}}};
    const l = {delay() {}};
    return class {
        static showConnectionGeneralModal(name, options) { output(options.type || name); }
""" + app[423111:423999] + app[430195:430625] + app[426701:427520] + r"""
    };
})();
// Render the no-login button and invoke its bound handler.
function render(fn, view, visit) {
    const id = v => v;
    fn.call(Object.assign(view, {_self: {}, $createElement:visit, $t:id, _v:id, _s:id, _e() {}}));
}
function manual(netStatus) {
    const a = {ConnectionModal: Modal}, o = {sendTask(){}}, s = {CONNECT_DATA_ANALYTICS_SINGLE_EVENT: {}};
    class View {
""" + ui[281241:281458] + ui[281925:282217] + r"""
    }
    let click;
    render(""" + ui[450738:451707] + r""", Object.assign(new View(), {netStatus}), (tag, attrs) => {
        if (tag === 'VButton' && attrs.staticClass.includes('no-login-btn')) click = attrs.on.click;
    });
    click();
}
// Use the shipped update handler's list selection. The device has already
// passed discovery. No connection history or real user data is supplied.
function cards(loggedIn, online, devices) {
    const t = {devices}, o = {openId:loggedIn}, sessionStorage = {};
    const I = singleton({analysisPreConnectDeviceListFailResason: v => v});
    const R = {getStorageItem: () => 0}, y = fake({filterNeedDisconnectDevice(){},executeDisconnect(){}});
    let stored;
    const l = fake({setPreConnectDevicesList: v => stored = v, getCurrentShowPhone(){}, getCurrentShowPad(){}});
    function* update() {
""" + app[941094:941925] + r"""
    }
    if (!update().next().done) throw Error('unexpected delayed update');
    const d = {isLogin: () => loggedIn}, h = state, c = {CONNECT_STATE: state};
    const r = fake({getHistoryDeviceMap(){},getLastConnectSuccDevice(){},getHistoryDevice(){}});
    class View {
""" + ui[317146:318836] + r"""
    }
    return Object.assign(new View(), {preConnectDevices: stored, isLogin: loggedIn, netStatus: online});
}
// Finder view and menu event handler use the same already-filtered store.
// Record menu construction and UI intent only. Files, IPC and router are fake.
async function finder(model, target) {
    const i = helper, p = {ConnectionModal:Modal}, b = {DeviceType:{}, CONNECT_SOURCE:state};
    const c = {EVENT_BUS_ENUM:state}, u = fake({$emit: name => output(name)});
    const k = fake({getPreConnectDevicesList:()=>model.preConnectDevices,
        getUserInfo:()=>({openId:model.isLogin})}), m = k;
    const E = fake(()=>({})), process = {env:{}};
    const l = () => ({ipcRenderer:{send: (_, msg) => output(msg.data.deviceList.length)}});
    const h = singleton({addTask: (_, type) => output(type)});
    class View {
        getRightMenuFiles() {return ['sample.txt']}
""" + renderer[14589434:14589999] + renderer[19745861:19747800] + r"""
    }
    const menu = Object.assign(new View(), {netStatus:model.netStatus, $router:{push(){}}});
    menu.initRightMenu();
    await menu.feelFreeTransfHandler('/home', target, []);
}
// A card click dispatches to a modal or to the transport selector. The
// transport itself is never run. No device identity or account is modified.
function clickCard(card) {
    const d = {DeviceType:{PHONE:'phone',PAD:'pad'}}, c = {sendTask(){}};
    const r = {CONNECT_DATA_ANALYTICS_SINGLE_EVENT:{}}, h = {ConnectionModal: Modal};
    const w = fake({getTransferMobileDevice(){}});
    let pending;
    const p = singleton({connectDevice: args => {pending = select(args);}});
    class View {
        $t(k){return k}
        checkUsbDevice(){}
        getMtpDevice(){}
""" + ui[259774:264343] + ui[511368:511497] + r"""
    }
    new View().startConnect(card, 'sample');
    return pending;
}
function select(args) {
    const a = {getUsbIdByBleId(){}}, _ = fake({get_adb_devices_list:()=>[],get_connect_state(){}});
    const o = helper, i = {CONNECT_STATE:state,CONNECT_SOURCE:state}, u = {ErrorX:class{}};
    const r = singleton({connectDevice: () => output('nearby-request')});
    class Selector {
""" + app[8440:11497] + r"""
    }
    return new Selector().connectDevice(args);
}
// Isolate the display decision after entering nearby connection mode.
function prompt(e) {
    const r = {ConnectionModal:Modal}, ne = {deviceType:phone.deviceType}, t = false;
    let $;
    return """ + app[178734:178949] + r""";
}
async function main() {
    const rows = {};
    for (const [name, login, online, devices] of [
        ['guest-online',false,true,[phone]], ['guest-offline',false,false,[phone]],
        ['signed-no-card',true,true,[]], ['signed-offline',true,false,[phone]],
        ['signed-card',true,true,[phone]], ['signed-card-error',true,true,[{...phone,failReasons:['sample']}]]
    ]) {
        const model = cards(login, online, devices);
        output(model.connectEntryStatus);
        output(model.deviceList.length);
        if (model.connectEntryStatus === 'ConnectEntryLogin') manual(online);
        if (model.connectEntryStatus === 'ConnectEntryScan') {
            render(""" + ui[450461:450623] + r""", {}, tag => {if(tag !== 'div') output(tag)});
        }
        if (model.deviceList.length) await clickCard(model.deviceList[0]);
        rows[name] = log.splice(0);
    }
    render(""" + ui[398512:399641] + r""", {isMac:true}, (tag, props) => {
        if (tag === 'VTabPane') output(props.attrs.value);
    });
    rows.tabs = log.splice(0);
    await Modal.showMultiConnectModal({type:'deviceScan'});
    await Modal.showDeciveScanModal({});
    Modal.showPhoneScanModal({});
    rows.oldScan = log.splice(0);
    for (const value of [undefined, 0, 1]) await prompt({forwardData:{connect_status:value}});
    rows.nearbyStatus = log.splice(0);
    for (const [name, signed, target] of [
        ['finderGuest',false,'default'], ['finderGone',false,'sample'],
        ['finderCard',true,'sample']
    ]) {
        await finder(cards(signed,true,[{...phone,isSupportFree:true}]),target);
        rows[name] = log.splice(0);
    }
    console.log(JSON.stringify(rows));
}
main();
"""


def check():
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node.js 22.13+ required')
    result = subprocess.run([node, '--permission', '--disallow-code-generation-from-strings', '-'],
                            input=_program(), timeout=10, env={}, text=True, capture_output=True)
    require(result.returncode == 0, 'isolated UI functions')
    rows = json.loads(result.stdout)
    require(rows == {
        'guest-online': ['ConnectEntryLogin', 0, 'qrcode'],
        'guest-offline': ['ConnectEntryLogin', 0, 'usb'],
        'signed-no-card': ['ConnectEntryScan', 0, 'QRCode2'],
        'signed-offline': ['ConnectEntryNoNet', 0],
        'signed-card': ['ConnectEntryDevices', 1, 'nearby-request'],
        'signed-card-error': ['ConnectEntryDevices', 1, 'usb'],
        'tabs': ['qrcode', 'usb'],
        'oldScan': ['qrcode', 'qrcode', 'qrcode'],
        'nearbyStatus': ['connecting', 'connecting', 'phoneConsent'],
        'finderGuest': [0, 'EVOKE_LOGIN'],
        'finderGone': [0, 'qrcode'],
        'finderCard': [1, 'uploadTask'],
    }, '7.2.1 navigation matrix')
    return rows


if __name__ == '__main__':
    print(json.dumps(check(), indent=2))
