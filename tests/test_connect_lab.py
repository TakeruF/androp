# SPDX-License-Identifier: GPL-3.0-only
"""Offline tests of the packaged UI's discovery worker. No device access."""
import asyncio
import contextlib
import errno
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch, AsyncMock, Mock

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / 'scripts/research'
sys.path[:0] = [str(RESEARCH / 'connect-lab'), str(RESEARCH / 'vivo-lab'), str(ROOT / 'Sources')]
try:
    import listener
    import vendor_lan
finally:
    del sys.path[:3]


class ConnectLabTests(unittest.TestCase):
    def test_self_check_requires_no_network(self):
        with patch.object(vendor_lan, 'interfaces', side_effect=AssertionError):
            self.assertEqual(listener.run('self_check'), 'checked')

    def test_scan_only_one_family(self):
        observed = AsyncMock(return_value=['lan_lyra_ipv6_connect_info', 'lan_lyra_query'])
        with patch.object(listener, 'observe', observed):
            self.assertEqual(listener.run('lyra'), 'connect_info')
            observed.assert_awaited_once_with(families=['lyra'])

    def test_one_reply_and_no_address_on_stdout(self):
        with patch.object(listener.vivo_lab, 'run', return_value='query_received > reply_sent') as call:
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(listener.run('reply 192.0.2.1'), 'replied')
            call.assert_called_once_with('192.0.2.1')
            self.assertEqual(output.getvalue(), '')

    def test_untrusted_lines_no_io(self):
        with patch.object(listener, 'observe', side_effect=AssertionError), \
                patch.object(listener.vivo_lab, 'run', side_effect=AssertionError):
            for value in [b'lyra', b'x' * 200 + b'\n', b'\xff\n', b'example\n']:
                with patch.object(sys, 'stdin', Mock(buffer=io.BytesIO(value))):
                    self.assertEqual(listener.main(), 'invalid')

    def test_negative_results_and_received_service_are_distinct(self):
        self.assertEqual(listener.verdict('vivo', []), 'silent')
        self.assertEqual(listener.verdict('lyra', ['lan_lyra_unavailable']), 'unavailable')
        self.assertEqual(listener.verdict('vivo', ['lan_lyra_share_service']), 'silent')
        self.assertEqual(listener.verdict('vivo', ['lan_vivo_pc_share_query', 'lan_vivo_mobile_pcsuite']),
                         'mobile_pcsuite')
        self.assertEqual(listener.verdict('lyra', ['lan_lyra_query', 'lan_lyra_ipv6_share_service']),
                         'share_service')

    def test_no_other_group_is_joined(self):
        from network_routes import LANAddress
        import ipaddress
        lan = LANAddress('en0', '192.168.1.2', ipaddress.IPv4Network('192.168.1.0/24'))
        with patch.object(vendor_lan, 'interfaces', return_value=[lan]), \
                patch.object(vendor_lan, 'listener', side_effect=PermissionError) as listen:
            self.assertEqual(asyncio.run(vendor_lan.observe(0, families=['vivo'])), ['lan_vivo_denied'])
            listen.assert_called_once_with(*vendor_lan.GROUPS['vivo'][:2], lan)
            with self.assertRaises(ValueError):
                asyncio.run(vendor_lan.observe(0, families=['invalid']))
            self.assertEqual(listen.call_count, 1)

    def test_observation_and_listener_error_can_coexist(self):
        for issue in ('denied', 'port_busy', 'unavailable', 'partial', 'partial_denied', 'partial_busy'):
            codes = ['lan_lyra_' + issue]
            self.assertEqual(listener.verdict('lyra', codes), issue)
            self.assertEqual(listener.verdict('lyra', codes + ['lan_lyra_ipv6_share_bitmap']),
                             'share_bitmap+' + issue)
            self.assertEqual(listener.verdict('vivo', codes), 'silent')

    def test_reply_reservation_reports_fixed_error_only(self):
        for error, code in [(OSError(errno.EADDRINUSE, 'private'), 'port_busy'),
                            (PermissionError('private'), 'denied')]:
            with patch.object(listener.vivo_lab, 'run', side_effect=error), \
                    patch.object(sys, 'stdin', Mock(buffer=io.BytesIO(b'reply 192.0.2.1\n'))):
                self.assertEqual(listener.main(), code)

    def test_trace_filters_before_worker_output_and_saturates(self):
        with patch.object(listener.time, 'monotonic', side_effect=[10, 10.5, 500]):
            trace = listener.Trace('lyra')
            for mark in ('interfaces', 'interfaces', '192.0.2.19', 'reply_sent', 'v4_pc_share',
                         'private-name', 'v6_share_service'):
                trace(mark)
            self.assertEqual(trace.report('share_service'), 'share_service|interfaces:500|v6_share_service:120000')
        for action in ('lyra', 'vivo', 'reply', 'open'):
            trace = listener.Trace(action)
            for mark in trace.allowed:
                trace(mark)
            self.assertLessEqual(len(trace.steps), 30)
            self.assertLessEqual(len(trace.report('share_service+partial_denied').encode()) + 1, 1024)

    def test_trace_preserves_setup_failure_without_leaking_error_or_input(self):
        def fail(phone, *, trace, opening):
            self.assertEqual(phone, '192.0.2.1')
            self.assertTrue(opening)
            trace('route')
            trace(phone)
            trace('reserve_tcp')
            print('private')
            raise OSError(errno.EADDRINUSE, 'private')
        with patch.object(listener.vivo_lab, 'run', side_effect=fail), \
                patch.object(sys, 'stdin', Mock(buffer=io.BytesIO(b'trace open 192.0.2.1\n'))), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertRegex(listener.main(), r'^port_busy\|route:\d+\|reserve_tcp:\d+$')
            self.assertEqual(output.getvalue(), '')

    def test_trace_never_enables_another_mode(self):
        with patch.object(listener, 'observe', side_effect=AssertionError), \
                patch.object(listener.vivo_lab, 'run', side_effect=AssertionError):
            for value in (b'trace lyra extra\n', b'trace trace vivo\n', b'trace self_check\n', b'trace \xff\n'):
                with patch.object(sys, 'stdin', Mock(buffer=io.BytesIO(value))):
                    self.assertEqual(listener.main(), 'invalid')
        with patch.object(sys, 'stdin', Mock(buffer=io.BytesIO(b'trace vivo\n'))), \
                patch.object(vendor_lan, 'interfaces', return_value=[]):
            self.assertRegex(listener.main(), r'^unavailable\|interfaces:\d+\|no_link:\d+$')

    def test_trace_reports_scope_and_distinguishes_silence_from_unmatched_traffic(self):
        from network_routes import LANAddress
        import ipaddress
        v4 = LANAddress('en0', '192.168.1.2', ipaddress.IPv4Network('192.168.1.0/24'))
        v6 = vendor_lan.LinkLocal('en0', 'fe80::1', 13)

        async def exercise():
            packet = (b'private_name', ('192.168.1.3', 5353))
            events = []
            with patch.object(vendor_lan, 'interfaces', return_value=[v4, v6]), \
                    patch.object(vendor_lan, 'listener', side_effect=[contextlib.closing(Mock()), PermissionError]), \
                    patch.object(asyncio.get_running_loop(), 'sock_recvfrom',
                                 side_effect=[packet, OSError(errno.EADDRINUSE, 'private')]):
                result = await vendor_lan.observe(.05, families=['lyra'], trace=events.append)
            self.assertEqual(result, ['lan_lyra_denied'])
            self.assertEqual(events, ['interfaces', 'v4_listening', 'v6_join_denied', 'v4_on_link',
                                      'v4_receive_port_busy'])
        asyncio.run(exercise())
