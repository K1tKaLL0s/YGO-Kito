import itertools
from fractions import Fraction
import random
import unittest

from axis_cognition.evaluation import evaluate_g3_g4_g5
from axis_cognition.matching import match_predicted_axes


def _bruteforce_best_iou_then_members(preds, golds):
    best_key = None
    best_assign = None
    n_g, n_p = len(golds), len(preds)
    for k in range(0, min(n_g, n_p) + 1):
        for g_sel in itertools.combinations(range(n_g), k):
            for p_perm in itertools.permutations(range(n_p), k):
                iou_sum = Fraction(0, 1)
                mem_sum = 0
                pairs = []
                valid = True
                for gi, pj in zip(g_sel, p_perm):
                    g, p = golds[gi], preds[pj]
                    if g.get("target") and p.get("target") and g["target"] != p["target"]:
                        valid = False
                        break
                    inter = len(set(g["members"]) & set(p["members"]))
                    if inter <= 0:
                        valid = False
                        break
                    union = len(set(g["members"]) | set(p["members"]))
                    iou_sum += Fraction(inter, union)
                    mem_sum += inter
                    pairs.append((g["unit_id"], p["unit_id"]))
                if not valid:
                    continue
                key = (iou_sum, mem_sum)
                if best_key is None or key > best_key:
                    best_key = key
                    best_assign = sorted(pairs)
    return best_key, best_assign


class ExactAxisAssignmentTests(unittest.TestCase):
    def test_all_equal_sets_pair_by_stable_identity(self):
        gold = [dict(unit_id=f"g{i}", members=[1, 2]) for i in range(3)]
        preds = [dict(unit_id=f"p{i}", members=[1, 2]) for i in range(3)]
        for order in itertools.permutations(preds):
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

    def test_order08_exact_iou_tie_breaking_counterexample_and_random_matrices(self):
        # 3-gold-axis exact IoU tie counterexample (both matchings have total IoU = 2/3, member F1 = 0.375 vs 0.500):
        golds_ce = [
            {"unit_id": "g1", "members": ["card:1", "card:2", "card:3", "card:4"]},
            {"unit_id": "g2", "members": ["card:5"]},
            {"unit_id": "g3", "members": ["card:6", "card:7", "card:8"]},
        ]
        preds_ce = [
            {"unit_id": "p1", "members": ["card:1", "card:2", "card:3", "card:4", "card:5", "card:91"]},
            {"unit_id": "p2", "members": ["card:1", "card:2"]},
        ]
        res = match_predicted_axes(preds_ce, golds_ce)
        self.assertEqual(res["total_iou_exact"], "2/3")
        self.assertEqual(res["matched_members"], 4)
        self.assertAlmostEqual(res["member_f1"], 0.5, places=6)
        self.assertEqual(res["matched_pairs"][0]["gold_id"], "g1")
        self.assertEqual(res["matched_pairs"][0]["pred_id"], "p1")

        # Duplicate candidates, empty sets, and input order invariance
        preds_dup = list(reversed(preds_ce)) + [{"unit_id": "p3_empty", "members": []}]
        res_dup = match_predicted_axes(preds_dup, list(reversed(golds_ce)))
        self.assertEqual(res_dup["total_iou_exact"], "2/3")
        self.assertEqual(res_dup["matched_members"], 4)
        self.assertEqual(match_predicted_axes([], golds_ce)["matched_members"], 0)
        self.assertEqual(match_predicted_axes(preds_ce, [])["matched_members"], 0)

        # Ineligible target exclusion
        golds_t = [{"unit_id": "g1", "target": "fusion", "members": ["card:1", "card:2"]}]
        preds_t = [{"unit_id": "p1", "target": "search", "members": ["card:1", "card:2"]}]
        self.assertEqual(match_predicted_axes(preds_t, golds_t)["matched_pairs"], [])

        # Brute-force agreement over 20 random small matrices
        rng = random.Random(20261126)
        universe = [f"card:{k}" for k in range(1, 13)]
        for _ in range(20):
            gs = [{"unit_id": f"g{i}", "members": rng.sample(universe, rng.randint(1, 5))} for i in range(rng.randint(1, 4))]
            ps = [{"unit_id": f"p{j}", "members": rng.sample(universe, rng.randint(1, 5))} for j in range(rng.randint(1, 4))]
            bf_key, _ = _bruteforce_best_iou_then_members(ps, gs)
            got = match_predicted_axes(ps, gs)
            if bf_key is None:
                self.assertEqual(got["matched_members"], 0)
            else:
                self.assertEqual(Fraction(got["total_iou_exact"]), bf_key[0])
                self.assertEqual(got["matched_members"], bf_key[1])
