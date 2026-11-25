# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Run the production Photos creation callback on a PhotoKit-style queue.

Compile with the host's Swift 6/MainActor defaults. Substitute only PhotoKit's
library and asset classes so this test never requests access to or writes to a
personal library. Preserve the Objective-C change-block signature responsible
for the original runtime isolation trap.
"""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'macOS Swift host required')
class PhotosImportQueueTests(unittest.TestCase):
    def test_production_creation_callback_runs_on_photokit_queue(self):
        with tempfile.TemporaryDirectory(prefix='androp-photos-queue-') as folder:
            stage = Path(folder)
            source = (ROOT / 'Sources/PhotosImporter.swift').read_text()
            library = 'PHPhotoLibrary.shared()'
            self.assertEqual(source.count(library), 1)
            source = source.replace(library, 'PhotosImportQueueProbe()')
            source = source.replace('PHAssetCreationRequest', 'PhotosImportAssetProbe')
            importer = stage / 'PhotosImporter.swift'
            importer.write_text(source)
            fixture = ROOT / 'tests/fixtures/PhotosImportQueueProbe'
            compiled = subprocess.run([
                'xcrun', 'clang', '-fobjc-arc', '-fmodules',
                '-fmodules-cache-path=' + str(stage / 'module-cache'), '-c',
                str(fixture.with_suffix('.m')), '-o', str(stage / 'probe.o'),
            ], capture_output=True, text=True, timeout=90)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            executable = stage / 'PhotosImportQueueTests'
            compiled = subprocess.run([
                'xcrun', 'swiftc', '-swift-version', '6', '-default-isolation', 'MainActor',
                '-parse-as-library', '-module-cache-path', str(stage / 'module-cache'),
                '-import-objc-header', str(fixture.with_suffix('.h')),
                str(ROOT / 'Sources/Localization.swift'), str(importer),
                str(ROOT / 'tests/ui/PhotosImportQueueTests.swift'),
                str(stage / 'probe.o'), '-o', str(executable),
            ], capture_output=True, text=True, timeout=120)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            executed = subprocess.run([str(executable)], capture_output=True, text=True, timeout=30)
            self.assertEqual(executed.returncode, 0, executed.stdout + executed.stderr)
            for count in [1, 200, 360, 368]:
                self.assertIn(f'PhotoKit queue boundary passed: {count} items', executed.stdout)


if __name__ == '__main__':
    unittest.main()
