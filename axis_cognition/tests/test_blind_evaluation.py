from copy import deepcopy
import unittest

from axis_cognition.blind_evaluation import evaluate_blind_cases
from axis_cognition.contracts import AxisContractError, SCHEMA_VERSION


BRANCH = {"producer_card": 1, "consumer_card": 2, "relation_kind": "supply"}
AXIS = {
    "candidate_id": "one", "members": ["card:1", "card:2"], "derived_function": "summon",
    "d1_stratification": {
        "minimal_route": {"required_members": [{"card_id": 1, "role": "starter"}],
                          "route_steps": [BRANCH], "summon_routes": []},
        "enhancers": [{"card_id": 2}], "actual_investment": {"1": 2, "2": 1},
    },
}
OTHER = {"candidate_id": "two", "members": ["card:9"], "derived_function": "draw"}
CASE = {
    "schema_version": SCHEMA_VERSION, "split": "test", "as_of": "2026-11-01", "versions": {},
    "sample_id": "blind-1", "source_group_id": "replay-A", "mechanism_group_id": "mechanism-X",
    "query": {"task_mode": "open_discovery", "scope": "deck_only", "deck": {"main": [1, 1, 2, 9], "extra": []}},
    "supervision": {"scope_exhaustive": False, "targets": [
        {"target_id": "a", "verified_route_members": [1, 2], "goal": "draw",
         "actual_copies": {"1": 1, "2": 1}, "roles": {"1": "starter", "2": "alternate_starter"},
         "branches": [BRANCH]},
        {"target_id": "b", "verified_route_members": [7]},
    ]},
}


class Runtime:
    def __init__(self):
        self.scorer = True
        self.queries = []
        self.change_menu = False

    def analyze_deck(self, deck, **kwargs):
        self.queries.append((deck, kwargs))
        menu = [OTHER, AXIS]
        return {
            "scorer_backend": "release" if self.scorer else "rule",
            "natural_candidates": menu[::-1] if self.change_menu and self.scorer else menu,
            "candidates": [AXIS, OTHER] if self.scorer else menu,
            "emitted_axes": [AXIS] if self.scorer else [OTHER],
        }

    def assess_unit(self, members, goal, **kwargs):
        self.queries.append((members, goal, kwargs))
        return {"status": "partial"}


def run(runtime, rows, **kw):
    return evaluate_blind_cases(runtime, rows, seen_source_groups=kw.get("sources", ("replay-B",)),
                                seen_mechanism_groups=kw.get("mechanisms", ("mechanism-Y",)), top_k=2)


class BlindEvaluationTest(unittest.TestCase):
    def test_natural_misses_ranking_masked_grains_and_separate_given_unit(self):
        rt = Runtime()
        unit = deepcopy(CASE)
        unit["sample_id"] = "blind-unit"
        unit["query"].update(task_mode="unit_evaluation", requested_unit={"members": ["card:2"]}, goal="draw")
        unit["supervision"] = {"expected_unit_status": "partial"}
        result = run(rt, [CASE, unit])
        self.assertEqual(result["natural_proposals"]["exact_member_recall"], 0.5)
        self.assertEqual(result["natural_proposals"]["exact_member_mrr"], 0.25)
        self.assertEqual(result["ranking"]["release"]["exact_member_mrr"], 0.5)
        self.assertEqual(result["ranking"]["rules"]["exact_member_mrr"], 0.25)
        release = result["open_discovery"]["release"]
        for grain, expected in {"members": (2, 0, 1, 2), "copies": (2, 1, 0, 1),
                                "branches": (1, 0, 0, 1), "functions": (0, 1, 1, 1),
                                "roles": (1, 1, 1, 1)}.items():
            self.assertEqual(tuple(release[grain][k] for k in ("tp", "fp", "fn", "reviewed_axes")), expected)
        self.assertEqual(result["open_discovery"]["rules"]["members"]["fp"], 0)
        self.assertEqual(result["given_unit"], {"samples": 1, "reviewed": 1, "correct": 1, "status_partial": 1})
        self.assertEqual(rt.queries[0], rt.queries[1])
        self.assertEqual(rt.queries[0][0], {1: 2, 2: 1, 9: 1})
        self.assertEqual(rt.queries[2][:2], (["card:2"], "draw"))
        exhaustive = deepcopy(CASE)
        exhaustive["supervision"]["scope_exhaustive"] = True
        self.assertEqual(run(rt, [exhaustive])["open_discovery"]["rules"]["members"]["fp"], 1)

    def test_reject_leakage_duplicate_cases_and_different_proposals(self):
        rt = Runtime()
        for kwargs in ({"sources": ["replay-A"]}, {"mechanisms": ["mechanism-X"]}):
            with self.assertRaises(AxisContractError):
                run(rt, [CASE], **kwargs)
        self.assertEqual(rt.queries, [])
        with self.assertRaises(AxisContractError):
            run(rt, [CASE, CASE])
        contaminated = deepcopy(CASE)
        contaminated["query"]["gold_members"] = [7]
        with self.assertRaises(AxisContractError):
            run(rt, [contaminated])
        rt.change_menu = True
        with self.assertRaises(AxisContractError):
            run(rt, [CASE])
