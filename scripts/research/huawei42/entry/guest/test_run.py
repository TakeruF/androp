# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic transcripts only. No SDK processes, devices or sockets."""
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import isolated as lab
import run


def reply(data, code=0):
    return subprocess.CompletedProcess([], code, data)


DOWN = reply(b'RTNETLINK answers: Network is unreachable\n', 2)
CLEAN = b'package:android\npackage:local.example\n'
INSTALLED = CLEAN + b'package:' + run.PACKAGE.encode() + b'\n'


class Tests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(run.SCRATCH.resolve(), run.SCRATCH)
        run.SCRATCH.mkdir(mode=0o700, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=run.SCRATCH)
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.guest = lab.Lab(self.work, {}, '36', 'AndropEntrySynthetic')
        for func in ('Popen', 'run'):
            p = patch.object(subprocess, func, side_effect=AssertionError('process attempted'))
            p.start()
            self.addCleanup(p.stop)

    def test_explicit_action_and_no_redirect(self):
        for args in ([], ['--build'], ['--guest', '35'], ['--build-only', '--guest'],
                     ['--guest', '36', 'other']):
            with self.assertRaises(ValueError):
                run.main(args)
        for key in ('ANDROID_SERIAL', 'ADB_SERVER_SOCKET', 'ADB_VENDOR_KEYS', 'ANDROID_ADB_SERVER_PORT'):
            with patch.object(run.os, 'environ', {key: ''}), self.assertRaises(ValueError):
                run.main(['--guest'])

    def test_build_only_exits_and_cleans_on_success_and_error(self):
        paths = []
        with patch.object(run, 'environment', return_value={}), patch.object(run, 'build') as build, \
                patch.object(lab, 'trial', side_effect=AssertionError):
            build.side_effect = lambda path, env: paths.append(path)
            run.main(['--build-only'])
            run.main(['--build-only'])
            build.side_effect = ValueError
            with self.assertRaises(ValueError):
                run.main(['--build-only'])
            paths.append(build.call_args.args[0])
        self.assertEqual(len(set(paths)), 3)
        for path in paths:
            self.assertEqual(path.parent, run.SCRATCH)
            self.assertFalse(path.exists())

    def test_hash_mismatch_missing_and_link(self):
        path = self.work / 'sample'
        with self.assertRaises(ValueError):
            run.pinned(path, run.OEM)
        path.write_bytes(b'synthetic')
        expected = run.digest(b'synthetic')
        self.assertEqual(run.pinned(path, expected), b'synthetic')
        for pin in [*run.PINS.values(), run.OEM, run.FIXTURE, lab.LAB_PIN]:
            with self.assertRaises(ValueError):
                run.pinned(path, pin)
        link = self.work / 'link'
        link.symlink_to(path)
        with self.assertRaises(ValueError):
            run.pinned(link, expected)

    def test_permission_and_dex_inventory(self):
        apk = self.work / 'sample.zip'
        permissions = b'package: ' + run.PACKAGE.encode()
        with patch.object(run, 'OEM', run.digest(b'oem')):
            with run.zipfile.ZipFile(apk, 'w') as z:
                for member, data in [('AndroidManifest.xml', b''), ('classes.dex', b'test'),
                                     ('classes2.dex', b'oem')]:
                    z.writestr(member, data)
            run.check_package(apk, b'test', permissions)
            for text in (b'', permissions + b'.other', permissions + b'\nuses-permission: android.permission.INTERNET'):
                with self.assertRaises(ValueError):
                    run.check_package(apk, b'test', text)
            with self.assertRaises(ValueError):
                run.check_package(apk, b'other', permissions)
            with run.zipfile.ZipFile(apk, 'a') as z:
                z.writestr('classes3.dex', b'extra')
            with self.assertRaises(ValueError):
                run.check_package(apk, b'test', permissions)

    def test_owned_loopback_pair(self):
        pair = b'p61\nf10\nn127.0.0.1:5628\nf11\nn[::1]:5629\n'
        verify = lambda raw: lab.listeners(reply(raw), 61, {5628, 5629})
        self.assertTrue(verify(pair))
        self.assertFalse(verify(pair.split(b'f11')[0]))
        self.assertFalse(lab.listeners(reply(b'', 1), 61, {5628, 5629}))
        for bad in (pair[4:], pair.replace(b'p61', b'p62'), pair.replace(b'f11', b'p62\nf11'),
                    pair.replace(b'[::1]', b'*'), pair.replace(b'5628', b'5627'),
                    pair.replace(b'5629', b'05629'), pair + b'unexpected\n'):
            with self.assertRaises(ValueError):
                verify(bad)

    def test_name_pid_and_private_server_before_command(self):
        g = self.guest
        g.avd.mkdir(parents=True)
        g.server = Mock(pid=62, **{'poll.return_value': None})
        g.emulator = Mock(pid=61, **{'poll.return_value': None})
        g.owns = Mock(return_value=True)
        g.command = Mock(return_value=reply(g.name.encode() + b'\r\nOK\r\n'))
        self.assertEqual(g.target()[-6:], ['-H', '127.0.0.1', '-P', '15628', '-s', 'emulator-5628'])
        for bad in (b'', b'other\n', g.name.encode() + b'\nOK\nextra\n'):
            g.command.reset_mock()
            g.command.return_value = reply(bad)
            with self.assertRaises(ValueError):
                g.call('shell', 'synthetic')
            self.assertEqual(g.command.call_count, 1)
        g.owns.return_value = False
        g.command.reset_mock()
        with self.assertRaises(ValueError):
            g.target()
        g.command.assert_not_called()

    def test_packages_require_positive_control(self):
        lab.packages(CLEAN)
        lab.packages(INSTALLED, True)
        for bad in (b'', b'package:android.extra', CLEAN + b'error', CLEAN + CLEAN, INSTALLED):
            with self.assertRaises(ValueError):
                lab.packages(bad)
        with self.assertRaises(ValueError):
            lab.packages(CLEAN, True)

    def test_wrong_api_page_size_and_hardware_stop_before_changes(self):
        g = self.guest
        for index, wrong in enumerate((b'0', b'other', b'37', b'16384', INSTALLED)):
            replies = [b'1', b'ranchu', b'36', b'4096', CLEAN]
            replies[index] = wrong
            g.shell = Mock(side_effect=replies)
            with self.assertRaises(ValueError):
                g.initialize()
            self.assertEqual(g.shell.call_count, index + 1)

    @patch.object(lab.time, 'sleep')
    def test_initialization_rechecks_empty_guest_on_data_retry(self, sleep):
        g = self.guest
        g.fresh, g.shell = Mock(), Mock()
        g.call = Mock(side_effect=[reply(b'', 1), reply(b'')])
        g.initialize()
        self.assertEqual(g.fresh.call_count, 4)
        self.assertEqual([c.args for c in g.shell.call_args_list],
                         [('cmd', 'connectivity', 'airplane-mode', 'enable'), ('svc', 'wifi', 'disable')])
        self.assertEqual([c.args for c in g.call.call_args_list], [('shell', 'svc', 'data', 'disable')] * 2)

    def test_ports_busy_before_private_server(self):
        self.assertTrue(run.pinned(lab.LAB, lab.LAB_PIN))
        g = self.guest
        for busy in (reply(b'p61\n'), reply(b'diagnostic', 1), reply(b'', 2)):
            g.lookup = Mock(return_value=busy)
            with self.assertRaises(ValueError):
                g.start('unused')
            self.assertFalse(g.home.exists())

    def test_route_failures_are_not_isolation(self):
        self.assertTrue(lab.unreachable(DOWN))
        self.assertTrue(lab.unreachable(reply(b'ip: Network is unreachable\r\n', 1)))
        for bad in (reply(DOWN.stdout), reply(DOWN.stdout, -1), reply(b'', 1),
                    reply(b'device offline', 1), reply(DOWN.stdout + b'extra', 2)):
            self.assertFalse(lab.unreachable(bad))

    @patch.object(lab.time, 'sleep')
    def test_route_pair_recheck_and_no_retry_after_install(self, sleep):
        g = self.guest
        g.identity = Mock()
        g.shell = Mock(return_value=b'enabled')
        route6 = reply(b'2001:db8::1 via synthetic\n')
        g.call = Mock(side_effect=[DOWN, route6, DOWN, DOWN])
        g.guard(settling=True)
        self.assertEqual([c.args[2] for c in g.call.call_args_list], ['-4', '-6', '-4', '-6'])
        for bad in (route6, reply(b'device offline', 1)):
            g.call = Mock(side_effect=[DOWN, bad])
            with self.assertRaises(ValueError):
                g.guard()
        g.shell.return_value = b'disabled'
        with self.assertRaises(ValueError):
            g.guard()

    def test_only_complete_success(self):
        report = lab.REPORT
        self.assertTrue(lab.success(report))
        self.assertTrue(lab.success(report.replace(b'\n', b'\r\n')))
        for bad in (report + report, b'extra\n' + report, report + b'\n', report[:-1],
                    report.replace(b'-1', b'0'), report.replace(b'PASS', b'FAIL'), run.PASS.encode()):
            self.assertFalse(lab.success(bad))

    def test_no_raw_report_and_post_guard_required(self):
        g = self.guest
        g.boot = g.initialize = g.fresh = Mock()
        g.shell = Mock(return_value=INSTALLED)
        (self.work / 'test.apk').write_bytes(b'synthetic')
        for raw, final in ((lab.REPORT, None), (lab.REPORT, ValueError), (b'private value', None)):
            g.guard = Mock(side_effect=[None, None, final])
            g.checked = Mock(side_effect=[b'Performing Streamed Install\nSuccess\n', raw])
            output = io.StringIO()
            expect = self.assertRaises(ValueError) if final or raw != lab.REPORT else contextlib.nullcontext()
            with contextlib.redirect_stdout(output), expect:
                g.exercise(run.digest(b'synthetic'))
            self.assertEqual(g.guard.call_count, 3)
            self.assertEqual(output.getvalue(), 'initialize\noffline\ninstrument\n')


if __name__ == '__main__':
    unittest.main()
