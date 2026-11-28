"""Tests for v1.3.2 contracts, 5-quantity independence, task-mode isolation, and supervision invariance."""
import pathlib
import sys
import unittest

MOD_SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
if str(MOD_SRC) not in sys.path:
    sys.path.insert(0, str(MOD_SRC))

from axis_cognition.contracts import (  # noqa: E402
    AxisContractError,
    EventRecord,
    LayeredVerdict,
    QuantityState,
    SampleRecord,
    TriStateEvidence,
)
from axis_cognition.input_isolation import (  # noqa: E402
    IsolationViolationError,
    project_natural_input,
    verify_supervision_invariance,
)


class ContractsAndIsolationTests(unittest.TestCase):
    def _sample_open(self):
        return SampleRecord(
            schema_version="1.3.2",
            sample_id="s_open_1",
            source_group_id="g_test",
            split="train",
            source_type="historical_mechanism",
            as_of="2026-11-01",
            versions={"format": "OCG", "banlist": "2026.10"},
            query={
                "task_mode": "open_discovery",
                "scope": "deck_only",
                "goal": None,
                "deck": {"main": [100, 200], "extra": []},
                "quantities": {"deck_inventory": {"card:100": 2, "card:200": 2}},
            },
            candidate_generation={"natural_candidates": [{"candidate_id": "cand:1", "members": ["card:100", "card:200"]}]},
            supervision={
                "target_set_ref": "tset:1",
                "targets": [
                    {
                        "target_id": "t1",
                        "goal": "search",
                        "path_validity": "feasible",
                        "mechanism_feasibility": "feasible",
                        "verified_route_members": ["card:100", "card:200"],
                        "hard_requirements": {"card:100": 1, "card:200": 1},
                        "allowed_candidate_refs": ["cand:1"],
                    }
                ],
                "evidence_refs": ["ev:1"],
                "scope_exhaustive": False,
            },
        )

    def test_five_quantities_none_not_coerced_to_zero(self):
        q = QuantityState(
            unit_required={"card:1": 2},
            unit_allocated={"card:1": 1},
            deck_inventory={"card:1": 3},
            state_accessible=None,
            reserved_resources=None,
        )
        d = q.to_dict()
        self.assertIsNone(d["state_accessible"])
        self.assertIsNone(d["reserved_resources"])
        self.assertEqual(d["unit_required"]["card:1"], 2)
        self.assertEqual(d["unit_allocated"]["card:1"], 1)
        self.assertEqual(d["deck_inventory"]["card:1"], 3)

    def test_tristate_evidence_validation(self):
        with self.assertRaises(AxisContractError):
            TriStateEvidence(status="feasible", evidence_refs=())
        with self.assertRaises(AxisContractError):
            TriStateEvidence(status="infeasible")
        with self.assertRaises(AxisContractError):
            TriStateEvidence(status="unknown")
        ok = TriStateEvidence(status="unknown", unknown_reason="budget_exhausted")
        self.assertEqual(ok.status, "unknown")

    def test_non_move_event_forbids_move_locations(self):
        with self.assertRaises(AxisContractError):
            EventRecord(
                seq_id=1, action_id="a1", parent_event_id=None, turn=1, phase="MAIN1",
                chain_idx=1, event_type="CHAIN_NEGATED", card_code=123, card_instance_id="c1",
                from_loc={"zone": "HAND"},
            )

    def test_open_discovery_rejects_goal_or_supervision_leak(self):
        s = self._sample_open().to_dict()
        s["query"]["goal"] = "search"
        with self.assertRaises(IsolationViolationError):
            project_natural_input(s)

        s2 = self._sample_open().to_dict()
        s2["query"]["gold_members"] = ["card:100"]
        with self.assertRaises(IsolationViolationError):
            project_natural_input(s2)

        s3 = self._sample_open().to_dict()
        s3["query"]["quantities"]["unit_required"] = {"card:100": 2}
        with self.assertRaises(IsolationViolationError):
            project_natural_input(s3)

    def test_supervision_deletion_and_scramble_invariance(self):
        s = self._sample_open()
        res = verify_supervision_invariance(project_natural_input, s, seed=99)
        self.assertTrue(res["passed"])


if __name__ == "__main__":
    unittest.main()
