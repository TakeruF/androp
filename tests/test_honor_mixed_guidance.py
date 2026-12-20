# SPDX-License-Identifier: GPL-3.0-only
"""Run the beta picker's Swift hint with two in-memory HONOR phones."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from . import test_honor_share_selection as selection
else:
    import test_honor_share_selection as selection


@unittest.skipUnless(shutil.which('swiftc'), 'Swift host required')
class HonorMixedGuidance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Compile the production getter, returning both translations without
        # loading AppKit, preferences, or a notification center.
        source = (Path(__file__).resolve().parents[1] / 'Sources/main.swift').read_text()
        start = source.index('    var lanDiscoveryHint: String? {')
        getter = source[start:source.index('\n    }', start) + 6]
        start = source.index('    static var message: String {', source.index('private struct VivoPortWarning:'))
        warning_message = source[start:source.index('\n', start)]
        stage = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='androp-hint-')))
        main = stage / 'main.swift'
        main.write_text(r'''
func L(_ en: String, _ zh: String) -> String { en + "\n" + zh }
struct VivoPortWarning {
''' + warning_message + '''
}
struct Picker {
    let lanSignals: Set<String>
    let peers: [String]
    let outgoing: [String]
''' + getter + '''
}
let args = CommandLine.arguments.dropFirst()
let picker = Picker(lanSignals: Set(args.dropFirst(2)), peers: args.first == "1" ? ["recipient"] : [],
                    outgoing: args.dropFirst().first == "1" ? ["transfer"] : [])
print(picker.lanDiscoveryHint ?? "")
''')
        cls.program = stage / 'Hint'
        subprocess.run(['swiftc', '-D', 'VENDOR_BETA', '-module-cache-path', stage / 'modules',
                        main, '-o', cls.program], check=True, timeout=90)

    def hint(self, *signals, peer=False, outgoing=False):
        return subprocess.check_output([self.program, str(int(peer)), str(int(outgoing)), *signals],
                                       text=True, timeout=5).strip()

    def test_other_phone_replies_while_sender_is_still_searching(self):
        phones = selection.HonorShareSelection()
        self.addCleanup(lambda: self.assertTrue(phones.doCleanups()))
        phones.setUp()
        phones.receive(selection.TARGET, phones.token(), searching=True)
        searching = self.hint(*phones.p.labels)
        self.assertIn('close its send screen', searching)
        self.assertIn('请退出发送页面', searching)
        phones.receive(selection.NEIGHBOR, phones.token(), wlan=1)
        for rechecked in (False, True):
            if rechecked:
                phones.p.advance(1)
                phones.receive(selection.NEIGHBOR, phones.token(), wlan=1)
            with self.subTest(rechecked=rechecked):
                expected = {'honor', 'honor_searching'}
                if rechecked:
                    expected.add('honor_rechecked')
                self.assertEqual(set(phones.p.labels), expected)
                self.assertFalse(phones.p.rows)
                self.assertEqual(self.hint(*phones.p.labels), searching)
        phones.p.advance(5)
        phones.receive(selection.TARGET, phones.token())
        self.assertEqual(set(phones.p.labels), {'honor', 'honor_rechecked'})
        self.assertIn('responded again', self.hint(*phones.p.labels))

    def test_vivo_port_busy_message(self):
        expected = 'vivo Share · Port in use\nvivo 互传 · 端口被占用'
        self.assertEqual(self.hint('vivo_port_busy'), expected)
        self.assertEqual(self.hint('vivo_port_busy', 'honor_searching', peer=True), expected)
        self.assertEqual(self.hint('vivo_port_busy', outgoing=True), '')

    def test_visibility_recipients_and_other_hints(self):
        mixed = ['honor', 'honor_rechecked', 'honor_searching']
        self.assertEqual(self.hint(*mixed, peer=True), '')
        self.assertEqual(self.hint(*mixed, outgoing=True), '')
        self.assertEqual(self.hint(*mixed, 'honor_limited'), self.hint('honor', 'honor_limited'))
        self.assertIn('limit visibility', self.hint(*mixed, 'honor_limited'))
        self.assertIn('Waiting for a compatible receiver', self.hint('honor'))
        self.assertIn('vivo PC sharing', self.hint('vivo'))
        self.assertIn('vivo Office Kit', self.hint('vivo_suite'))
        self.assertIn('Huawei Share', self.hint('huawei_onehop'))


if __name__ == '__main__':
    unittest.main()
