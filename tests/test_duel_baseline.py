import unittest

from ygo_kito.duel_baseline import outcome_statistics
from ygo_kito.validation import ContractError


class DuelBaselineStatisticsTests(unittest.TestCase):
    def test_freezing_and_reloading_preserves_independent_opponent_and_view_rng(self):
        from copy import deepcopy
        from ygo_kito.duel_baseline import _freeze_randomness, _load
        config = {"schema_version": 1, "period_id": "2022-07", "environment": {}, "native_root": "/unused",
                  "period_workspace": "/unused", "case_seconds": 3, "max_decisions": 10, "seeds": [1, 2, 3, 4],
                  "bot_runtime": dict.fromkeys(("installed_root", "workspace", "audit_path", "audit_sha256", "mono")),
                  "actor": {"deck": {"main": [1], "extra": [], "side": []}, "policy": "visible-effects-first-v1"},
                  "opponents": [{"opponent_id": "ice-example", "executor_id": "fixture",
                                 "deck": {"main": [2], "extra": [], "side": []}}]}
        frozen = _freeze_randomness(config)
        self.assertNotIn("case_randomness", config)
        _load(frozen)
        self.assertEqual(_freeze_randomness(deepcopy(frozen)), frozen)
        for key, value in (("bot_seed", -1), ("selection_key", "unbound")):
            invalid = deepcopy(frozen)
            invalid["case_randomness"][2][key] = value
            with self.assertRaises(ContractError):
                _load(invalid)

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
