# SPDX-License-Identifier: GPL-3.0-only
"""Discovery during Photos import, using the beta host and in-memory listeners."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / 'scripts/research'
sys.path[:0] = [str(ROOT / 'Sources'), str(ROOT / 'tests')]
import engine
import honor_native
from honor_contact import HonorContact
import native_discovery
import vivo_native
from test_honor_native import query
from test_vivo_native import LINK, QUERY, SOURCE


# Compile AppModel without the app entry point. No preferences, status item,
# notifications, history, radio, Photos library or engine process on this host.
HOST = r'''
struct EmptyDefaults {
    func volatileDomain(forName: String) -> [String: Any] { [:] }
    func setVolatileDomain(_ domain: [String: Any], forName: String) {}
    func bool(forKey: String) -> Bool { false }
    func object(forKey: String) -> Any? { nil }
    func string(forKey: String) -> String? { nil }
    func stringArray(forKey: String) -> [String]? { nil }
    func dictionary(forKey: String) -> [String: Any]? { nil }
    func data(forKey: String) -> Data? { nil }
    func set(_ value: Any?, forKey: String) {}
    func removeObject(forKey: String) {}
}
extension AppModel {
    func checkImport() async throws {
        let fixture = try JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()) as! [String: Any]
        func feed(_ key: String) {
            for event in fixture[key] as! [[String: Any]] {
                consume(try! JSONSerialization.data(withJSONObject: event) + Data([10]))
            }
        }
        receiving = true
        engineReady = true
        destinationReady = true
        autoImportToPhotos = true
        notificationsAllowed = true
        testMenu.addItem(withTitle: "Logs", action: #selector(recentLogs), keyEquivalent: "")
        let path = CommandLine.arguments[1]
        var calls = 0
        photosImportDependencies = .init(authorize: { .authorized }, create: { [self] _ in
            calls += 1
            precondition(busy && !mayAnswerDiscovery && commands.isEmpty)
            if calls == 1 { feed("during") }
            if fixture["disable"] as? Bool == true { trustedOnly = true }
            precondition(testMenu.items.count == 1 && banners.isEmpty && commands.isEmpty)
        }, status: { .authorized })
        for id in ["first", "second"] {
            updateTransfer(["id": id, "direction": "receive", "state": "complete", "files": [["path": path]]])
        }
        await photosImportTask?.value
        precondition(calls == 2 && !busy && transfers.allSatisfy { $0.photosImport?.phase == .finished })
        if commands.count == 1, commands[0]["command"] as? String == "refresh_discovery_requests" {
            feed("reply")
        }
        if fixture["normal"] as? Bool == true { feed("during") }
        let oldVivo = vivoRequests, oldHonor = honorRequests
        if fixture["after"] != nil {
            precondition(banners.isEmpty)
            if fixture["menuOpen"] != nil {
                menuTracking = true
                feed("menuOpen")
                menuTracking = false
            }
            feed("after")
            // A removed row must not authorize the remaining phone.
            for (id, ip) in oldVivo where vivoRequests[id] == nil { allowVivoDiscovery(id: id, address: ip) }
            for (id, ip) in oldHonor where honorRequests[id] == nil { allowHonorDiscovery(id: id, address: ip) }
        }
        var result: [String: Any] = ["vivo": vivoRequests.count, "honor": honorRequests.count,
            "rows": testMenu.items.compactMap { $0.representedObject as? String }.count,
            "banners": banners.count, "commands": commands]
        if fixture["after"] != nil {
            result["categories"] = banners.map { $0.content.categoryIdentifier }
            result["current"] = banners.first.map { isCurrentDiscoveryBanner($0.identifier) } ?? false
        }
        if let (vid, vip) = vivoRequests.first, let (hid, hip) = honorRequests.first {
            commands.removeAll()
            for _ in 0..<2 {
                allowVivoDiscovery(id: vid, address: vip)
                allowHonorDiscovery(id: hid, address: hip)
            }
            precondition(commands.compactMap { $0["command"] as? String } == ["vivo_accept", "honor_accept"])
            precondition(commands[0]["id"] as? String == vid && commands[1]["id"] as? String == hid)
            precondition(vivoRequests.isEmpty && honorRequests.isEmpty && receiveOffers.isEmpty)
        }
        print(String(decoding: try JSONSerialization.data(withJSONObject: result), as: UTF8.self))
    }
}
try await AppModel().checkImport()
'''


def compile_host(stage):
    sources = ROOT / 'Sources'
    main, marker, _ = (sources / 'main.swift').read_text().partition('#if VENDOR_BETA\nif CommandLine.arguments.dropFirst()')
    if not marker:
        raise AssertionError('Review app startup isolation')
    main = main.replace('FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]',
                        'URL(fileURLWithPath: CommandLine.arguments[1]).deletingLastPathComponent()')
    main = main.replace('FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0].path', '""')
    main = main.replace('if let menu = item?.menu { updateDiscoveryRows(in: menu) }', 'updateDiscoveryRows(in: testMenu)')
    main = main.replace('UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [id])', '()')
    for signature, body in [
        ('private var otherReceiverRunning:', 'false'),
        ('private func sendNotification(', ''),
        ('private static func removeDiscoveryBanner(', ''),
        ('func command(_ value:', 'commands.append(value); return true'),
    ]:
        start = main.index('{', main.index(signature)) + 1
        main = main[:start] + ' ' + body + main[main.index('\n    }', start):]
    start = main.index('        UNUserNotificationCenter.current().add(Self.discoveryBanner')
    main = main[:start] + '''        banners.append(Self.discoveryBanner(id: id))
    }
    var banners = [UNNotificationRequest]()
    let testMenu = NSMenu()
    var commands = [[String: Any]]()
''' + main[main.index('\n    }', start) + 6:]
    for name in ['main', 'AppUpdates', 'Localization', 'TransferTrial']:
        source = main + HOST if name == 'main' else (sources / (name + '.swift')).read_text()
        source = source.replace('UserDefaults.standard', 'EmptyDefaults()')
        source = source.replace('DiagnosticHost.current', 'DiagnosticHost(macModel: nil, macOS: "test", appVersion: nil, build: nil)')
        (stage / (name + '.swift')).write_text(source)
    modules = ['FileAccess', 'FileIcons', 'FinderReveal', 'PhotosImporter', 'Peer', 'ReceiveAccessPolicy',
               'TransferProgress', 'Diagnostics', 'DiagnosticTrace', 'BrandLogos', 'HuaweiLANDiscovery',
               'AdvertisementRotation', 'RadioTrialBeacon']
    program = stage / 'CandidateRecovery'
    subprocess.run([
        'swiftc', '-j', '4', '-swift-version', '6', '-default-isolation', 'MainActor',
        '-module-cache-path', stage / 'module-cache', '-D', 'APP_STORE', '-D', 'VENDOR_BETA',
        '-D', 'CONNECT_LAB', '-D', 'HONOR_DISCOVERY', '-D', 'HONOR_LINK',
        *(sources / (name + '.swift') for name in modules), *stage.glob('*.swift'),
        LAB / 'connect-lab/Session.swift', LAB / 'connect-lab/ConnectLab.swift',
        LAB / 'apple-radio/HonorLink.swift', LAB / 'virtual-union/AppleAdvertising.swift',
        LAB / 'apple-radio/Radio.swift', '-o', program,
    ], check=True, timeout=180)
    return program


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'macOS Swift host required')
class CandidateRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stage = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='androp-candidates-')))
        cls.program = compile_host(stage)
        cls.photo = stage / 'synthetic.jpg'
        cls.photo.write_bytes(b'fixture')

    def setUp(self):
        self.events = []
        def emit(event, **fields):
            if event != 'diagnostic':
                self.events.append(dict(event=event, **fields))

        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.enterContext(patch.object(engine, 'emit', emit))
        with patch.object(engine, 'Keys', object), patch.object(Path, 'home', lambda: ROOT):
            self.app = engine.Engine()
        self.app._observe_enabled = True
        discovery = self.app.native_discovery = native_discovery.NativeDiscovery(self.app, emit)
        self.honor = discovery._honor_contact = HonorContact(emit, lambda: True)
        self.vivo = self.app.vivo
        self.vivo.sync(enabled=True)
        self.vivo._udp = self.sock = Mock()
        self.clock = Mock()
        self.clock.monotonic.return_value = 100
        for mod in [engine, native_discovery, honor_native, vivo_native]:
            self.enterContext(patch.object(mod, 'time', self.clock))
        self.vivo._observe(QUERY, SOURCE, LINK, [LINK])
        self.honor.responder.observe(query(flags=b'\0'), (SOURCE[0], 49444), LINK, [LINK], self.sock)
        self.assertEqual([e['event'] for e in self.events], ['vivo_candidates', 'honor_candidates'])

    def run_host(self, *, followup=None, **options):
        during, self.events = self.events, []
        refresh = dict(command='refresh_discovery_requests')
        asyncio.run(self.app.command(refresh))
        reply = self.events
        if followup:
            self.events = []
            followup()
            options['after'] = self.events
        self.sock.sendto.assert_not_called()
        self.assertFalse(self.app.busy or self.app.decisions)
        result = subprocess.run([self.program, self.photo], input=json.dumps(dict(during=during, reply=reply, **options)),
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_only_one_snapshot_during_two_imports(self):
        original = self.events
        self.clock.monotonic.return_value += 14
        self.assertEqual(self.run_host(), dict(vivo=1, honor=1, rows=2, banners=0,
                                              commands=[dict(command='refresh_discovery_requests')]))
        self.assertEqual(self.events, [dict(e, refresh=True) for e in original])

    def test_expired_even_before_the_next_listener_poll(self):
        self.clock.monotonic.return_value += 15
        self.assertEqual(self.run_host()['rows'], 0)
        self.assertFalse(self.events)

    def test_withdrawn_while_importing(self):
        self.vivo.sync(enabled=False)
        self.honor.stop()
        self.assertEqual(self.run_host()['rows'], 0)
        self.assertFalse(self.events)

    def test_already_consumed_selections_stay_consumed(self):
        vid, hid = (e['candidates'][0]['id'] for e in self.events)
        with patch.object(self.vivo, '_open', AsyncMock(return_value='stopped')):
            asyncio.run(self.vivo.accept(vid, allow_offer=True))
        self.sock.sendto.side_effect = lambda packet, addr: len(packet)
        with patch.object(honor_native, 'wifi_channel', return_value=None), \
             patch.object(honor_native, 'interfaces', return_value=[LINK]):
            self.assertTrue(asyncio.run(self.honor.responder.accept(hid)))
        self.sock.sendto.assert_called_once()
        self.sock.reset_mock()
        self.assertEqual(self.run_host()['rows'], 0)
        self.assertFalse(self.events)

    def test_in_progress_selection_is_not_offered_again(self):
        self.vivo._opening = self.honor.job = object()
        self.assertEqual(self.run_host()['rows'], 0)
        self.assertFalse(self.events)

    def test_host_rechecks_access_after_import(self):
        self.assertEqual(self.run_host(disable=True), dict(vivo=0, honor=0, rows=0, banners=0, commands=[]))

    def test_ordinary_arrival_still_announces_once(self):
        self.app.trusted_only = True  # suppress the refresh, then deliver a normal snapshot
        result = self.run_host(normal=True)
        self.assertEqual((result['rows'], result['banners']), (2, 1))
        self.assertFalse(self.events)

    def check_new_arrival(self, restored, arrival):
        if restored == 'vivo':
            self.honor.responder.discard_pending()
        else:
            self.vivo._clear()
        self.clock.monotonic.return_value = 113

        def followup():
            self.clock.monotonic.return_value = 114
            other = '192.168.88.33'
            if arrival == 'vivo':
                self.vivo._observe(QUERY, (other, SOURCE[1]), LINK, [LINK])
            else:
                self.honor.responder.observe(query(flags=b'\0'), (other, 49444), LINK, [LINK], self.sock)
            self.clock.monotonic.return_value = 115
            self.vivo._expire()
            self.honor.responder._expire()

        result = self.run_host(followup=followup)
        self.assertEqual(result['commands'], [dict(command='refresh_discovery_requests')])
        self.assertEqual((result['rows'], result[arrival]), (1, 1))
        self.assertEqual((result['categories'], result['current']), ([arrival + '-discovery'], True))

    def test_new_honor_banner_survives_restored_vivo_expiry(self):
        self.check_new_arrival('vivo', 'honor')

    def test_new_vivo_after_silent_vivo_recovery(self):
        self.check_new_arrival('vivo', 'vivo')

    def test_new_honor_after_silent_honor_recovery(self):
        self.check_new_arrival('honor', 'honor')

    def test_replayed_and_expiring_restored_rows_stay_quiet(self):
        self.clock.monotonic.return_value = 105
        self.vivo._observe(QUERY, ('192.168.88.33', SOURCE[1]), LINK, [LINK])

        def followup():
            asyncio.run(self.app.command(dict(command='refresh_discovery_requests')))
            self.vivo._publish()
            self.honor.responder._publish()
            self.clock.monotonic.return_value = 115
            self.vivo._expire()
            self.honor.responder._expire()

        result = self.run_host(followup=followup)
        self.assertEqual((result['rows'], result['vivo'], result['banners']), (1, 1, 0))

    def test_first_arrival_seen_in_menu_suppresses_later_group_alerts(self):
        first = self.events[0]['candidates']
        second = first + [dict(id='b' * 32, address='192.168.88.33')]
        third = second + [dict(id='c' * 32, address='192.168.88.34')]
        result = self.run_host(menuOpen=[dict(event='vivo_candidates', candidates=second)],
                               after=[dict(event='vivo_candidates', candidates=third)])
        self.assertEqual((result['vivo'], result['banners']), (3, 0))


if __name__ == '__main__':
    unittest.main()
