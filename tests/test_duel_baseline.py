import unittest

from ygo_kito.duel_baseline import outcome_statistics
from ygo_kito.validation import ContractError


class DuelBaselineStatisticsTests(unittest.TestCase):
    def test_cli_reuses_the_recorded_mode_and_requires_the_private_streams(self):
        import io
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from scripts import duel_baseline as cli

        config = {"case_randomness": [{"selection_key": "f" * 32, "bot_seed": 7}]}
        with TemporaryDirectory() as directory:
            plan_path = Path(directory) / "plan.json"
            output = Path(directory) / "next"
            args = ["duel_baseline.py", "--frozen-plan", str(plan_path), "--output", str(output)]
            for kind, entry in (("locked-ice-windbot-host-bo3-v1", "run_host_bo3"),
                                ("locked-ice-windbot-baseline-v1", "run_baseline")):
                plan = {"kind": kind, "config": config}
                plan_path.write_text(json.dumps(plan), encoding="utf-8")
                result = dict(verified=True, game_count=2, host_sideboard_verified=True,
                              client_active_sideboard_qualified=False, elapsed_seconds=1, plan_sha256="checked")
                with patch("sys.argv", args), patch("sys.stdout", new_callable=io.StringIO), patch.object(cli, entry, return_value=result) as run:
                    self.assertEqual(cli.main(), 0)
                self.assertEqual(run.call_args.args, (config, output))
                self.assertEqual(run.call_args.kwargs["frozen_plan"], plan)
            plan_path.write_text(json.dumps({"kind": kind, "config": {}}), encoding="utf-8")
            with patch("sys.argv", args), patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
                cli.main()

    def test_frozen_plan_binds_resources_independently_of_worker_count(self):
        from ygo_kito.duel_baseline import _verify_frozen_plan
        plan = {"native_receipt_sha256": "same-native", "config": {"seeds": [3, 5]}}
        _verify_frozen_plan(plan, dict(plan, worker_count=2))
        with self.assertRaisesRegex(ContractError, "differ from the frozen plan"):
            _verify_frozen_plan(plan, dict(plan, native_receipt_sha256="changed-native"))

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
