"""Exercise transparent share requests without launching the receiving app."""
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'macOS Swift host required')
class ShareExtensionTests(unittest.TestCase):
    def test_success_and_failure_without_intermediate_ui(self):
        with tempfile.TemporaryDirectory(prefix='androp-share-view-test-') as temp:
            stage = Path(temp)
            contents = stage / 'Test.app/Contents/PlugIns/ShareViewTests.appex/Contents'
            executable = contents / 'MacOS/ShareViewTests'
            executable.parent.mkdir(parents=True)
            (contents / 'Info.plist').write_bytes(plistlib.dumps({
                'CFBundleExecutable': executable.name,
                'CFBundleIdentifier': 'org.androp.tests.share-view',
                'CFBundlePackageType': 'APPL', 'LSUIElement': True,
            }))
            source = (ROOT / 'Sources/ShareViewController.swift').read_text()
            source = source.replace('SharedFileStaging.loadFile(from: provider)',
                                    'SharedFileStaging.loadFile(from: provider, cacheDirectory: cache)')
            report = '_ = try? await NSWorkspace.shared.open([url], withApplicationAt: app, configuration: configuration)'
            self.assertEqual(source.count(report), 1)
            source = source.replace(report, 'precondition(!configuration.activates); reports.append(url)')
            source += r'''
var reports: [URL] = []
nonisolated let cache = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
nonisolated final class TestContext: NSExtensionContext {
    var items: [NSExtensionItem] = []
    var failures: [Error] = []
    var completions = 0
    override var inputItems: [Any] { items }
    override func cancelRequest(withError error: Error) {
        failures.append(error)
        precondition((try? FileManager.default.contentsOfDirectory(atPath: cache.path)) == [])
    }
    override func completeRequest(returningItems items: [Any]?, completionHandler: (@Sendable (Bool) -> Void)? = nil) {
        completions += 1
        precondition((try? FileManager.default.contentsOfDirectory(atPath: cache.path).count) == 1)
        completionHandler?(true) // Simulate expiration instead of opening anDrop.
    }
}
extension ShareViewController {
    func exercise(_ providers: [NSItemProvider], success: Bool) async {
        let context = TestContext()
        let item = NSExtensionItem()
        item.attachments = providers
        context.items = [item]
        loadViewIfNeeded()
        await share(context)
        precondition(view.subviews.isEmpty && view.alphaValue == 0)
        precondition(preferredContentSize == NSSize(width: 1, height: 1))
        precondition(context.completions == (success ? 1 : 0))
        precondition(context.failures.count == (success ? 0 : 1))
        if let error = context.failures.first {
            precondition((error as NSError).userInfo[NSLocalizedDescriptionKey] != nil)
        }
    }
}
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
try FileManager.default.createDirectory(at: cache, withIntermediateDirectories: true)
let file = cache.deletingLastPathComponent().appendingPathComponent("test.txt")
try Data("example".utf8).write(to: file)
await ShareViewController().exercise([], success: false)
precondition(reports.map(\.absoluteString) == ["androp://share-failed/empty"])
await ShareViewController().exercise([NSItemProvider(object: file as NSURL), NSItemProvider(object: "text" as NSString)], success: false)
await ShareViewController().exercise([NSItemProvider(object: file as NSURL)], success: true)
precondition((try? FileManager.default.contentsOfDirectory(atPath: cache.path)) == [])
precondition(FileManager.default.fileExists(atPath: file.path))
precondition(reports.map(\.absoluteString) == ["androp://share-failed/empty", "androp://share-failed/read"])
print("Share handoff passed")
'''
            main = stage / 'main.swift'
            main.write_text(source)
            built = subprocess.run(['swiftc', '-swift-version', '6', '-default-isolation', 'MainActor',
                                    str(ROOT / 'Sources/Localization.swift'), str(ROOT / 'Sources/FileAccess.swift'),
                                    str(ROOT / 'Sources/SharedFileStaging.swift'), str(main),
                                    '-o', str(executable)], capture_output=True, text=True, timeout=120)
            self.assertEqual(built.returncode, 0, built.stderr)
            rendered = subprocess.run([str(executable), str(stage / 'cache')],
                                      capture_output=True, text=True, timeout=30)
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            self.assertIn('handoff passed', rendered.stdout)
