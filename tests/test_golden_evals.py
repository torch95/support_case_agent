"""Regression test executing the golden evaluation dataset."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from evals.run_evals import run_suite  # noqa: E402


class GoldenEvalsTest(unittest.TestCase):
    def test_golden_dataset_meets_regression_threshold(self) -> None:
        report = run_suite()
        self.assertGreaterEqual(report["total"], 10)
        self.assertTrue(
            report["threshold_met"],
            f"Golden eval regression failure: {report}",
        )
        self.assertEqual(report["failed"], 0)


if __name__ == "__main__":
    unittest.main()
