"""Tests for G1 hard rules, Gravekeeper 2->1 counterfactual, OPT/lock/negation, and cross-deck compat."""
import pathlib
import sys
import unittest

WORKTREE_ROOT = pathlib.Path(__file__).resolve().parents[2]
MOD_SRC = WORKTREE_ROOT / "axis_cognition/src"
if str(MOD_SRC) not in sys.path:
    sys.path.insert(0, str(MOD_SRC))

from axis_cognition.contracts import QuantityState  # noqa: E402
from axis_cognition.facts_and_index import CardFactStore  # noqa: E402
from axis_cognition.hard_rules import (  # noqa: E402
    check_deck_compatibility,
    check_state_readiness,
    check_unit_completeness,
    evaluate_gravekeeper_spiritualist_counterfactual,
)


class HardRulesAndCounterfactualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cand1 = WORKTREE_ROOT / "axis_cognition/migrated_resources/databases"
        cand2 = WORKTREE_ROOT / "resources/databases"
        db_dir = cand1 if cand1.exists() else cand2
        cls.store = CardFactStore(
            db_dir / "cards.cdb",
            db_dir / "effect-blocks-v1.sqlite3",
            db_dir / "lflist.conf",
        )

    def test_gravekeeper_2_to_1_counterfactual(self):
        inv = {"card:58657303": 2, "card:47355498": 3}
        pos = evaluate_gravekeeper_spiritualist_counterfactual(
            spiritualist_allocated=2,
            other_gk_allocated=0,
            deck_inventory=inv,
            state_accessible={"card:spiritualist": 1, "group:gravekeeper_materials": 2},
        )
        neg = evaluate_gravekeeper_spiritualist_counterfactual(
            spiritualist_allocated=1,
            other_gk_allocated=0,
            deck_inventory=inv,
            state_accessible={"card:spiritualist": 1, "group:gravekeeper_materials": 2},
        )
        self.assertTrue(pos["fusion_material_satisfied"])
        self.assertFalse(neg["fusion_material_satisfied"])
        self.assertEqual(neg["unit_completeness"]["status"], "infeasible")

    def test_state_readiness_handles_unknown_vs_negated_opt_facedown(self):
        q_unk = QuantityState(unit_required={"card:1": 1}, unit_allocated={"card:1": 1}, state_accessible=None)
        self.assertEqual(check_state_readiness(quantities=q_unk).status, "unknown")

        q_ok = QuantityState(
            unit_required={"card:1": 1},
            unit_allocated={"card:1": 1},
            state_accessible={"card:1": 1},
            reserved_resources={"card:1": 0},
        )
        self.assertEqual(check_state_readiness(quantities=q_ok).status, "feasible")
        self.assertEqual(check_state_readiness(quantities=q_ok, state_flags={"target_negated": True}).status, "infeasible")
        self.assertEqual(check_state_readiness(quantities=q_ok, state_flags={"opt_already_used": True}).status, "infeasible")
        self.assertEqual(
            check_state_readiness(quantities=q_ok, state_flags={"requires_face_up": True, "is_face_down": True}).status,
            "infeasible",
        )

    def test_banlist_and_lock_conflicts_zero_illegal_pass(self):
        # 81439173 (Foolish Burial) is limited to 1 in 2026.10 lflist.conf; 55144522 (Pot of Greed) is banned (0)
        q_ban = QuantityState(
            unit_required={"card:81439173": 1},
            unit_allocated={"card:81439173": 1},
            deck_inventory={"card:81439173": 3},
        )
        v_ban = check_deck_compatibility(quantities=q_ban, unit_members=("card:81439173",), store=self.store)
        self.assertEqual(v_ban.status, "infeasible")

        q_forb = QuantityState(
            unit_required={"card:55144522": 1},
            unit_allocated={"card:55144522": 1},
            deck_inventory={"card:55144522": 1},
        )
        v_forb = check_deck_compatibility(quantities=q_forb, unit_members=("card:55144522",), store=self.store)
        self.assertEqual(v_forb.status, "infeasible")

        q_lock = QuantityState(
            unit_required={"card:26202165": 1},
            unit_allocated={"card:26202165": 1},
            deck_inventory={"card:26202165": 1},
        )
        v_lock = check_deck_compatibility(
            quantities=q_lock,
            unit_members=("card:26202165",),
            store=self.store,
            unit_locks=("macro_cosmos_banish_replacement",),
            deck_locks=("send_to_grave_cost",),
        )
        self.assertEqual(v_lock.status, "infeasible")


if __name__ == "__main__":
    unittest.main()
