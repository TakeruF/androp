# SPDX-License-Identifier: GPL-3.0-only
"""Exercise beta lifecycle callbacks in a disposable host without opening the radio."""
import asyncio
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / 'scripts/research'


class BetaReceiverTests(unittest.TestCase):
    async def vivo_picker_traces(self):
        """Feed the real beta sender six LAN-only replies without a radio or a peer."""
        import engine
        import vivo_native
        import vivo_request
        from native_discovery import NativeDiscovery
        from test_union_sender import advert
        from test_vivo_native import LINK, SHARE, SOURCE, SUITE, mobile_reply
        from test_vivo_suite_replies import refusal

        traces = []
        requests = []
        outcomes = iter([(11, 'phone_busy'), (13, 'phone_cloud_busy'),
                         (28, 'phone_auth_failed'), (2, 'declined')])
        for kind in ('mobile', 'pad'):
            for record, profile in ((SUITE, 'pcsuite'), (SHARE, 'share_only'), (SUITE + '--' + SHARE, 'pc_share')):
                events = []

                def emit(event, **fields):
                    events.append(dict(event=event, **fields))

                packet = mobile_reply(kind, record, exposed='probe')
                udp = Mock()
                udp.sendto.side_effect = lambda data, target: len(data)
                replies = iter([(packet, SOURCE)])

                async def receive(sock, size):
                    # Advance through the initial wait and end after the scan reply.
                    if sock.sendto.call_count == 2 and (reply := next(replies, None)):
                        return reply
                    raise TimeoutError

                with (patch.object(sys, '_androp_vendor_beta', True, create=True),
                      patch.object(engine, 'emit', emit),
                      patch.object(NativeDiscovery, '_set'),  # no unrelated Xiaomi/HONOR tasks
                      patch.object(vivo_native, 'interfaces', return_value=[LINK]),
                      patch.object(vivo_native, '_listener', return_value=udp),
                      patch.object(vivo_request, '_connect') as connect,
                      patch.object(asyncio.get_running_loop(), 'sock_recvfrom', receive)):
                    model = engine.Engine()
                    model.native_discovery = NativeDiscovery(model, emit)
                    model._observe_enabled = model.discovering = True
                    model._sync_receive_observer()
                    self.assertIsNotNone(model._picker_search())
                    await model.vivo._search(model._picker_search())
                    self.assertEqual(udp.sendto.call_count, 2)
                    self.assertIn('lan_vivo_' + kind + '_' + profile, model.scan_facts)
                    self.assertIn('lan_vivo_probe_reply', model.scan_facts)
                    snapshots = [event for event in events if event['event'] == 'peers']
                    self.assertTrue(snapshots and all(event['peers'] == [] for event in snapshots))
                    self.assertEqual(len(snapshots[-1].get('vivo_requests', [])), int(record != SHARE))
                    self.assertFalse(model.devices or model.outgoing or model.session)
                    self.assertNotIn('private-', json.dumps(events))
                    traces.append(list(events))
                    connect.assert_not_called()
                    if record != SHARE:
                        row, = snapshots[-1]['vivo_requests']
                        value, result = next(outcomes)
                        events.clear()
                        reader = asyncio.StreamReader()
                        reader.feed_data(refusal(value))
                        reader.feed_eof()
                        writer = Mock(drain=AsyncMock())
                        connect.return_value = reader, writer
                        await model.command(dict(command='vivo_request', id=row['id'],
                                                 attempt='e' * 32, confirmed=True))
                        connect.assert_awaited_once()
                        writer.close.assert_called_once()
                        self.assertNotIn('error', [e['event'] for e in events],
                                         'Engine.command failed while handling the Suite reply')
                        self.assertEqual([e['code'] for e in events if e['event'] == 'vivo_request_status'],
                                         ['connecting', 'sent', result])
                        self.assertEqual([e['detail'] for e in events if e['event'] == 'diagnostic'],
                                         ['vivo_request_connecting', 'vivo_request_sent', 'vivo_request_' + result])
                        self.assertFalse(model.trusted_ids or model.busy or model.decisions)
                        requests.append(list(events))
                    model.discovering = False
                    model.vivo.sync(enabled=False)
        # Same visible name and brand, different protocol. Only the separate
        # complete BLE observation should add a selectable union: handle.
        control = []
        with patch.object(engine, 'emit', lambda event, **fields: control.append(dict(event=event, **fields))):
            model.discovering = True
            model.discovered(Mock(address='synthetic-ble'), advert('0214', '0000', '携帯'))
            model.publish_peers()
        self.assertTrue(control[-1]['peers'][0]['id'].startswith('union:'))
        self.assertEqual(len(requests), 4)
        return traces + [control], requests

    def test_vivo_suite_picker_codes(self):
        # Check the engine-to-host vocabulary without running the AppKit host.
        with patch.object(sys, 'path', [str(ROOT / 'Sources'), *sys.path]):
            _, requests = asyncio.run(self.vivo_picker_traces())
        fixed = set(re.findall(r'"(vivo_request_[a-z_]+)"', (ROOT / 'Sources/Diagnostics.swift').read_text()))
        localized = (ROOT / 'Sources/Localization.swift').read_text().split('enum VivoRequestStatus: String {')[1]
        aliases = {raw: name for name, raw in re.findall(r'case (\w+) = "(\w+)"', localized)}
        messages = {name: (en, zh) for name, en, zh in
                    re.findall(r'case \.(\w+): L\("([^"]+)", "([^"]+)"\)', localized)}
        codes = {'busy'}
        for trace in requests:
            withdrawn, = (e for e in trace if e['event'] == 'peers')
            self.assertFalse(withdrawn.get('vivo_requests') or withdrawn['peers'])
            codes.add(trace[-1]['code'])
        self.assertEqual(codes, {'busy', 'phone_busy', 'phone_cloud_busy', 'phone_auth_failed', 'declined'})
        for code in codes:
            self.assertIn('vivo_request_' + code, fixed)
        for language in (0, 1):
            texts = {messages[aliases.get(code, code)][language] for code in codes}
            self.assertEqual(len(texts), len(codes))

    @unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'macOS Swift host required')
    def test_receiver_and_trial_conflicts(self):
        with tempfile.TemporaryDirectory(prefix='androp-beta-host-') as directory:
            stage = Path(directory)
            # Keep AppModel and the diagnostic session. Replace the process list,
            # CBPeripheralManager and IPC sink only in this test executable.
            source = (ROOT / 'Sources/main.swift').read_text()
            source, marker, _ = source.partition('#if VENDOR_BETA\nif CommandLine.arguments.dropFirst()')
            self.assertTrue(marker)
            # Keep terminal trial snapshots and status files in this disposable host.
            source = source.replace(
                'FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]',
                'URL(fileURLWithPath: CommandLine.arguments[1])')
            self.assertIn('DiagnosticsStore(folder: URL(fileURLWithPath: CommandLine.arguments[1])', source)
            # Capture discovery banners in memory. Never register a dummy app
            # with Notification Center or open the user's Transfers window.
            start = source.index('    private static func removeDiscoveryBanner(')
            end = source.index('    private static func discoveryBanner(', start)
            source = source[:start] + '''
    static var clearedBanners: [String] = []
    private static func removeDiscoveryBanner(_ id: String) { clearedBanners.append(id) }
    var banners: [UNNotificationRequest] = []
    var openedTransfers = 0
''' + source[end:]
            start = source.index('        UNUserNotificationCenter.current().add(Self.discoveryBanner')
            end = source.index('\n    }', start)
            source = source[:start] + '        banners.append(Self.discoveryBanner(id: id))' + source[end:]
            start = source.index('    @objc func showWindow() {')
            end = source.index('\n    }', start)
            source = source[:start] + '    @objc func showWindow() { openedTransfers += 1' + source[end:]
            start = source.index('    private var otherReceiverRunning: Bool {')
            end = source.index('    private func noteReceiveContact()', start)
            source = source[:start] + '    var otherReceiverRunning = false\n' + source[end:]
            start = source.index('    func command(_ value: [String: Any]) -> Bool {')
            end = source.index('    func configureEngine()', start)
            source = source[:start] + '''
    func command(_ value: [String: Any]) -> Bool {
        commandCount += 1
        if let action = value["action"] as? String { actions.append(action) }
        if let sample = value["sample"] as? String { sentSamples.append(sample) }
        if let enabled = value["value"] as? Bool {
            if value["command"] as? String == "enabled" { enabledCommands.append(enabled) }
            if value["command"] as? String == "observer_sleep" { observerSleep.append(enabled) }
        }
        if value["command"] as? String == "huawei_size_decision" { sizeDecisions.append(value) }
        if value["command"] as? String == "honor_accept" { honorDecisions.append(value) }
        if value["command"] as? String == "vivo_accept" { vivoDecisions.append(value) }
        if value["command"] as? String == "scan" { pickerScans.append(value) }
        if ["vivo_request", "vivo_request_cancel"].contains(value["command"] as? String ?? "") { vivoCommands.append(value) }
        if value["command"] as? String == "decision" { fileDecisions.append(value) }
        return true
    }
    var honorDecisions: [[String: Any]] = []
    var vivoDecisions: [[String: Any]] = []
    var vivoCommands: [[String: Any]] = []
    var commandCount = 0
    var pickerVisible = false
    var pickerScans: [[String: Any]] = []
    var fileDecisions: [[String: Any]] = []
    var sizeDecisions: [[String: Any]] = []
    var enabledCommands: [Bool] = []
    var observerSleep: [Bool] = []
    var actions: [String] = []
    var sentSamples: [String] = []
    var starts = 0
    var advertising = false
''' + source[end:]
            for old, new in [
                ('guard recipientPanel?.isVisible == true, receiving, engineReady else',
                 'guard pickerVisible, receiving, engineReady else'),
                ('recipientPanel?.isVisible == true && canUseVendorPicker',
                 'pickerVisible && canUseVendorPicker'),
                ('if recipientPanel?.isVisible != true {', 'if !pickerVisible {'),
                ('private var showVivoRequest: Bool {', 'fileprivate var showVivoRequest: Bool {'),
                ('recipientPanel?.isVisible != true && betaRadioAvailable',
                 '!pickerVisible && betaRadioAvailable'),
                ('        NSApp.activate(ignoringOtherApps: true)\n        alert.window.makeKeyAndOrderFront(nil)',
                 '        precondition(!alert.window.isVisible)'),
                ('if peripheral?.state == .poweredOn { peripheral?.stopAdvertising() }', 'advertising = false'),
                ('engineReady && peripheral?.state == .poweredOn', 'engineReady'),
                ('peripheral?.isAdvertising != true', '!advertising'),
                ('peripheral?.startAdvertising([CBAdvertisementDataLocalNameKey: name, '
                 'CBAdvertisementDataServiceUUIDsKey: [CBUUID(string: "8881")]])',
                 'starts += 1\n        advertising = true'),
            ]:
                self.assertEqual(source.count(old), 1, old)
                source = source.replace(old, new)
            # Exercise the real selectFiles, showRecipients and view predicate.
            # Replace only window creation and activation after the scan command.
            start = source.index('        if recipientPanel == nil {', source.index('    func showRecipients('))
            end = source.index('        updateCompletedRecipientDismissal()', start)
            source = source[:start] + '        pickerVisible = true\n' + source[end:]
            tests = (ROOT / 'tests/ui/BetaReceiverTests.swift').read_text()
            anchor = '        // A replacement while waiting cancels only the old request.'
            self.assertEqual(tests.count(anchor), 1)
            tests = tests.replace(anchor, r'''
        do {
            let next = file.deletingLastPathComponent().appendingPathComponent("next.pdf")
            let initial = vivoCommands.count
            func checkScan(_ handoff: Bool, _ action: () -> Void) {
                let count = pickerScans.count
                action()
                precondition(pickerVisible && pickerScans.count == count + 1)
                let scan = pickerScans[count]
                precondition(scan["value"] as? Bool == true)
                precondition(handoff ? scan["file_handoff"] as? Bool == true : scan["file_handoff"] == nil)
            }
            // The preceding real Suite refusal survives progress redisplay.
            let refusal = vivoRequestMessage
            checkScan(false) { showSendProgress() }
            precondition(refusal != nil && vivoRequestMessage == refusal && panel.rootView.showVivoRequest)
            checkScan(true) { selectFiles([next]) }
            consume(Data("{\"event\":\"peers\",\"peers\":[],\"lan_signals\":[\"honor_rechecked\"]}\n".utf8))
            precondition(selectedFiles == [next] && vivoRequestMessage == nil && !panel.rootView.showVivoRequest)
            precondition(discoveryBrands == ["HONOR"] && lanDiscoveryHint != nil && visiblePeers.isEmpty)

            show(target)
            checkScan(true) { selectFiles([file]) }
            precondition(vivoTargets == [target] && vivoCommands.count == initial)
            pickerVisible = false
            requestVivo(target)
            precondition(vivoCommands.count == initial && vivoAttempt == nil)
            pickerVisible = true
            requestVivo(target)
            guard let pending = vivoAttempt else { preconditionFailure("Missing explicit request") }
            checkScan(false) { selectFiles([next]) }
            try status(pending, "sent")
            pickerVisible = false
            checkScan(false) { selectFiles([file]) }
            precondition(vivoAttempt == pending && vivoCommands.count == initial + 1)
            try status(pending, "no_reply")
            let timeout = vivoRequestMessage
            pickerVisible = false
            checkScan(false) { showSendProgress() }
            precondition(timeout != nil && vivoRequestMessage == timeout)
            pickerVisible = false
            checkScan(true) { selectFiles([next]) }
            try status(pending, "accepted")
            precondition(vivoRequestMessage == nil && vivoAttempt == nil && selectedFiles == [next])

            pickerVisible = false
            trustedOnly = true
            checkScan(false) { selectFiles([file]) }
            trustedOnly = false
            pickerVisible = false
            otherReceiverRunning = true
            checkScan(false) { selectFiles([file]) }
            otherReceiverRunning = false
            precondition(vivoCommands.count == initial + 1 && outgoing.isEmpty && transfers.isEmpty)
            print("Picker handoff preserved pending requests and revealed HONOR")
        }

''' + anchor)
            host = stage / 'main.swift'
            host.write_text(source + '\n' + tests)
            radio = (LAB / 'apple-radio/Radio.swift').read_text()
            start = radio.index('        manager = CBPeripheralManager(')
            end = radio.index('\n    }', start)
            radio = radio[:start] + '        manager = nil' + radio[end:]
            self.assertNotIn('CBPeripheralManager(', radio)
            (stage / 'Radio.swift').write_text(radio)
            session = (LAB / 'connect-lab/Session.swift').read_text()
            start = session.index('        manager = CBCentralManager(')
            end = session.index('\n    }', start)
            # No radio or worker. Force an immediate LAN bind failure while
            # Bluetooth is still scanning, then end each window separately.
            session = session[:start] + '        state = .scanning' + session[end:]
            (stage / 'Session.swift').write_text(session + '''
extension Nearby {
    func expireForTest() { finishWindow() }
}
extension Session {
    func testIndependentScans() {
        nearby.start()
        end(.denied)
        precondition(running && nearby.state == .scanning && signal == .denied)
        select(.honor)
        precondition(vendor == .xiaomi)
        nearby.expireForTest()
        precondition(!running && nearby.state == .silent && signal == .denied)
        nearby.start()
        end(.port_busy)
        stop()
        precondition(!running && nearby.state == .stopped && signal == .port_busy)
        end(.share_service)
        precondition(checkpoint == "discovery" && report.contains("auth=not_tested"))
        select(.vivo)
        replying = true
        checkingOpening = true
        for (signal, stage) in [(Signal.no_query, "unconfirmed"), (.no_tcp, "reply_sent"),
                                (.frame_incomplete, "tcp"), (.sender_mismatch, "tcp"),
                                (.request_port, "opening"), (.request_no_port, "opening")] {
            end(signal)
            precondition(checkpoint == stage && report.contains("open " + signal.rawValue))
            precondition(report.contains("auth=not_tested | transfer=not_tested"))
        }
        select(.honor)
        precondition(!checkingOpening && !replying && checkpoint == "unconfirmed")
    }
}
''')
            sources = ['AppUpdates', 'FileAccess', 'FileIcons', 'FinderReveal', 'PhotosImporter',
                       'Localization', 'Peer', 'ReceiveAccessPolicy', 'TransferProgress',
                       'Diagnostics', 'DiagnosticTrace', 'BrandLogos', 'HuaweiLANDiscovery', 'TransferTrial',
                       'AdvertisementRotation', 'RadioTrialBeacon']
            program = stage / 'BetaHostTests'
            compiled = subprocess.run([
                'swiftc', '-swift-version', '6', '-default-isolation', 'MainActor',
                '-module-cache-path', str(stage / 'module-cache'),
                '-D', 'APP_STORE', '-D', 'VENDOR_BETA', '-D', 'CONNECT_LAB',
                '-D', 'HONOR_DISCOVERY', '-D', 'HONOR_LINK',
                *[ROOT / 'Sources' / (name + '.swift') for name in sources],
                stage / 'Session.swift', LAB / 'connect-lab/ConnectLab.swift',
                LAB / 'apple-radio/HonorLink.swift', LAB / 'virtual-union/AppleAdvertising.swift',
                stage / 'Radio.swift', host, '-o', program,
            ], capture_output=True, text=True, timeout=180)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            output = 'vivo port help: production warning actions, cancellation, recovery and errors'
            if os.environ.get('ANDROP_VIVO_PORT_HELP_ONLY') == '1':
                executed = subprocess.run([program, stage, '--vivo-port-help'],
                                          capture_output=True, text=True, timeout=20)
                self.assertEqual(executed.returncode, 0, executed.stdout + executed.stderr)
                self.assertIn(output, executed.stdout)
                return
            # Feed real engine trial events into the same Swift state used by
            # the beta sheet. Keep the ephemeral session and prompt in memory.
            original_path = sys.path.copy()
            sys.path[:0] = [str(ROOT / 'Sources'), str(LAB), str(LAB / 'xiaomi-lyra-route')]
            try:
                from vendor_trial import exercise, vivo, xiaomi
                traces = [asyncio.run(exercise(adapter, approve=accept))
                          for adapter in (vivo, xiaomi) for accept in (False, True)]
                from test_huawei_nearby_probe import nearby_host_trace
                traces.extend(asyncio.run(nearby_host_trace(valid=valid)) for valid in (False, True))
                # Exercise both Python parsers and the real Swift IPC decoder.
                # A nonstandard option should be visible without accepting the peer.
                from discovery import _nearby_shapes
                from engine import transfer_failure_fields
                from huawei_runtime import HuaweiRuntime
                from test_huawei_lan_shapes import LOCAL, HOST, RECORD, OPTIONS, wire
                from test_huawei_nearby_shapes import RECEIVER, RESPONSE
                observations = []
                def capture(event, **fields):
                    self.assertEqual(event, 'diagnostic')
                    observations.append(dict(event=event, **fields))
                with patch.object(sys, '_androp_vendor_beta', True, create=True):
                    decode = _nearby_shapes(lambda shape: capture('diagnostic', detail='ble_nearby_shape', ble_shape=shape))
                    decode(object(), RECEIVER, RESPONSE, True)
                    runtime = HuaweiRuntime(Mock(huawei_enabled=True, discovering=False, busy=False), capture)
                    runtime.enabled, runtime.local = True, LOCAL
                    for options in (OPTIONS + b'\x11x', OPTIONS):
                        payload = json.dumps(dict(RECORD, privateKey='hidden-value')).encode()
                        runtime.datagram(dict(local=LOCAL.address, host=HOST, port=5684,
                                              data=base64.b64encode(wire(payload, options)).decode()))
                    capture('diagnostic', detail='receive_connect_interrupted', phase='connect',
                            **transfer_failure_fields(ConnectionRefusedError(61, 'hidden-value')))
                (stage / 'discovery.json').write_text(json.dumps(observations))
                picker, requests = asyncio.run(self.vivo_picker_traces())
                (stage / 'vivo-picker.json').write_text(json.dumps(picker))
                (stage / 'vivo-replies.json').write_text(json.dumps(requests))
            finally:
                sys.path[:] = original_path
            executed = subprocess.run([program, stage], input=json.dumps(traces),
                                      capture_output=True, text=True, timeout=20)
            self.assertEqual(executed.returncode, 0, executed.stdout + executed.stderr)
            self.assertIn(output, executed.stdout)
            self.assertIn('HONOR discovery: explicit consent, no transfer', executed.stdout)
            self.assertIn('Beta receiver lifecycle passed', executed.stdout)
            self.assertIn('Picker handoff preserved pending requests and revealed HONOR', executed.stdout)
            self.assertIn('vivo LAN: 6 replies, 4 PC candidates, separate Suite outcomes, no file sent', executed.stdout)
