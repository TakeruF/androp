# SPDX-License-Identifier: GPL-3.0-only
"""Run the Swift receive offer unit tests with in-memory OS and IPC substitutes."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'macOS Swift required')
class ReceiveOfferNotificationTests(unittest.TestCase):
    def test_vendor_and_xiaomi_beta(self):
        source, marker, _ = (ROOT / 'Sources/main.swift').read_text().partition(
            '#if VENDOR_BETA\nif CommandLine.arguments.dropFirst()')
        self.assertTrue(marker)
        for old, new in [
            ('UNUserNotificationCenter.current().getNotificationSettings', 'testReadNotificationSettings'),
            ('UNUserNotificationCenter.current().add(request)', 'testAddNotification(request)'),
            ('                self?.presentXiaomiReceiveNotification',
             '                defer { testFinishedSettings += 1 }\n                self?.presentXiaomiReceiveNotification'),
            ('                if let offerID {', '                if let offerID {\n'
             '                    defer { testFinishedPosts += 1 }'),
        ]:
            self.assertEqual(source.count(old), 1)
            source = source.replace(old, new)
        for method, substitute in [
            ('@objc func showWindow()', '@objc func showWindow() { testOpenedWindows += 1 }'),
            ('func configureEngine()', 'func configureEngine() {}'),
            ('func command(_ value: [String: Any]) -> Bool', '''func command(_ value: [String: Any]) -> Bool {
        if value["command"] as? String == "decision", let id = value["id"] as? String,
           let accept = value["accept"] as? Bool { testDecisions.append((id, accept)) }
        return true
    }'''),
        ]:
            start = source.index('    ' + method + ' {')
            end = source.index('\n    }', start) + len('\n    }')
            source = source[:start] + '    ' + substitute + source[end:]
        for kind in ('PendingNotificationRequests', 'DeliveredNotifications'):
            for center in ('UNUserNotificationCenter.current()', 'center'):
                source = source.replace(f'{center}.remove{kind}(withIdentifiers: ',
                                        f'testRemove{kind}(')
        for method in ('removeOfferNotification', 'removeDiscoveryBanner'):
            start = source.index(f'    private static func {method}')
            end = source.index('\n    }', start)
            source = source[:start] + source[start:end].replace(
                '        let center = UNUserNotificationCenter.current()\n', '') + source[end:]
        source = source.replace('UserDefaults.standard', 'testPreferences')
        source = source.replace(
            'FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]',
            'URL(fileURLWithPath: CommandLine.arguments[1])')
        tests = (ROOT / 'tests/ui/ReceiveOfferNotificationTests.swift').read_text()
        sources = ['AppUpdates', 'FileAccess', 'FileIcons', 'FinderReveal', 'PhotosImporter', 'Localization',
                   'Peer', 'ReceiveAccessPolicy', 'TransferProgress', 'Diagnostics', 'DiagnosticTrace',
                   'BrandLogos', 'HuaweiLANDiscovery', 'TransferTrial', 'AdvertisementRotation', 'RadioTrialBeacon']
        research = ['connect-lab/Session', 'connect-lab/ConnectLab', 'apple-radio/Radio',
                    'apple-radio/HonorLink', 'virtual-union/AppleAdvertising']
        sdk = ['-sdk', os.environ['SDKROOT']] if os.environ.get('SDKROOT') else []
        with tempfile.TemporaryDirectory(prefix='androp-receive-notification-tests-') as directory:
            stage = Path(directory)
            host = stage / 'main.swift'
            host.write_text(source + '\n' + tests)
            for defines, extra in [
                (['XIAOMI_BETA'], []),
                (['VENDOR_BETA', 'CONNECT_LAB', 'HONOR_DISCOVERY', 'HONOR_LINK'], research),
            ]:
                with self.subTest(build=defines[0]):
                    program = stage / defines[0]
                    compiled = subprocess.run([
                        'swiftc', *sdk, '-whole-module-optimization', '-swift-version', '6',
                        '-default-isolation', 'MainActor',
                        '-module-cache-path', stage / 'module-cache', '-D', 'APP_STORE',
                        *(arg for name in defines for arg in ('-D', name)), host,
                        *(ROOT / 'Sources' / (name + '.swift') for name in sources),
                        *(ROOT / 'scripts/research' / (name + '.swift') for name in extra), '-o', program,
                    ], capture_output=True, text=True, timeout=150)
                    self.assertEqual(compiled.returncode, 0, compiled.stderr)
                    result = subprocess.run([program, stage], cwd=stage,
                                            capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), 'Receive offer notification tests passed')
