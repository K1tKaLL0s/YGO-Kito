from itertools import permutations
from fractions import Fraction
import unittest

from axis_cognition.evaluation import evaluate_g3_g4_g5
from axis_cognition.matching import match_predicted_axes


class ExactAxisAssignmentTests(unittest.TestCase):
    def test_all_equal_sets_pair_by_stable_identity(self):
        gold = [dict(unit_id=f"g{i}", members=[1, 2]) for i in range(3)]
        preds = [dict(unit_id=f"p{i}", members=[1, 2]) for i in range(3)]
        for order in permutations(preds):
            pairs = match_predicted_axes(order, gold[::-1])["matched_pairs"]
            self.assertEqual([(p["gold_id"], p["pred_id"]) for p in pairs],
                             [("g0","p0"), ("g1","p1"), ("g2","p2")])

    def test_unbounded_close_iou_precedes_identity(self):
        gold = [dict(unit_id="g", members=range(15001))]
        preds = [dict(unit_id="first", members=[*range(15000), *range(20000,35000)]),
                 dict(unit_id="second", members=[*range(15001), *range(20000,35002)])]
        pair = match_predicted_axes(preds, gold)["matched_pairs"][0]
        self.assertEqual(pair["pred_id"], "second")
        self.assertEqual(Fraction(pair["iou_exact"]), Fraction(15001,30003))

    def test_m1_no_candidate_can_cover_two_targets_or_cross_a_goal(self):
        targets = [dict(target_id="a",goal="draw",verified_route_members=["x","y"],mechanism_feasibility="feasible"),
                   dict(target_id="b",goal="draw",verified_route_members=["x","y"],mechanism_feasibility="feasible"),
                   dict(target_id="c",goal="search",verified_route_members=["z"],mechanism_feasibility="feasible",
                        allowed_candidate_refs=["wrong-goal"])]
        candidates = [dict(candidate_id="partial",members=["x"],probability=.9),
                      dict(candidate_id="right",derived_function="draw",members=["x","y"],probability=1),
                      dict(candidate_id="right",derived_function="draw",members=["x","y"],probability=1),
                      dict(candidate_id="wrong-goal",derived_function="draw",members=["z"],probability=1)]
        sample = dict(source_group_id="g", query={"scope":"deck_only"},
                      supervision=dict(targets=targets,g5_stratum="unseen_card"))
        scores = evaluate_g3_g4_g5(open_samples=[sample],cross_deck_samples=[],g5_samples=[sample],
                                    score_fn=lambda _:{"candidates": candidates},store=None)
        self.assertEqual(scores["G3_open_discovery"]["recalled"],1)
        self.assertEqual(scores["G3_open_discovery"]["mrr"],round(1/2/3,4))
        self.assertEqual(scores["G4_final_structure_and_compatibility"]["formal_correct"],1)
        self.assertEqual(scores["G5_basic_generalization"]["strata"]["unseen_card"]["effective_matches"],1)

    def test_explicit_reference_keeps_annotation_with_unknown_members(self):
        target = dict(target_id="t",mechanism_feasibility="feasible",allowed_candidate_refs=["p"])
        sample = dict(supervision=dict(targets=[target]))
        c = dict(candidate_id="p",members=[],probability=.8)
        scores=evaluate_g3_g4_g5(open_samples=[sample],cross_deck_samples=[],g5_samples=[],
                                 score_fn=lambda _:{"candidates":[c]},store=None)
        self.assertEqual(scores["G4_final_structure_and_compatibility"]["formal_correct"],1)
