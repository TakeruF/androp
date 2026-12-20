# SPDX-License-Identifier: GPL-3.0-only
"""Offline Huawei send state handoff with a synthetic worker and no transport."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import huawei_runtime as runtime

worker = runtime.protocol('huawei-transfer-probe')
STAGES = [('auth_opening', 'huawei_opening'), ('capabilities', 'huawei_capabilities')]
DONE = {'stage': 'offer_and_channels', 'dfile_transfer_done_received': True}
FULL = dict(DONE, status='dfile_batch_completed', receiver_accepted=True, dfile_done_ack_sent=True,
            file_count=2, total_bytes=3, data_bytes_queued=3, file_data_sent=True,
            files=[{'file_id': 1}, {'file_id': 2}],
            batch_file_ids_queued=[1, 2], batch_file_ids_done=[1, 2])


class EarlyProgress(unittest.IsolatedAsyncioTestCase):
    async def simulate(self, final, *, previous=None, code=0, cancel=False, count=1, size=1, on_close=None,
                       candidate=None, route=None, beta=True):
        engine = Mock(huawei_enabled=True, discovering=True, reset=AsyncMock())
        engine.update.side_effect = lambda session, state, **kw: session.update(state=state)
        share = runtime.HuaweiRuntime(engine, Mock())
        share.visible_peers = Mock()
        share.peers['fixture'] = candidate or dict(brand='Huawei', kind='phone', host='fixture', port=1)
        batch = SimpleNamespace(entries=[], name=b'fixture', count=count, size=size)

        def launch(command, **kwargs):
            output = Path(command[command.index('--output') + 1])
            if on_close:
                processes.return_value.close.side_effect = lambda: on_close(output)
            def publish(value):
                if value is None:
                    output.unlink(missing_ok=True)
                elif isinstance(value, bytes):
                    output.write_bytes(value)
                else:
                    output.write_text(json.dumps(value))
            if previous is not None:
                publish(previous)
            else:
                publish(final)
            async def advance(_):
                if route and isinstance(previous, dict) and previous.get('stage') in runtime.SEND_PHASES:
                    share.emit.assert_called_once_with('diagnostic', detail=route, direction='send',
                                                       transfer_id=engine.start_outgoing.call_args.args[0]['id'])
                publish(final)
                if cancel:
                    raise asyncio.CancelledError
            sleep.side_effect = advance
            return Mock(poll=Mock(side_effect=[None, code] if previous is not None else [code]))

        with patch.object(sys, '_androp_vendor_beta', beta, create=True), \
             patch.object(runtime, 'Processes') as processes, \
             patch.object(runtime, 'protocol') as protocol, \
             patch.object(runtime.subprocess, 'Popen', side_effect=launch), \
             patch.object(runtime.asyncio, 'sleep') as sleep:
            protocol.return_value.batch_files.Batch.from_paths.return_value = batch
            try:
                await share.send('fixture', ['fixture'], 'fixture', None, preserve_originals=True)
            except asyncio.CancelledError:
                self.assertTrue(cancel)
            else:
                self.assertFalse(cancel)
            processes.return_value.close.assert_called_once()
            self.assertFalse(share.senders)
            engine.reset.assert_awaited_once()
        outcome = engine.update.call_args.args[1]
        diagnostics = list(share.emit.call_args_list)
        if route:
            self.assertEqual(diagnostics.pop(0), call('diagnostic', detail=route, direction='send',
                                                      transfer_id=engine.start_outgoing.call_args.args[0]['id']))
        if outcome == 'failed':
            failed, = diagnostics
            event = failed.kwargs
            self.assertEqual(event['detail'], 'huawei_send_failed')
            self.assertNotIn('sensitive', json.dumps(event))
            return event['phase'], event['failure_kind']
        self.assertFalse(diagnostics)
        return outcome

    async def test_route_requires_worker_stage_and_is_reported_once_even_on_failure(self):
        from test_huawei_discovery_legacy import HOST, LOCAL, mobile
        with patch.object(sys, '_androp_vendor_beta', True, create=True):
            peer, _, _ = runtime.decode_advertisement(mobile(mode=0, seqNo=7), HOST, LOCAL)
        opening = {'stage': 'auth_opening'}
        for previous in (None, b'{', opening):
            self.assertEqual(await self.simulate(opening, previous=previous, code=-9, candidate=peer,
                                                 route='huawei_send_legacy_other'), ('huawei_opening', 'other'))
        self.assertEqual(await self.simulate(DONE, previous=opening, candidate=peer,
                                             route='huawei_send_legacy_other'), 'complete')
        for missing in (None, b'{', {'stage': 'unknown'}, {'stage': ['sensitive']}):
            self.assertEqual(await self.simulate(missing, candidate=peer), ('waiting', 'other'))
        self.assertEqual(await self.simulate(DONE, candidate=peer, beta=False), 'complete')

    async def test_abrupt_exit(self):
        for stage, phase in STAGES:
            self.assertEqual(await self.simulate({'stage': stage}, code=-9), (phase, 'other'))
        self.assertEqual(await self.simulate(None, code=-9), ('waiting', 'other'))

    async def test_invalid_last_read_preserves_diagnostics(self):
        for broken in (b'{', b'\xff', [], None, {}, {'stage': ['sensitive']}):
            with self.subTest(broken=broken):
                self.assertEqual(await self.simulate(broken, previous=DONE), ('huawei_offer', 'other'))
        self.assertEqual(await self.simulate(b'{'), ('waiting', 'other'))
        for stage, phase in STAGES:
            self.assertEqual(await self.simulate(b'{', previous={'stage': stage}), (phase, 'other'))
            failure = dict(worker.failure_state(TimeoutError('sensitive')), stage=stage)
            self.assertEqual(await self.simulate(b'{', previous=failure), (phase, 'timeout'))

    async def test_done_must_be_current_and_unambiguous(self):
        self.assertEqual(await self.simulate(DONE), 'complete')
        self.assertEqual(await self.simulate(dict(DONE, status='dfile_batch_completed')), 'complete')
        self.assertEqual(await self.simulate(dict(DONE, stage='capabilities')), ('huawei_capabilities', 'other'))
        self.assertEqual(await self.simulate(DONE, code=1), ('huawei_offer', 'other'))
        self.assertEqual(await self.simulate(dict(DONE, dfile_transfer_done_received='true')), ('huawei_offer', 'other'))
        failed = dict(DONE, **worker.failure_state(TimeoutError('sensitive')))
        self.assertEqual(await self.simulate(failed), ('huawei_offer', 'timeout'))
        self.assertEqual(await self.simulate(DONE, previous={'stage': 'capabilities'}, cancel=True), 'complete')
        self.assertEqual(await self.simulate(b'{', previous=DONE, cancel=True), 'cancelled')
        self.assertEqual(await self.simulate(dict(DONE, status='receiver_declined_or_cancelled')),
                         ('huawei_offer', 'peer_declined'))

    async def test_confirmed_batch_survives_exit_or_lost_final_read(self):
        for code in (0, 1, -15):
            for final in (FULL, None, b'{'):
                with self.subTest(code=code, final=final):
                    self.assertEqual(await self.simulate(final, previous=FULL, code=code, count=2, size=3),
                                     'complete')
        first_save = dict(FULL, status='dfile_response_observed')
        self.assertEqual(await self.simulate(first_save, code=-15, count=2, size=3), 'complete')
        empty = dict(FULL, total_bytes=0, data_bytes_queued=0, file_data_sent=False)
        self.assertEqual(await self.simulate(empty, code=1, count=2, size=0), 'complete')
        self.assertEqual(await self.simulate(None, code=-15, count=2, size=3), ('waiting', 'other'))

    async def test_inconsistent_batch_overrides_cached_completion(self):
        for change in (dict(file_count=1), dict(total_bytes=2), dict(data_bytes_queued=2),
                       dict(files=[{'file_id': 1}, {'file_id': 3}]),
                       dict(batch_file_ids_done=[1]), dict(batch_file_ids_done=[1, 1]),
                       dict(batch_file_ids_queued=[1, 3]), dict(batch_file_ids_done=[True, 2]),
                       dict(dfile_done_ack_sent=False), dict(receiver_accepted=False),
                       dict(file_data_sent=False), dict(dfile_transfer_done_received=False),
                       dict(status='incomplete'), dict(status='receiver_declined_or_cancelled'),
                       dict(stage='capabilities'), dict(error_type='TimeoutError')):
            for code in (0, -15):
                with self.subTest(change=change, code=code):
                    outcome = await self.simulate(dict(FULL, **change), previous=FULL, code=code, count=2, size=3)
                    self.assertNotEqual(outcome, 'complete')
        for key in ('file_count', 'batch_file_ids_queued', 'batch_file_ids_done', 'dfile_done_ack_sent'):
            partial = FULL.copy()
            del partial[key]
            self.assertEqual(await self.simulate(partial, code=1, count=2, size=3), ('huawei_offer', 'other'))
            self.assertEqual(await self.simulate(None, previous=partial, count=2, size=3), ('huawei_offer', 'other'))

    async def test_cancel_waits_for_final_save_before_read_and_cleanup(self):
        writes = []
        def finish(output):
            worker.save_state(output, FULL)
            writes.append(output)
        progress = dict(FULL, dfile_transfer_done_received=False, batch_file_ids_done=[1])
        self.assertEqual(await self.simulate(progress, previous=progress, cancel=True,
                                             count=2, size=3, on_close=finish), 'complete')
        self.assertEqual(len(writes), 1)
        self.assertFalse(writes[0].parent.exists())
        self.assertEqual(await self.simulate(progress, previous=FULL, cancel=True,
                                             count=2, size=3), 'cancelled')

    async def test_early_snapshots_and_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'state.json'
            result = {'files': ['sensitive'], 'responses': ['sensitive']}
            for stage, phase in STAGES:
                result['stage'] = stage
                worker.save_early_progress(output, result)
                self.assertEqual(output.stat().st_mode & 0o777, 0o600)
                saved = json.loads(output.read_text())
                self.assertEqual(saved, {'stage': stage})
                self.assertEqual(await self.simulate(saved, code=-9), (phase, 'other'))
            with patch.object(worker.os, 'replace', side_effect=OSError):
                worker.save_early_progress(output, {'stage': 'auth_opening'})
            self.assertEqual(list(output.parent.iterdir()), [output])
            self.assertEqual(json.loads(output.read_text()), saved)
            result.update(worker.failure_state(ValueError('deadline sensitive')))
            worker.save_early_progress(output, result)
            saved = json.loads(output.read_text())
            self.assertEqual(saved, {'stage': 'capabilities', 'status': 'incomplete',
                                     'error_type': 'ValueError', 'error_reason': 'deadline'})
            self.assertEqual(await self.simulate(saved), ('huawei_capabilities', 'timeout'))
            worker.save_state(output, result)
            self.assertEqual(output.read_text(), json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    unittest.main()
