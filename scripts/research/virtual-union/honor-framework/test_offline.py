# SPDX-License-Identifier: GPL-3.0-only
"""Exercise trial() with synthetic command results. Never start a process."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import run


AIR = 'cmd connectivity airplane-mode'
ENABLE = AIR + ' enable'
WIFI = 'svc wifi disable'
DATA = 'svc data disable'
PACKAGES = 'pm list packages -u --user 0'
V4 = 'ip -4 route get 192.0.2.1'
V6 = 'ip -6 route get 2001:db8::1'
NO_ROUTE = (2, b'RTNETLINK answers: Network is unreachable\r\n')
ROUTE4 = (0, b'192.0.2.1 via 192.0.2.2 dev synthetic\n')
ROUTE6 = (0, b'2001:db8::1 dev synthetic\n')
NAME = 'AndropHonor0123456789abcdef'
LISTENERS = b'p42\nf7\nn127.0.0.1:5628\nf9\nn[::1]:5629\n'


class OfflineTests(unittest.TestCase):
    def workspace(self):
        scratch = run.ROM / 'job57'
        scratch.mkdir(parents=True, exist_ok=True)
        self.assertFalse(scratch.is_symlink())
        tmp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def simulate(self, api='36', replies=None, *, create_avd=True):
        work = self.workspace()
        home = work / 'avd'
        env = {'WORK': str(work), 'ANDROID_AVD_HOME': str(home)}
        adb = [run.SDK / 'platform-tools/adb', '-H', '127.0.0.1', '-P', '5037', '-s', 'emulator-5628']
        expected = {
            'listeners': (0, LISTENERS), 'name': (0, NAME.encode() + b'\r\nOK\r\n'),
            'getprop sys.boot_completed': (0, b'1\n'), 'getprop ro.hardware': (0, b'ranchu\n'),
            'getprop ro.build.version.sdk': (0, api.encode()),
            'getconf PAGE_SIZE': (0, b'4096' if api == '36' else b'16384'),
            PACKAGES: (0, b'package:android\n'), AIR: (0, b'enabled\n'),
            ENABLE: (0, b''), WIFI: (0, b''), DATA: (0, b''), V4: NO_ROUTE, V6: NO_ROUTE,
            'nearby': (0, b'Success\n'), 'probe': (0, b'Success\n'),
            'instrument': (0, b'INSTRUMENTATION_STATUS: stage=integrity\n'
                              b'INSTRUMENTATION_STATUS_CODE: 1\n'
                              b'INSTRUMENTATION_RESULT: honor=denied 0\nINSTRUMENTATION_CODE: -1\n'),
        }
        self.events = []
        self.output = io.StringIO()

        def command(args, *, check=True, **kwargs):
            if args[0] == 'lsof':
                if '-t' in args:
                    return subprocess.CompletedProcess(args, 1, b'')
                key = 'listeners'
            else:
                self.assertEqual(args[:len(adb)], adb)
                tail = args[len(adb):]
                if tail == ['emu', 'avd', 'name']:
                    self.assertEqual(self.events[-1:], ['listeners'])
                    key = 'name'
                else:
                    self.assertEqual(self.events[-2:], ['listeners', 'name'])
                    if tail == ['install', '--no-incremental', work / run.NEARBY]:
                        key = 'nearby'
                    elif tail == ['install', '--no-incremental', '-t', work / 'app.apk']:
                        key = 'probe'
                    elif tail == ['shell', 'am', 'instrument', '-w', '-r', run.PROBE + '/.Probe']:
                        key = 'instrument'
                    else:
                        self.assertEqual(tail[0], 'shell')
                        key = ' '.join(tail[1:])
            self.events.append(key)
            rc, out = expected[key]
            # Reproduce the parent's delayed IPv4 route on an untouched boot.
            if key == V4 and 'probe' in self.events and not all(
                    step in self.events for step in (ENABLE, WIFI, DATA)):
                rc, out = ROUTE4
            if replies and replies.get(key):
                reply = replies[key].pop(0)
                if isinstance(reply, subprocess.TimeoutExpired):
                    raise reply
                rc, out = reply
            result = subprocess.CompletedProcess(args, rc, out)
            if check:
                result.check_returncode()
            return result

        with patch.object(run.os, 'environ', env), patch.object(run, 'command', command), \
                patch.object(subprocess, 'Popen') as start, patch.object(run.time, 'sleep'), \
                patch.object(run.time, 'monotonic', side_effect=[0, 1, 181]), \
                patch.object(run.secrets, 'token_hex', return_value=NAME[-16:]), \
                patch.object(run, 'verify') as verify, redirect_stdout(self.output):
            def launch(args, **kwargs):
                self.assertEqual(args[-3:], [run.P2P / 'lab.sh', api, NAME])
                self.assertIn('launch_lab_avd "$3" 5628 "$2"', args[2])
                if create_avd:
                    (home / (NAME + '.avd')).mkdir(parents=True)
                return start.return_value

            start.side_effect = launch
            child = start.return_value.__enter__.return_value
            child.pid = 42
            child.poll.return_value = None
            try:
                status = run.trial(api, work, work / run.NEARBY)
            finally:
                child.terminate.assert_called_once_with()
            verify.assert_called_once_with(work / run.NEARBY, run.NEARBY_HASH)
            return status

    def test_delayed_ipv4_prevented_before_first_install(self):
        for api in ('36', '37'):
            with self.subTest(api=api):
                # A synthetic denied result must still fail the receiver trial.
                self.assertEqual(self.simulate(api), 1)
                self.assertIn('integrity denied 0', self.output.getvalue())
                steps = [s for s in self.events if s in (ENABLE, WIFI, DATA, AIR, V4, V6,
                                                         'nearby', 'probe', 'instrument')]
                self.assertEqual(steps, [ENABLE, WIFI, DATA, AIR, V4, V6, 'nearby', AIR, V4, V6,
                                         'probe', AIR, V4, V6, 'instrument', AIR, V4, V6])
                self.assertLess(self.events.index(PACKAGES), self.events.index(ENABLE))

    def test_initializer_report_waits_for_final_isolation_check(self):
        stages = run.STAGES[:run.STAGES.index('channel_create') + 1]
        report = (''.join(f'INSTRUMENTATION_STATUS: stage={s}\nINSTRUMENTATION_STATUS_CODE: 1\n'
                          for s in stages) + 'INSTRUMENTATION_RESULT: honor=initializer_null 0\n'
                  'INSTRUMENTATION_CODE: -1\n').encode()
        for api in ('36', '37'):
            self.assertEqual(self.simulate(api, {'instrument': [(0, report)]}), 1)
            self.assertEqual(self.output.getvalue().splitlines()[-1], 'channel_create initializer_null 0')
            with self.assertRaisesRegex(SystemExit, 'isolation 6 stopped'):
                self.simulate(api, {'instrument': [(0, report)], V6: [NO_ROUTE] * 3 + [ROUTE6]})
            self.assertNotIn('initializer', self.output.getvalue())

    def test_refuses_existing_home_or_misdirected_launch(self):
        work = self.workspace()
        with patch.object(run, 'command', return_value=subprocess.CompletedProcess([], 1, b'')), \
                patch.object(subprocess, 'Popen', side_effect=AssertionError):
            env = {'WORK': str(work), 'ANDROID_AVD_HOME': str(work / 'avd')}
            for key in env:
                with patch.object(run.os, 'environ', {**env, key: 'other'}), self.assertRaises(ValueError):
                    run.trial('36', work, work / run.NEARBY)
            (work / 'avd').mkdir()
            with patch.object(run.os, 'environ', env), self.assertRaises(FileExistsError):
                run.trial('36', work, work / run.NEARBY)

    def test_no_writes_on_wrong_guest_or_unknown_packages(self):
        for key, out in (('listeners', LISTENERS.replace(b'p42', b'p43')), ('name', b'Other\nOK\n'),
                         ('listeners', b'n127.0.0.1:5628\np42\nn[::1]:5629\n'),
                         ('getprop ro.hardware', b'other'), ('getprop ro.build.version.sdk', b'37'),
                         ('getconf PAGE_SIZE', b'16384'), (PACKAGES, b''),
                         (PACKAGES, b'package:android\npackage:' + run.PACKAGE.encode()),
                         (PACKAGES, b'package:android\npackage:' + run.PROBE.encode())):
            with self.subTest(key=key, out=out):
                with self.assertRaises((SystemExit, ValueError)):
                    self.simulate(replies={key: [(0, out)]})
                self.assertTrue({ENABLE, WIFI, DATA, 'nearby'}.isdisjoint(self.events))
        with self.assertRaisesRegex(SystemExit, 'guest_identity stopped'):
            self.simulate(create_avd=False)
        self.assertNotIn('name', self.events)

    def test_target_lost_immediately_before_each_change(self):
        self.simulate()
        normal = self.events
        for step in (ENABLE, WIFI, DATA):
            for key, good, bad in (('listeners', LISTENERS, LISTENERS.replace(b'p42', b'p43')),
                                   ('name', NAME.encode(), b'Other')):
                count = normal[:normal.index(step)].count(key)
                with self.subTest(step=step, key=key):
                    with self.assertRaisesRegex(SystemExit, 'guest_identity stopped'):
                        self.simulate(replies={key: [(0, good)] * (count - 1) + [(0, bad)]})
                    self.assertNotIn(step, self.events)
                    self.assertNotIn('nearby', self.events)

    def test_recheck_before_wifi_and_data_retry(self):
        good, bad = (0, b'4096'), (0, b'16384')
        with self.assertRaisesRegex(SystemExit, 'guest_identity stopped'):
            self.simulate(replies={'getconf PAGE_SIZE': [good, bad]})
        self.assertIn(ENABLE, self.events)
        self.assertNotIn(WIFI, self.events)
        with self.assertRaisesRegex(SystemExit, 'guest_identity stopped'):
            self.simulate(replies={'getconf PAGE_SIZE': [good] * 3 + [bad], DATA: [(1, b'not ready')]})
        self.assertEqual(self.events.count(DATA), 1)
        self.assertNotIn('nearby', self.events)

    def test_offline_commands_and_readback_must_succeed(self):
        for key in (ENABLE, WIFI):
            with self.subTest(key=key), self.assertRaises(subprocess.CalledProcessError):
                self.simulate(replies={key: [(1, b'error')]})
            self.assertNotIn('nearby', self.events)
        for value in (b'', b'disabled', b'enabled\nextra'):
            with self.subTest(value=value), self.assertRaisesRegex(SystemExit, 'airplane_mode stopped'):
                self.simulate(replies={AIR: [(0, value)]})
            self.assertNotIn('nearby', self.events)

    def test_telephony_startup_limit(self):
        pending = (1, b'not ready')
        self.simulate(replies={DATA: [pending] * 29})
        self.assertEqual(self.events.count(DATA), 30)
        self.assertIn('nearby', self.events)
        with self.assertRaisesRegex(SystemExit, 'mobile_data stopped'):
            self.simulate(replies={DATA: [pending] * 30})
        self.assertEqual(self.events.count(DATA), 30)
        self.assertNotIn('nearby', self.events)

    def test_settling_requires_both_families_in_same_round(self):
        self.simulate(replies={V6: [ROUTE6] * 14})
        before = self.events[:self.events.index('nearby')]
        self.assertEqual([s for s in before if s in (V4, V6)], [V4, V6] * 15)
        for family, replies in (('4', {V4: [NO_ROUTE] + [ROUTE4] * 14, V6: [ROUTE6]}),
                                ('6', {V6: [ROUTE6] * 15})):
            with self.subTest(family=family), self.assertRaisesRegex(SystemExit, 'isolation ' + family):
                self.simulate(replies=replies)
            self.assertNotIn('nearby', self.events)

    def test_ambiguous_route_never_proves_isolation(self):
        for key in (V4, V6):
            for reply in ((0, b''), (0, NO_ROUTE[1]), (1, b'device offline'), (2, b'unreachable'),
                          (2, NO_ROUTE[1] + b'extra'), (-1, NO_ROUTE[1])):
                with self.subTest(key=key, reply=reply):
                    with self.assertRaisesRegex(SystemExit, 'isolation '):
                        self.simulate(replies={key: [reply]})
                    self.assertNotIn('nearby', self.events)
                    self.assertEqual(self.events.count(key), 1)

    def test_timeout_with_partial_output_stops(self):
        for key in (DATA, V4, V6):
            with self.subTest(key=key):
                timeout = subprocess.TimeoutExpired([], 10, output=NO_ROUTE[1])
                with self.assertRaises(subprocess.TimeoutExpired):
                    self.simulate(replies={key: [timeout]})
                self.assertEqual(self.events.count(key), 1)
                self.assertNotIn('nearby', self.events)

    def test_no_retry_after_install_or_instrumentation(self):
        for key, good, bad in ((V4, NO_ROUTE, ROUTE4), (V6, NO_ROUTE, ROUTE6),
                               (AIR, (0, b'enabled'), (0, b'disabled'))):
            for n, last in enumerate(('nearby', 'probe', 'instrument'), start=1):
                with self.subTest(key=key, last=last):
                    with self.assertRaisesRegex(SystemExit, 'isolation |airplane_mode '):
                        self.simulate(replies={key: [good] * n + [bad]})
                    self.assertEqual(self.events.count(key), n + 1)
                    self.assertEqual([s for s in self.events if s in ('nearby', 'probe', 'instrument')][-1],
                                     last)
                    self.assertNotIn('integrity denied', self.output.getvalue())


if __name__ == '__main__':
    unittest.main()
