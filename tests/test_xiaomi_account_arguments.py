# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the Xiaomi runtime hook without loading the engine or account code."""
import builtins
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


WORKER = Path(__file__).resolve().parents[1] / 'scripts/research/xiaomi-beta/worker.py'
ACCOUNT = '--xiaomi-account'


class XiaomiAccountArguments(unittest.TestCase):
    def check_hook(self, args, expected_exit, *, account=True, helper=False):
        runtime = SimpleNamespace(argv=['anDropEngine', *args], exit=sys.exit, platform='darwin', frozen=True)
        if account is not None:
            runtime._androp_xiaomi_account_beta = account
        main = Mock(return_value=0)
        imports = []

        def load(name, *_):
            imports.append(name)
            return {'sys': runtime, 'xiaomi_link': SimpleNamespace(main=main)}[name]

        # A normal return from the runtime hook hands control to the engine.
        scope = {'__builtins__': dict(vars(builtins), __import__=load)}
        code = compile(WORKER.read_bytes(), str(WORKER), 'exec')
        if expected_exit is None:
            exec(code, scope)
        else:
            with self.assertRaises(SystemExit) as stopped:
                exec(code, scope)
            self.assertEqual(stopped.exception.code, expected_exit)
        self.assertEqual(imports, ['sys', 'xiaomi_link'] if helper else ['sys'])
        if helper:
            main.assert_called_once_with()
        else:
            main.assert_not_called()

    def test_account_requires_exact_flag_and_bundled_opt_in(self):
        self.check_hook([ACCOUNT], 0, helper=True)
        for account in (None, False, 1):
            with self.subTest(account=account):
                self.check_hook([ACCOUNT], 2, account=account)

    def test_invalid_account_arguments_stop_before_helper_or_engine(self):
        for args in ([ACCOUNT + '=1'], [ACCOUNT + '='], [ACCOUNT + '==1'],
                     [ACCOUNT, ACCOUNT], [ACCOUNT, '1'], ['extra', ACCOUNT + '=1'],
                     [ACCOUNT + '=1', ACCOUNT], [ACCOUNT, '--xiaomi-offline-check'],
                     ['--xiaomi-linked-engine', ACCOUNT], [ACCOUNT + '=', '--xiaomi-binding-offline-check']):
            for account in (True, None):
                with self.subTest(args=args, account=account):
                    self.check_hook(args, 2, account=account)

    def test_unrelated_invocations_continue(self):
        for args in ([], ['--huawei-check'], ['--xiaomi-account-other=1'], ['--other=' + ACCOUNT]):
            for account in (True, None):
                with self.subTest(args=args, account=account):
                    self.check_hook(args, None, account=account)


if __name__ == '__main__':
    unittest.main()
