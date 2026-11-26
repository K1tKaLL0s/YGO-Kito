"""Order 06 tests: standalone dual Construction models consuming same-task v11p preferences."""
from copy import deepcopy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ygo_kito.build_contracts import BuildTask, DeckParts, digest
from ygo_kito.construction_standalone_training import (
    CPU_BUILD_MODEL_CONFIG,
    GPU_BUILD_MODEL_CONFIG,
    StandaloneConstructionTrainer,
)
from ygo_kito.data_isolation import DataIndex
from ygo_kito.duel_model import parameter_digest
from tests.test_construction_functional_flow import fixture as functional_fixture, reviewed
from tests.test_construction_layer_flow import rows_for


class Order06StandaloneConstructionTrainingTests(unittest.TestCase):
    def test_gpu_config_and_dual_role_preference_update_dedup_and_resume(self):
        self.assertEqual(GPU_BUILD_MODEL_CONFIG.width, 128)
        self.assertEqual(GPU_BUILD_MODEL_CONFIG.card_width, 64)
        self.assertEqual(GPU_BUILD_MODEL_CONFIG.layers, 2)
        self.assertEqual(GPU_BUILD_MODEL_CONFIG.feedforward, 512)
        self.assertEqual(GPU_BUILD_MODEL_CONFIG.max_tokens, 256)

        task, assets, _, _, decks, _ = functional_fixture()
        assets.receipt.setdefault("source_commits", {"fixture": "order06"})
        decks_round1 = [decks[0], decks[1], decks[2]]
        decks_round2 = [decks[0], decks[1], decks[3]]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trainer = StandaloneConstructionTrainer(
                task,
                assets,
                config=CPU_BUILD_MODEL_CONFIG,
                device="cpu",
                scoring_profile="v11p",
                batches=10,
                quality_evidence_factory=reviewed,
            )
            self.assertEqual(
                {p.data_ptr() for p in trainer.trainer.models["build_goal"].parameters()}
                & {p.data_ptr() for p in trainer.trainer.models["build_optimizer"].parameters()},
                set(),
            )

            data_index = DataIndex(tmp_path / "data-index")
            ckpt_dir = tmp_path / "ckpts"

            # Round 1: real construction_cycle (effect_draft -> build_axis_skeleton -> optimizer_draft_completion)
            with patch("ygo_kito.build_pipeline.goal_candidates", return_value=rows_for(task, decks_round1)):
                data1, info1 = trainer.collect_round_supervision()
            self.assertEqual(info1["policy_source"], "host:2026-11-25-construction-v11p")
            self.assertTrue(info1["initial_draft"])
            self.assertEqual(info1["cycle_iteration"], 1)
            self.assertEqual(info1["generator"], "optimizer_draft_completion")
            self.assertGreaterEqual(info1["new_pair_count"], 1)
            self.assertIsNotNone(data1)

            before_hashes = {r: parameter_digest(m) for r, m in trainer.trainer.models.items()}
            res1 = trainer.update_from_round(data1, pair_keys=info1["pair_keys"], data_index=data_index)
            self.assertTrue(res1["updated"])
            self.assertEqual(res1["updates"], {"build_goal": 1, "build_optimizer": 1})
            for receipt in res1["step_receipts"]:
                self.assertGreater(receipt["changed_parameter_elements"], 0)
                self.assertGreater(receipt["head_delta_l2"], 0.0)
                self.assertNotEqual(receipt["before_sha256"], receipt["after_sha256"])
                self.assertNotEqual(before_hashes[receipt["role"]], receipt["after_sha256"])

            trainer.save_standalone_checkpoint(ckpt_dir, "round-1")

            # Iteration 2 stays in Cycle 0 (edit_candidates with advanced candidate_cursor);
            # identical decks are deduplicated cleanly (0 new pairs, 0 extra updates).
            with patch("ygo_kito.build_pipeline.edit_candidates", return_value=rows_for(task, decks_round1)):
                data_dup, info_dup = trainer.collect_round_supervision()
            self.assertFalse(info_dup["initial_draft"])
            self.assertEqual(info_dup["cycle_index"], 0)
            self.assertEqual(info_dup["cycle_iteration"], 2)
            self.assertGreater(info_dup["candidate_cursor"], info1["candidate_cursor"])
            self.assertEqual(info_dup["new_pair_count"], 0)
            res_dup = trainer.update_from_round(data_dup, pair_keys=info_dup["pair_keys"], data_index=data_index)
            self.assertFalse(res_dup["updated"])
            self.assertEqual(res_dup["status"], "no_new_strict_quality_pairs")
            self.assertEqual(res_dup["updates"], {"build_goal": 1, "build_optimizer": 1})

            # Iteration 3 in Cycle 0: collect new strict pairs via edit_candidates and verify save/resume parity
            with patch("ygo_kito.build_pipeline.edit_candidates", return_value=rows_for(task, decks_round2)):
                data2, info2 = trainer.collect_round_supervision()
            self.assertEqual(info2["cycle_index"], 0)
            self.assertEqual(info2["cycle_iteration"], 3)
            self.assertGreaterEqual(info2["new_pair_count"], 1)

            reloaded = StandaloneConstructionTrainer.load_standalone_checkpoint(ckpt_dir, "round-1", assets, device="cpu")
            self.assertEqual(reloaded.round_cursor, 1)
            self.assertEqual(reloaded.seen_pair_keys, set(info1["pair_keys"]))

            live_step = trainer.update_from_round(data2, pair_keys=info2["pair_keys"], data_index=data_index)
            reloaded_index = DataIndex(tmp_path / "data-index-reloaded")
            reloaded_step = reloaded.update_from_round(data2, pair_keys=info2["pair_keys"], data_index=reloaded_index)
            self.assertEqual(live_step["step_receipts"], reloaded_step["step_receipts"])
            for role in ("build_goal", "build_optimizer"):
                self.assertEqual(
                    parameter_digest(trainer.trainer.models[role]),
                    parameter_digest(reloaded.trainer.models[role]),
                )

            # Held-out comparison via construction_cycle against deterministic baseline without training
            with patch("ygo_kito.build_pipeline.goal_candidates", return_value=rows_for(task, decks_round1)):
                eval_res = trainer.evaluate_held_out()
            self.assertEqual(eval_res["scoring_profile"], "v11p")
            self.assertIsNotNone(eval_res["model_best_score"])
            self.assertIsNotNone(eval_res["baseline_best_score"])

    def test_multi_chunk_frontier_portable_weights_and_pairwise_accuracy(self):
        task, assets, _, _, decks, _ = functional_fixture()
        raw_task = task.to_dict()
        raw_task["candidate_budget"] = 6
        task = BuildTask.from_dict(raw_task)
        assets.receipt.setdefault("source_commits", {"fixture": "order06-portable"})
        core_minus_4 = tuple(c for c in range(5, 16) for _ in range(3)) + (4, 4)
        extra_decks = [
            DeckParts(tuple(sorted((1, 1) + core_minus_4 + (2,) * count + (3,) * (3 - count))))
            for count in (2, 3)
        ]
        many_decks = list(decks) + extra_decks
        self.assertEqual(len(many_decks), 6)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trainer = StandaloneConstructionTrainer(
                task,
                assets,
                config=CPU_BUILD_MODEL_CONFIG,
                device="cpu",
                scoring_profile="v11p",
                batches=20,
                quality_evidence_factory=reviewed,
            )
            data_index = DataIndex(tmp_path / "data-index")
            with patch("ygo_kito.build_pipeline.goal_candidates", return_value=rows_for(task, many_decks)):
                data1, info1 = trainer.collect_round_supervision(max_pairs=16)
            extra = info1.get("extra_pairs", ())
            self.assertGreater(info1["new_pair_count"], 8)
            self.assertEqual(len(data1["pairs"]), 8)
            self.assertEqual(len(data1["pairs"]) + len(extra), info1["new_pair_count"])

            res1 = trainer.update_from_round(
                data1,
                pair_keys=info1["pair_keys"],
                data_index=data_index,
                extra_pairs=extra,
            )
            self.assertTrue(res1["updated"])
            self.assertGreaterEqual(res1["chunks_applied"], 2)
            self.assertEqual(trainer.round_cursor, res1["chunks_applied"])

            # Verify pairwise evaluation works on collected pairs
            all_pairs = list(data1["pairs"]) + list(extra)
            pw = trainer.evaluate_pairwise_accuracy(all_pairs)
            self.assertEqual(pw["pair_count"], len(all_pairs))
            self.assertIsNotNone(pw["accuracy"])

            # Explicit-base frontier exhaustion path still works alongside construction_cycle
            with patch("ygo_kito.build_pipeline.edit_candidates", return_value=rows_for(task, many_decks)):
                data_opt, info_opt = trainer.collect_round_supervision(
                    role="build_optimizer",
                    base=trainer.incumbent_deck,
                    max_pairs=64,
                )
            if info_opt["new_pair_count"] > 0:
                trainer.update_from_round(
                    data_opt,
                    pair_keys=info_opt["pair_keys"],
                    data_index=data_index,
                    extra_pairs=info_opt.get("extra_pairs", ()),
                )
            with patch("ygo_kito.build_pipeline.edit_candidates", return_value=rows_for(task, many_decks)):
                data_empty, info_empty = trainer.collect_round_supervision(
                    role="build_optimizer",
                    base=trainer.incumbent_deck,
                    max_pairs=64,
                )
            self.assertEqual(info_empty["new_pair_count"], 0)
            next_base = trainer.select_next_base()
            self.assertIsNotNone(next_base)
            self.assertNotEqual(next_base, trainer.incumbent_deck)

            # Verify cross-host portable weight export & reload with digest validation
            pw_latest = trainer.evaluate_pairwise_accuracy(all_pairs)
            portable_path = tmp_path / "portable.pt"
            trainer.export_portable_weights(portable_path, metadata={"tag": "unit-test"})
            restored = StandaloneConstructionTrainer.load_portable_weights(portable_path, assets, device="cpu")
            self.assertEqual(restored.round_cursor, trainer.round_cursor)
            self.assertEqual(dict(restored.trainer.updates), dict(trainer.trainer.updates))
            for role in ("build_goal", "build_optimizer"):
                self.assertEqual(
                    parameter_digest(trainer.trainer.models[role]),
                    parameter_digest(restored.trainer.models[role]),
                )
            self.assertEqual(restored.evaluate_pairwise_accuracy(all_pairs), pw_latest)

    def test_s5_reference_gate_80pct_threshold_and_three_stage_hints(self):
        task, assets, _, _, decks, base_policy = functional_fixture()
        assets.receipt.setdefault("source_commits", {"fixture": "order06-s5ref"})
        ref_deck = decks[3]
        ref_sha = digest(ref_deck.to_dict())
        low_decks = [decks[0]]
        pass_decks = [decks[0], decks[3]]

        policy_with_ref = deepcopy(base_policy)
        policy_with_ref["pass"] = {
            "mode": "reference_ratio",
            "minimum_reference_ratio": 0.8,
            "reference": {
                "reference_id": "fixture-ref-1",
                "deck_sha256": ref_sha,
                "source": "fixture-ref",
            },
        }
        reference_obj = {
            "reference_id": "fixture-ref-1",
            "source": "fixture-ref",
            "environment": deepcopy(task.environment),
            "deck": ref_deck.to_dict(),
        }

        raw_req = task.to_dict()
        raw_req["task_id"] = "formal-test-s5ref"
        task = BuildTask.from_dict(raw_req)
        req_payload = {
            "text": "请构筑一套2207环境下的珠泪卡组，我希望这套卡组有足够的竞技实力。",
            "period_id": "2022-07",
            "theme": "tearlaments",
            "objective": "competitive",
        }
        trainer = StandaloneConstructionTrainer(
            task,
            assets,
            config=CPU_BUILD_MODEL_CONFIG,
            device="cpu",
            scoring_profile="legacy",
            batches=10,
            quality_evidence_factory=reviewed,
            construction_request=req_payload,
        )
        self.assertTrue(trainer.task.task_id.startswith("formal-"))
        self.assertEqual(trainer.construction_request, req_payload)

        with patch(
            "ygo_kito.construction_standalone_training.host_construction_quality",
            side_effect=lambda *a, **kw: (deepcopy(policy_with_ref), deepcopy(reference_obj)),
        ):
            stages = []
            for round_idx in range(1, 5):
                with patch("ygo_kito.build_pipeline.goal_candidates", return_value=rows_for(task, low_decks)), \
                     patch("ygo_kito.build_pipeline.edit_candidates", return_value=rows_for(task, low_decks)):
                    data_r, info_r = trainer.collect_round_supervision()
                gate_r = info_r["s5_gate"]
                self.assertEqual(info_r["cycle_iteration"], round_idx)
                self.assertEqual(info_r["initial_draft"], round_idx == 1)
                self.assertEqual(gate_r["mode"], "reference_ratio")
                self.assertEqual(gate_r["reference_id"], "fixture-ref-1")
                self.assertGreater(gate_r["reference_score"], 0.0)
                self.assertNotEqual(gate_r["gate_status"], "passed")
                self.assertNotIn(ref_sha, trainer.candidate_archive)
                self.assertEqual(data_r["pairs"], [])
                stages.append((gate_r["reference_hint"] or {}).get("stage"))

            self.assertEqual(stages, [None, "main_axis", "secondary_axes", "generic"])

            # Propose candidate meeting >= 80% reference threshold and confirm S5 passes & resets counter
            with patch("ygo_kito.build_pipeline.edit_candidates", return_value=rows_for(task, pass_decks)):
                data_pass, info_pass = trainer.collect_round_supervision()
            gate_pass = info_pass["s5_gate"]
            self.assertEqual(gate_pass["gate_status"], "passed")
            self.assertEqual(gate_pass["consecutive_below_reference"], 0)
            self.assertIsNone(gate_pass["reference_hint"])
            self.assertGreaterEqual(gate_pass["ratio_to_reference"], 0.8)
            self.assertEqual(trainer.best_admitted_deck, ref_deck)
            self.assertIsNotNone(trainer._reference_meta)

            # force_new_cycle starts a fresh exploration cycle cleanly
            with patch("ygo_kito.build_pipeline.goal_candidates", return_value=rows_for(task, pass_decks)):
                _, info_next_cycle = trainer.collect_round_supervision(force_new_cycle=True)
            self.assertEqual(info_next_cycle["cycle_index"], 1)
            self.assertEqual(info_next_cycle["cycle_iteration"], 1)
            self.assertTrue(info_next_cycle["initial_draft"])


if __name__ == "__main__":
    unittest.main()
