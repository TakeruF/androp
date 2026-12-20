# SPDX-License-Identifier: GPL-3.0-only
import json
import unittest
from types import SimpleNamespace

from scripts.research.union_lab_observer import BASE, LabPass, UNION_UUID


def fixture(primary, response):
    mi = primary == '011e'
    first = b'AB' + bytes(4) if mi else b'AB12CD'
    second = bytes(8) + b'AB' if mi else b'01234567CD'
    return {BASE.format(primary): first, BASE.format(response): second + b'anDropLab'.ljust(16, b'\0') + b'\1'}


class LabObserverTests(unittest.TestCase):
    def test_matches_six_records_without_exporting_values(self):
        report = LabPass()
        for code in ('011e', '0314', '038c'):
            for model in ('0000', 'ffff'):
                report.observe([UNION_UUID], fixture(code, model))
        result = report.summary()
        self.assertEqual(result['pairs'], {
            'xiaomi-0000': 'xiaomi', 'xiaomi-FFFF': 'xiaomi',
            'vivo-0000': 'full', 'vivo-FFFF': 'full',
            'honor-0000': 'full', 'honor-FFFF': 'full',
        })
        for private in ('AB12CD', 'anDropLab', '01234567CD'):
            self.assertNotIn(private, json.dumps(result))

    def test_partial_and_conflicting_callbacks_never_merge(self):
        report = LabPass()
        values = fixture('038c', '0000')
        for key, value in values.items():
            report.observe([UNION_UUID], {key: value})
        report.observe([UNION_UUID], {**values, **fixture('0314', 'ffff')})
        report.observe([], values)
        self.assertEqual(report.summary()['pairsWithoutUUID'], ['honor-0000'])
        self.assertEqual(report.summary()['pairs'], {})

    def test_ambient_and_different_patterns(self):
        report = LabPass()
        self.assertFalse(report.summary()['anyCallback'])
        report.receive(None, SimpleNamespace(service_uuids=[], service_data={}))
        self.assertTrue(report.summary()['anyCallback'])
        self.assertFalse(report.summary()['unionUUID'])
        for primary in ['011e', '0314', '038c']:
            data = fixture(primary, '0000')
            data[BASE.format(primary)] = b'123456'
            report.observe([UNION_UUID], data)
        self.assertEqual(report.summary()['pairs'], {})
