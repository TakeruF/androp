# SPDX-License-Identifier: GPL-3.0-only
"""Run the real Lyra receipt paths with synthetic decisions and temporary files.

Use the in-memory transfer fixtures, including their publication and reply
assertions. A stale ID must leave the receiver waiting, whereas a malformed
completion must fail. Neither outcome can be represented by a boolean alone.
"""
from pathlib import Path
import sys
import unittest


def main():
    tests = Path(__file__).resolve().parents[3] / "tests"
    sys.path.insert(0, str(tests))
    import test_lyra_receipt_compat as receipts
    import test_lyra_reoffer as reoffer

    loader = unittest.defaultTestLoader
    # Receipts drives receive_files and send_files through a real decision,
    # encrypted chunks and a verified save, including version-specific acks.
    groups = (
        ("ID correlation", loader.loadTestsFromTestCase(receipts.Correlation)),
        ("Receive and send", loader.loadTestsFromTestCase(receipts.Receipts)),
        ("After a document re-offer", unittest.TestSuite(reoffer.Receive(name) for name in (
            "test_stale_completion_cannot_take_over_after_repeat",
            "test_stale_completion_does_not_extend_receipt_deadline",
            "test_wrong_completion_job_or_late_offer_discards_stage",
            "test_repeat_does_not_change_final_id_or_mask_cancellation",
            "test_repeat_then_completion_between_files_waits_for_both",
            "test_visibility_and_route_rechecked_before_publish",
        ))),
    )
    suite = unittest.TestSuite()
    for label, group in groups:
        count = group.countTestCases()
        if not count:
            raise RuntimeError(f"{label}: no checks found")
        print(f"{label}: {count}")
        suite.addTests(group)
    result = unittest.TextTestRunner(stream=sys.stdout).run(suite)
    return 0 if result.wasSuccessful() and not result.skipped else 1


if __name__ == "__main__":
    sys.exit(main())
