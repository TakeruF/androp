# SPDX-License-Identifier: GPL-3.0-only
"""PC Suite capability parsing, using only synthetic bounded replies."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from vivo_srp import CapabilityError, _check_capabilities, exchange_paired_session


def response(version=2501, supported=True, **extra):
    return json.dumps(dict(srpSupported=supported, connBaseVersionCode=version, **extra)).encode()


class VivoCapabilities(unittest.IsolatedAsyncioTestCase):
    async def rejected(self, body, *reasons):
        exchange, accepted = AsyncMock(return_value=body), Mock()
        with self.assertRaises(CapabilityError) as caught:
            await exchange_paired_session('test-only', exchange, on_capability=accepted)
        exchange.assert_awaited_once_with('/test', None)
        accepted.assert_not_called()
        self.assertEqual(caught.exception.reasons, reasons)
        self.assertNotIn('private-marker', repr(caught.exception))

    def test_canonical_numeric_forms_with_optional_single_bom(self):
        for prefix in (b'', b'\xef\xbb\xbf'):
            for version in (2501, 2600, 10000):
                for kind, code in ((version, 'vivo_cap_version_int'), (str(version), 'vivo_cap_version_text')):
                    self.assertEqual(_check_capabilities(prefix + response(kind, pcSuiteVersionCode=72000)), code)
        self.assertEqual(_check_capabilities(response().ljust(4096)), 'vivo_cap_version_int')
        self.assertEqual(_check_capabilities(response(status=200, error=None, errors=[], errorCode=0,
                                                     errorMessage='', success=True)), 'vivo_cap_version_int')

    def test_positive_envelope_fields_independently_and_together(self):
        for extra in (dict(status='ok'), dict(code='200'), dict(success=1), dict(errorCode='0'),
                      dict(status='OK', code='0'), dict(status='200'), dict(status='0'),
                      dict(status='ok', code='200', success=1, errorCode='0')):
            with self.subTest(extra=extra):
                self.assertEqual(_check_capabilities(response(**extra)), 'vivo_cap_version_int')

    async def test_success_markers_do_not_override_errors_or_capabilities(self):
        success = dict(status='ok', code='200', success=1, errorCode='0')
        for bad in (dict(status='error'), dict(status='not ok'), dict(status=False),
                    dict(code='400'), dict(code='0200'), dict(code=200.0), dict(code=False),
                    dict(errorCode='1'), dict(errorCode='00'), dict(error='private-marker'),
                    dict(errors=['private-marker']), dict(success=0), dict(success=1.0),
                    dict(success='false'), dict(errorMessage='private-marker')):
            with self.subTest(bad=bad):
                await self.rejected(response(**(success | bad)), 'vivo_cap_invalid')
        await self.rejected(response(2500, **success), 'vivo_cap_version_old')
        await self.rejected(response(supported=1, **success), 'vivo_cap_version_int', 'vivo_cap_srp_type')
        await self.rejected(response(supported=False, **success), 'vivo_cap_version_int', 'vivo_cap_srp_disabled')
        await self.rejected(response(**success)[:-1] + b',"status":"error"}', 'vivo_cap_conflict')

    async def test_missing_or_non_boolean_support(self):
        await self.rejected(b'{"connBaseVersionCode":2501}', 'vivo_cap_version_int', 'vivo_cap_srp_missing')
        await self.rejected(response('2501', False), 'vivo_cap_version_text', 'vivo_cap_srp_disabled')
        await self.rejected(response(1155, False), 'vivo_cap_version_old', 'vivo_cap_srp_disabled')
        for supported in (None, 1, 0, 'true', 'false', '1', [True], {}, 'private-marker'):
            await self.rejected(response(supported=supported), 'vivo_cap_version_int', 'vivo_cap_srp_type')

    async def test_threshold_and_invalid_version_types(self):
        await self.rejected(b'{"srpSupported":true}', 'vivo_cap_version_missing')
        for value in (0, 2499, 2500, '0', '2500'):
            await self.rejected(response(value), 'vivo_cap_version_old')
        for value in (None, True, False, 2501.0, [2501], {}, '', ' 2501', '2501 ', '2501\n',
                      '+2501', '-2501', '02501', '2501.0', '2501e0', '２５０１', '9' * 500, 'private-marker'):
            await self.rejected(response(value), 'vivo_cap_version_invalid')

    async def test_no_duplicate_claims_or_wrapped_profiles(self):
        for body in (response()[:-1] + b',"srpSupported":false}',
                     response()[:-1] + b',"connBaseVersionCode":"2501"}',
                     response(SRP_SUPPORTED=False), response(ConnBaseVersionCode='2500'),
                     response(data={'srpSupported': False}), response(result=[{'connBaseVersionCode': 2500}]),
                     b'{"data":{"connBaseVersionCode":2501,"srpSupported":true}}'):
            await self.rejected(body, 'vivo_cap_conflict')

    async def test_no_error_profiles_invalid_json_or_unbounded_body(self):
        for body in (None, [], b'', b'null', b'[]', b'[' + response() + b']', response() + response(),
                     response(errors=['private-marker']), response(error=True), response(status=500),
                     response(success=False), response(code=True), response(other=float('nan')),
                     response().ljust(4097), b'\xff' + response(), b'\xef\xbb\xbf' * 2 + response(),
                     b'[' * 1500 + b']' * 1500):
            await self.rejected(body, 'vivo_cap_invalid')
