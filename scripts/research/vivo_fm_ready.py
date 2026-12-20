# SPDX-License-Identifier: GPL-3.0-only
"""Static UI checks for the pinned PC Suite 7.2.1 archive. Never run its JS."""
import hashlib
import json
from pathlib import Path
import re
import struct


ARCHIVE = Path('/Applications/pcsuite.app/Contents/Resources/app.asar')
SHA256 = '7dc3666b2af657bb2b30e2b81f77336c4ebc77f5940d10e16dd28fca740f45f8'


def require(ok, label):
    if not ok:
        raise ValueError('Evidence mismatch: ' + label)


def read_ui():
    with ARCHIVE.open('rb') as stream:
        require(hashlib.file_digest(stream, 'sha256').hexdigest() == SHA256, '7.2.1 archive')
        stream.seek(0)
        _, header, _, size = struct.unpack('<4I', stream.read(16))
        require(0 < size < header < 16 << 20, 'header')
        items = json.loads(stream.read(size))['files']['dist']['files']['electron']['files']
        scripts = {}
        for name in ('136', 'renderer', 'app-connection', 'app-modules'):
            entry = items[name + '.js']
            stream.seek(8 + header + int(entry['offset']))
            data = stream.read(entry['size'])
            require(len(data) == entry['size'], 'script length')
            scripts[name] = data.decode('utf-8')
        return scripts


def check(scripts):
    # UTF-8 decoded character positions. Report only positions on mismatch.
    def at(name, *points):
        for pos, marker in points:
            require(scripts[name].startswith(marker, pos), f'{name} @ {pos}')

    at('app-connection', (36531, 'fileManageAuth='), (36553, 'hasStoryPermission||!1'),
       (40575, 'connect_device2('), (49137, 'yield this.checkBaseInfo('),
       (51456, 'connectToWebSocketServer('), (1043314, 'onopen=function'),
       (1043377, '!==t.ws)return'), (1043511, 'getProcessIsEnd('), (1043674, 'return'),
       (1043752, 'isNearConnected=!0'), (1043796, 'connectState='), (1043811, 'CONNECT_STATE.SUCCESS'))
    # Device detail -> FmAndAuth -> KeepAlive dynamic child (index or IsAuth).
    at('136', (74903, 'isShowFileManager?'), (94562, 'FmAndAuth'), (94581, 'currentDevice:e.deviceInfo'),
       (484891, 'connectState==='), (484911, 'connectState.SUCCESS'), (484968, 'isConnected&&('),
       (484998, 'isNearConnected||'), (485031, 'isCloudConnected&&'), (485065, 'cloudConnectAuth'),
       (481803, 'i(10729)'), (507713, 'FmAndAuth:O.default'), (30799, 'i(11734)'), (30810, 'i(7958)'),
       (518400, 'i(7959)'), (99664, 'KeepAlive'), (99683, 'view,'), (99712, 'currentDevice:'),
       (519082, 'fileManageAuth)?"index":"IsAuth"'), (518699, 'i(10730)'), (31076, 'i(7960)'),
       (519316, 'i(7961)'), (518729, 'i(8043)'), (621446, 'i(7741)'), (471880, 'i(7742)'))
    at('136', (472337, 'activated()'), (472403, 'getAuth()'), (718666, 'click:e.refresh'),
       (472445, 'refresh()'), (472460, 'getAuth()'), (472674, 'if(!t)return'),
       (472704, 'isNearConnected?'), (472722, 'fileManageCheckAuthority'),
       (473025, '!!e.auth'), (473043, 'fileManageAuth='), (473070, 'setCurrentShowDevice('),
       (473122, '||this.handleFaild()'), (473145, 'catch('), (473241, 'handleFaild()'))
    ui = scripts['136']
    for method, positions in [('setFmReady', [525773, 526360]),
                              ('getPhoneDataAndReset', [523481, 525209, 525698])]:
        require([m.start() for m in re.finditer(r'\b' + method + r'\(', ui)] == positions, method)
    at('136', (523308, 'activated()'), (523361, 'isDeactivated=!1'), (523614, 'deactivated()'),
       (523693, 'resetFmReady()'), (527322, 'fileManagerReady=!1'),
       (546469, 'Watch("currentDevice.mobileDeviceId"'), (546532, 'deviceIdChanged'),
       (521979, 'deviceIdChanged('), (522005, 'isDeactivated||'), (522021, '!==t&&'),
       (522032, 'deviceChange()'), (525150, 'deviceChange()'), (525723, 'connectChangedHandler('),
       (525764, '!1)'), (525791, 'initFmModule('), (525829, 'updatePhoneData('),
       (525870, 'updateHomeData('), (525998, 'getDefaultUploadPath('))
    # Both the URL call and the && group close before the comma and emit.
    at('136', (526391, 'getMobileDevice('), (526607, 'e&&('), (526620, 'fileManagerReady=!0'),
       (526645, 'updateBaseUrl('), (526700, ')),H.default.$emit('), (526721, 'FM_READY+'),
       (526735, 'currentDevice.mobileDeviceId'), (526770, 'updateMobileDeviceId('),
       (527028, 'ENTER_FM'), (539738, 'deviceConnectStateChange('), (539901, 'refresh()'),
       (521848, 'needTaskStart&&'), (521881, 'dataLoadedTime&&'), (521915, 'homeDataLoadedTime&&'),
       (521960, 'fmLoadedHandle('))
    at('app-modules', (823385, 'connectChangedHandler='), (823579, 'if(!i)return'),
       (823804, 'isNearConnected?'), (823822, 'ip&&'), (823828, 'port&&'))
    at('renderer', (14562755, 'OPEN_FILE_MANAGER,this.openFilemanger'),
       (14562995, 'DEVICE_CONNECT_STATE_CHANGE,this.fmDeviceConnectHandler'),
       (14577068, 'fileManagerReady)'), (14577107, 'FM_UPLOAD_FILES'), (14577136, '$once('),
       (14577144, 'FM_READY+'), (14577155, 'mobileDeviceId'), (14577196, 'FM_UPLOAD_FILES'),
       (14577227, 'handleConnectRouteChange('), (14578047, 'connectChangedHandler('),
       (19836499, 'getMobileDevice('), (19836535, 'if(!b||!b.device)return'),
       (19836269, 'l(4860)'), (19837690, 'getDeviceInfo()'), (19837728, 'mobileDeviceId'),
       (19837750, 'uploadWhenPcRightClickShare('), (19837802, 'mobileDeviceId:n'))
    at('136', (482305, 'i(4860)'), (485778, 'currentShowPad'), (485798, 'currentShowPhone'),
       (485829, 'setDeviceInfo('), (282185, '4860:function'), (282320, 'setDeviceInfo='),
       (282345, 'getDeviceInfo='))


if __name__ == '__main__':
    check(read_ui())
    print('PC Suite 7.2.1 static UI: permission view, activation and device change verified')
    print('FM_READY outside lookup guard, before initFmModule in this reset. No transfer tested.')
