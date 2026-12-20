# SPDX-License-Identifier: GPL-3.0-only
"""Local-only checks. No Android process, device enumeration or radio."""
from contextlib import redirect_stdout
import hashlib
import io
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import run


class Tests(unittest.TestCase):
    def setUp(self):
        scratch = patch.object(run, 'SCRATCH', run.ROM / 'job57')
        scratch.start()
        self.addCleanup(scratch.stop)
        run.SCRATCH.mkdir(exist_ok=True)
        self.assertFalse(run.SCRATCH.is_symlink())
        tmp = tempfile.TemporaryDirectory(dir=run.SCRATCH)
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def test_no_implicit_guest(self):
        with patch.object(run, 'trial', side_effect=AssertionError), redirect_stdout(io.StringIO()):
            for args in [[], ['36', '.', 'honor-framework'], ['36', '.', 'honor-framework', '--build'],
                         ['35', '.', 'honor-framework', '--guest'],
                         ['37', '.', 'honor-framework', '--build-only', '--guest']]:
                with self.assertRaises(ValueError):
                    run.main(args)

    def test_untrusted_apk_stops_before_tools(self):
        (self.work / run.NEARBY).write_bytes(b'not an apk')
        with patch.object(run, 'command', side_effect=AssertionError), redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):
                run.main(['36', str(self.work), 'honor-framework', '--build-only'])

    def test_pinned_signer(self):
        line = b'Signer #1 certificate SHA-256 digest: ' + run.SIGNER.encode()
        run.check_signer(line + b'\r\n')
        for bad in (b'', b'other ' + line, line[:-1] + b'0', line + b'0', line + b'\n' + line,
                    line + b'\nSigner #2 certificate SHA-256 digest: invalid'):
            with self.assertRaises(ValueError):
                run.check_signer(bad)

    def test_rom_missing_and_wrong_each(self):
        src, dest = self.work / 'src', self.work / 'out'
        src.mkdir()
        # Never edit or copy a vendor file to manufacture a failing sample.
        expected = {}
        for i, member in enumerate(run.FILES):
            data = bytes([i]) * 10
            (src / ('rom-' + Path(member).name)).write_bytes(data)
            expected[member] = hashlib.sha256(data).hexdigest()
        with patch.object(run, 'FILES', expected):
            run.stage_rom(dest, src)
            for member in expected:
                path = src / ('rom-' + Path(member).name)
                original = path.read_bytes()
                path.unlink()
                with self.assertRaises(ValueError) as missing:
                    run.stage_rom(dest, src)
                self.assertEqual(str(missing.exception), Path(member).name)
                path.write_bytes(original[:-1])
                with self.assertRaises(ValueError) as wrong:
                    run.stage_rom(dest, src)
                self.assertEqual(str(wrong.exception), Path(member).name)
                path.write_bytes(original)
            run.stage_rom(dest, src)

    def test_clear_request_boundaries(self):
        frame = run.opening()
        from honor_ble import FrameStream, decode_fields
        parser = FrameStream()
        first, = parser.feed(frame)
        parser.finish()
        self.assertEqual(first.module, 0)
        self.assertEqual([tag for tag, value in decode_fields(first.data)], [1, 3, 240, 243, 5])
        truncated = FrameStream()
        truncated.feed(frame[:-1])
        with self.assertRaises(ValueError):
            truncated.finish()

    def test_isolation_stderr(self):
        # Reproduce an ip diagnostic on stderr without using ip or adb.
        code = 'import sys; sys.stderr.write("RTNETLINK answers: Network is unreachable\\n"); sys.exit(2)'
        reply = run.command([sys.executable, '-B', '-c', code], check=False, stderr=subprocess.STDOUT)
        self.assertTrue(run.unreachable(reply))
        for rc, text in ((0, reply.stdout), (-1, reply.stdout), (1, b''), (2, b'unreachable'),
                         (1, b'device offline'), (1, b'Network is unreachable\nextra'),
                         (0, b'via synthetic')):
            self.assertFalse(run.unreachable(subprocess.CompletedProcess([], rc, text)))

    def test_adb_override_stops_before_launch(self):
        for key in ('ADB_SERVER_SOCKET', 'ANDROID_ADB_SERVER_ADDRESS', 'ANDROID_ADB_SERVER_PORT',
                    'ANDROID_SERIAL', 'ADB_VENDOR_KEYS'):
            with self.subTest(key=key), patch.object(run.os, 'environ', {key: ''}), \
                    patch.object(run, 'command', side_effect=AssertionError), \
                    patch.object(subprocess, 'Popen', side_effect=AssertionError):
                with self.assertRaisesRegex(SystemExit, 'adb_environment stopped'):
                    run.trial('36', self.work, self.work / run.NEARBY)

    def test_both_loopback_ports_must_belong_to_child(self):
        listeners = b'p42\nf7\nn127.0.0.1:5628\nf9\nn[::1]:5629\n'
        with patch.object(run, 'command') as command:
            command.return_value.stdout = listeners
            run.check_listeners(42)
            for bad in (b'', listeners.split(b'f9')[0], listeners[4:],
                        listeners.replace(b'p42', b'p41'), listeners.replace(b'f9', b'p43\nf9'),
                        listeners.replace(b'[::1]', b'*'), listeners + b'p43\nn127.0.0.1:5629\n'):
                command.return_value.stdout = bad
                with self.assertRaises((SystemExit, ValueError)):
                    run.check_listeners(42)

    def test_package_list_needs_success_and_positive_control(self):
        clean = b'package:android\r\npackage:com.example.test\r\n'
        run.check_packages(subprocess.CompletedProcess([], 0, clean))
        for rc, out in ((255, b''), (255, clean), (1, clean), (-1, clean), (0, b''),
                        (0, b'package:android.other\n'), (0, clean + b'Error: synthetic\n'),
                        (0, clean + b'package:' + run.PROBE.encode()),
                        (0, clean + b'package:' + run.PACKAGE.encode())):
            with self.assertRaises(ValueError):
                run.check_packages(subprocess.CompletedProcess([], rc, out))

    @staticmethod
    def report(state, stages=run.STAGES):
        return (''.join('INSTRUMENTATION_STATUS: stage=' + k + '\nINSTRUMENTATION_STATUS_CODE: 1\n'
                        for k in stages) + 'INSTRUMENTATION_RESULT: honor=' + state
                + '\nINSTRUMENTATION_CODE: -1')

    def test_reply_is_not_authentication(self):
        for state in ('written 1', 'no_reply 0', 'missing_class 0', 'native 0',
                      'error 1', 'denied 0'):
            self.assertEqual(run.result(self.report(state)), ('receive ' + state, state == 'written 1'))
        self.assertEqual(run.result(self.report('unsolicited 1', run.STAGES[:-1])),
                         ('start unsolicited 1', False))

    def test_channel_failures_are_fixed_and_never_success(self):
        probe = (run.HERE / 'Probe.java').read_text()
        self.assertEqual(tuple(re.findall(r'stage\("([a-z_]+)"\);', probe)), run.STAGES)
        stages = ('device_lookup', 'device_create', 'device_type', 'transport_lookup',
                  'transport_proxy', 'channel_lookup', 'channel_create')
        for stage in stages:
            prefix = run.STAGES[:run.STAGES.index(stage) + 1]
            for reason in ('method_lookup', 'no_such_method', 'initializer', 'linkage',
                           'access', 'verify'):
                for flag in ('0', '1'):
                    state = f'{reason} {flag}'
                    self.assertEqual(run.result(self.report(state, prefix)), (f'{stage} {state}', False))
                    with self.assertRaises(ValueError):
                        run.result(self.report(state + ' example.Private', prefix))
            with self.assertRaises(ValueError):
                run.result(self.report('written 1', prefix))
            with self.assertRaises(ValueError):
                run.result(self.report('written 1', tuple(s for s in run.STAGES if s != stage)))

    def test_initializer_causes_are_closed(self):
        stages = run.STAGES[:run.STAGES.index('channel_create') + 1]
        reasons = {'initializer_null', 'initializer_state', 'initializer_argument',
                   'initializer_denied', 'initializer_missing_class', 'initializer_native',
                   'initializer_resource', 'initializer_other'}
        self.assertEqual({s for s in run.STATUS if s.startswith('initializer_')}, reasons)
        classifier = (run.HERE / 'Result.java').read_text()
        self.assertEqual(set(re.findall(r'"(initializer_[a-z_]+)"', classifier)), reasons)
        for reason in reasons:
            for flag in ('0', '1'):
                state = f'{reason} {flag}'
                self.assertEqual(run.result(self.report(state, stages)),
                                 ('channel_create ' + state, False))
        for state in ('initializer_null 2', 'initializer_null 0 extra', 'initializer_ze 0',
                      'initializer_java.lang.NullPointerException 0', 'initializer_ 1'):
            with self.assertRaises(ValueError):
                run.result(self.report(state, stages))

    def test_only_one_complete_raw_report(self):
        good = self.report('written 1')
        self.assertEqual(run.result(good.replace('\n', '\r\n') + '\r\n'), ('receive written 1', True))
        for row in ('INSTRUMENTATION_FAILED: synthetic', 'INSTRUMENTATION_ABORTED: synthetic',
                    'INSTRUMENTATION_STATUS_CODE: -2', 'INSTRUMENTATION_CODE: 0',
                    'INSTRUMENTATION_CODE: -1', 'INSTRUMENTATION_RESULT: honor=written 1',
                    'INSTRUMENTATION_RESULT: shortMsg=synthetic', 'timeout'):
            for pos in (0, good.index('INSTRUMENTATION_RESULT:'), good.index('INSTRUMENTATION_CODE:')):
                self.assertEqual(run.result(good[:pos] + row + '\n' + good[pos:]),
                                 ('receive interrupted unknown', False))
        status = 'INSTRUMENTATION_STATUS_CODE: 1\n'
        for bad in (good.replace(status, '', 1), good.replace(status, status * 2, 1),
                    good.replace(status, 'INSTRUMENTATION_STATUS_CODE: 0\n', 1),
                    good[:-1], good + '\ntimeout', good.replace('CODE: -1', 'CODE: 0')):
            self.assertEqual(run.result(bad), ('receive interrupted unknown', False))

    def test_interrupt_and_output_filter(self):
        broken = self.report('written 1').replace('INSTRUMENTATION_CODE: -1', 'private')
        self.assertEqual(run.result(broken), ('receive interrupted unknown', False))
        for state in ('written 0', 'no_reply 1', 'unsolicited 0', 'unsolicited 1', 'written 1 private',
                      'missing_class 0 /private/foo', 'native 0 libexample.so/path',
                      'native 0 XX', 'missing_class 0 a.' + 'b' * 159, 'unexpected 0',
                      'missing_class 0 example.Private', 'native 1 libexample.so'):
            with self.assertRaises(ValueError):
                run.result(self.report(state))
        for stages in [(), ('receive',), run.STAGES[:-1], run.STAGES * 2]:
            with self.assertRaises(ValueError):
                run.result(self.report('written 1', stages))

    def test_jvm_result_filter_and_discard(self):
        run.command(['javac', '--release', '11', '-d', self.work, run.HERE / 'Result.java',
                     run.HERE / 'ResultTest.java'])
        run.command(['java', '-cp', self.work, run.PROBE + '.ResultTest'])

    def test_probe_application_order(self):
        # Source contract only. The host JVM cannot run Android lifecycle callbacks.
        probe = (run.HERE / 'Probe.java').read_text()
        self.assertNotIn('createPackageContext(', probe)
        for sequence in [('super.callApplicationOnCreate(app)', 'receive(app)'),
                         ('stage("context")', 'target.getApplicationContext() == app',
                          'app.getApplicationContext() == app',
                          'getMethod("j1", Context.class).invoke(null, app)',
                          'getMethod("M").invoke(null) == app', 'stage("device_lookup")',
                          'stage("channel_create")')]:
            offsets = [probe.index(token) for token in sequence]
            self.assertEqual(offsets, sorted(offsets))

    def test_probe_compiles_with_public_sdk(self):
        run.command(['javac', '--release', '11', '-classpath',
                     run.SDK / 'platforms/android-36/android.jar', '-d', self.work,
                     run.HERE / 'Probe.java', run.HERE / 'Result.java'])


if __name__ == '__main__':
    unittest.main()
