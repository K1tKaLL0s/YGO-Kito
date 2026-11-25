"""Order 06 tests: standalone dual Construction models consuming same-task v11p preferences."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

            # Round 1: collect strictly ordered v11p pairs and update both Construction models
            with patch("ygo_kito.build_pipeline.goal_candidates", return_value=rows_for(task, decks_round1)):
                data1, info1 = trainer.collect_round_supervision(role="build_goal")
            self.assertEqual(info1["policy_source"], "host:2026-11-25-construction-v11p")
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

            # Re-collecting exact same candidates must be deduplicated cleanly (0 new pairs, 0 extra updates)
            with patch("ygo_kito.build_pipeline.goal_candidates", return_value=rows_for(task, decks_round1)):
                data_dup, info_dup = trainer.collect_round_supervision(role="build_goal")
            self.assertEqual(info_dup["new_pair_count"], 0)
            res_dup = trainer.update_from_round(data_dup, pair_keys=info_dup["pair_keys"], data_index=data_index)
            self.assertFalse(res_dup["updated"])
            self.assertEqual(res_dup["status"], "no_new_strict_quality_pairs")
            self.assertEqual(res_dup["updates"], {"build_goal": 1, "build_optimizer": 1})

            # Round 2: save/resume exact continuation parity on both live and reloaded trainers
            with patch("ygo_kito.build_pipeline.edit_candidates", return_value=rows_for(task, decks_round2)):
                data2, info2 = trainer.collect_round_supervision(role="build_optimizer", base=decks[0])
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

            # Held-out comparison against deterministic baseline runs without training
            with patch("ygo_kito.build_pipeline.goal_candidates", return_value=rows_for(task, decks_round1)):
                eval_res = trainer.evaluate_held_out()
            self.assertEqual(eval_res["scoring_profile"], "v11p")
            self.assertIsNotNone(eval_res["model_best_score"])
            self.assertIsNotNone(eval_res["baseline_best_score"])


if __name__ == "__main__":
    unittest.main()
