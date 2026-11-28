import unittest

from ygo_kito.duel_baseline import outcome_statistics
from ygo_kito.validation import ContractError


class DuelBaselineStatisticsTests(unittest.TestCase):
    def test_all_attempts_stay_in_denominator(self):
        attempts = [dict(status=status, elapsed_seconds=seconds) for seconds, status in enumerate(
                    ("win", "loss", "win", "loss", "draw", "anomaly", "timeout", "loss"), 1)]
        result = outcome_statistics(attempts)
        self.assertEqual(result["attempted"], 8)
        self.assertEqual(result["win_rate"], .25)
        self.assertEqual([result[k] for k in ("win", "loss", "draw", "anomaly", "timeout")], [2, 3, 1, 1, 1])
        self.assertAlmostEqual(result["wilson_95_interval"][0], .071479212752109)
        self.assertAlmostEqual(result["wilson_95_interval"][1], .590724569689831)
        self.assertEqual(result["elapsed_seconds_median"], 4.5)

    def test_empty_and_boundary_intervals(self):
        self.assertIsNone(outcome_statistics([])["wilson_95_interval"])
        self.assertEqual(outcome_statistics([{"status": "draw", "elapsed_seconds": 1}])["wilson_95_interval"][0], 0.)
        self.assertEqual(outcome_statistics([{"status": "win", "elapsed_seconds": 1}])["wilson_95_interval"][1], 1.)

    def test_skip_is_an_invalid_result(self):
        with self.assertRaises(ContractError):
            outcome_statistics([{"status": "skip", "elapsed_seconds": 0}])
