"""Tests for Plan A/B/C inductive models, unknown-masked loss, and formal-training CLI guard."""
import pathlib
import sys
import tempfile
import unittest

import torch

WORKTREE_ROOT = pathlib.Path(__file__).resolve().parents[2]
MOD_SRC = WORKTREE_ROOT / "axis_cognition/src"
if str(MOD_SRC) not in sys.path:
    sys.path.insert(0, str(MOD_SRC))

from axis_cognition.contracts import QuantityState, SampleRecord  # noqa: E402
from axis_cognition.facts_and_index import CardFactStore, PredicateInvertedIndex  # noqa: E402
from axis_cognition.losses_and_training import (  # noqa: E402
    FormalTrainingGuardError,
    masked_bce_with_logits,
    train_stage,
)
from axis_cognition.models import (  # noqa: E402
    FixedTwoHopGNN,
    ModelArchConfig,
    ResidualInductiveGraphEncoder,
    RuleHeuristicScorer,
    build_v132_graph_tensors,
)


class ModelsAndTrainingSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cand1 = WORKTREE_ROOT / "axis_cognition/migrated_resources/databases"
        cand2 = WORKTREE_ROOT / "resources/databases"
        db_dir = cand1 if cand1.exists() else cand2
        cls.store = CardFactStore(db_dir / "cards.cdb", db_dir / "effect-blocks-v1.sqlite3", db_dir / "lflist.conf")
        cls.pred = PredicateInvertedIndex(cls.store)

    def _sample(self, cid_a=26202165, cid_b=81439173):
        return SampleRecord(
            schema_version="1.3.2",
            sample_id="model_test_1",
            source_group_id="g_model",
            split="train",
            source_type="historical_mechanism",
            as_of="2026-11-01",
            versions={"format": "OCG", "banlist": "2026.10"},
            query={
                "task_mode": "open_discovery",
                "scope": "deck_only",
                "goal": None,
                "deck": {"main": [cid_a, cid_b], "extra": []},
                "quantities": QuantityState(deck_inventory={f"card:{cid_a}": 1, f"card:{cid_b}": 1}).to_dict(),
            },
            candidate_generation={
                "natural_candidates": [
                    {
                        "candidate_id": "cand:test1",
                        "derived_function": "search",
                        "members": [f"card:{cid_a}", f"card:{cid_b}"],
                        "unit_required": {f"card:{cid_a}": 1, f"card:{cid_b}": 1},
                        "unit_allocated": {f"card:{cid_a}": 1, f"card:{cid_b}": 1},
                        "score_prior": 0.6,
                    }
                ]
            },
            supervision={
                "targets": [
                    {
                        "target_id": "t1",
                        "goal": "search",
                        "path_validity": "feasible",
                        "mechanism_feasibility": "feasible",
                        "verified_route_members": [f"card:{cid_a}", f"card:{cid_b}"],
                        "hard_requirements": {f"card:{cid_a}": 1, f"card:{cid_b}": 1},
                        "allowed_candidate_refs": ["cand:test1"],
                        "relations": [
                            {"source": f"card:{cid_a}", "target": f"card:{cid_b}", "relation_type": "supply_demand", "status": "feasible"}
                        ],
                    }
                ]
            },
        ).to_dict()

    def test_zero_card_id_embedding_and_inductive_forward(self):
        s = self._sample()
        g = build_v132_graph_tensors(s, self.store, self.pred)
        m_b = FixedTwoHopGNN(hidden_dim=32)
        m_c = ResidualInductiveGraphEncoder(ModelArchConfig(hidden_dim=32, num_layers=3))
        # Assert no nn.Embedding in either model
        self.assertFalse(any(isinstance(m, torch.nn.Embedding) for m in m_b.modules()))
        self.assertFalse(any(isinstance(m, torch.nn.Embedding) for m in m_c.modules()))

        out_b = m_b.forward_sample(g)
        out_c = m_c.forward_sample(g)
        self.assertEqual(out_b["cand_logits"].shape, (1,))
        self.assertEqual(out_c["cand_logits"].shape, (1,))

        plan_a = RuleHeuristicScorer(self.store, self.pred)
        self.assertEqual(plan_a.parameter_count, 0)
        res_a = plan_a.score_sample(s)
        self.assertEqual(len(res_a["candidates"]), 1)

    def test_unknown_masking_in_loss(self):
        logits = torch.tensor([2.0, -2.0, 10.0])
        targets = torch.tensor([1.0, 0.0, 0.0])
        mask = torch.tensor([True, True, False])  # 3rd cell is unknown -> masked out
        loss, k_cnt, u_cnt = masked_bce_with_logits(logits, targets, mask)
        self.assertEqual(k_cnt, 2)
        self.assertEqual(u_cnt, 1)
        self.assertLess(loss.item(), 0.2)

    def test_formal_training_guard_refuses_without_confirm(self):
        s = self._sample()
        n_cache = pathlib.Path(r"N:\YGO-Kito\.cache")
        tmp_root = (n_cache / "axis-cognition-test-tmp") if n_cache.exists() else None
        if tmp_root is not None:
            tmp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp_root) as d:
            with self.assertRaises(FormalTrainingGuardError):
                train_stage(
                    stage="s1",
                    arch="plan_c_residual_inductive",
                    train_samples=[s],
                    dev_samples=[s],
                    store=self.store,
                    predicate_index=self.pred,
                    out_dir=pathlib.Path(d),
                    mode="formal",
                    confirm_formal_training=False,
                )


if __name__ == "__main__":
    unittest.main()
