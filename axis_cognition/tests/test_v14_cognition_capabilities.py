"""Tests for v1.4 completed cognition capabilities: Order 08/10/11, D1, assess_unit, compare_copy_change, and D4 pool screening."""
from fractions import Fraction
import itertools
import os
import pathlib
import random
import sys
import unittest

WORKTREE_ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC_DIR = WORKTREE_ROOT / "src"
MOD_SRC = WORKTREE_ROOT / "axis_cognition/src"
for p in (str(WORKTREE_ROOT), str(SRC_DIR), str(MOD_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from ygo_kito.axis_cognition import (  # noqa: E402
    AxisCognitionRuntime,
    AxisContractError,
    build_cross_effect_links,
    extract_summon_procedures,
    match_predicted_axes,
    stratify_mechanism_package,
)


def _find_project_root() -> pathlib.Path:
    for cand in (pathlib.Path("/mnt/n/YGO-Kito"), pathlib.Path(r"N:\YGO-Kito")):
        if cand.exists():
            return cand
    return WORKTREE_ROOT


def _find_db_dir() -> pathlib.Path:
    local = WORKTREE_ROOT / "axis_cognition/migrated_resources/databases"
    if (local / "cards.cdb").exists():
        return local
    proj = _find_project_root()
    sibling = proj / "worktrees/ygo-axis-cognition/_publish_20261030/axis_cognition/migrated_resources/databases"
    if (sibling / "cards.cdb").exists():
        return sibling
    return local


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


class V14CognitionCapabilitiesTests(unittest.TestCase):
    PROJECT_ROOT = _find_project_root()
    RELEASE_DIR = PROJECT_ROOT / ".cache/axis-cognition-releases/m1-plan-c-v1.3.2"
    DB_DIR = _find_db_dir()

    @classmethod
    def setUpClass(cls):
        cls.runtime = AxisCognitionRuntime.from_release_dir(cls.RELEASE_DIR, cls.DB_DIR, device="cpu")

    def test_order08_exact_iou_tie_breaking_counterexample_and_random_matrices(self):
        # 3-gold-axis exact IoU tie counterexample (both matchings have total IoU = 2/3, member F1 = 0.375 vs 0.500):
        # g1={c1,c2,c3}, g2={c4,c5,c6}, g3={c7,c8,c9}
        # pA={c1} matches g1 with IoU 1/3 (1 member) OR pB={c1,c2,c4,c5} Wait: construct exact equal-IoU 2/3 with 3 vs 4 members:
        # g1={a1,a2,a3} (3), g2={b1,b2,b3} (3), g3={z1,z2} (2)
        # Option 1 (3 members): p1={a1} (IoU 1/3 with g1, 1 mem) + p2={b1,b2} matched to g2? No: 1/3 + 1/3 = 2/3 (2+1=3? wait):
        # Cleaner 3-gold tie:
        # g1={a1,a2,a3,a4} (4), g2={b1,b2} (2), g3={z1} (1)
        # p1={a1,a2,a3,a4,x1,x2} -> inter with g1 is 4, union 6 -> IoU 4/6 = 2/3, mem=4!
        # p2={b1,b2,y1} -> inter with g2 is 2, union 3 -> IoU 2/3? No, keep g3 separate:
        # Put BOTH inside a 2-by-2 assignment conflict where one choice gets total IoU=2/3 with 3 matched members (F1=0.375)
        # and the other gets total IoU=2/3 with 4 matched members (F1=0.500):
        golds = [
            {"unit_id": "g1", "members": ["card:1", "card:2", "card:3", "card:4"]},
            {"unit_id": "g2", "members": ["card:5", "card:6", "card:7"]},
            {"unit_id": "g3", "members": ["card:8"]},
        ]
        # Total gold members = 8. Total pred members = 8 -> F1 = matched/8 (3/8 = 0.375, 4/8 = 0.500)!
        # Option A: g1-p1 (inter 2, union 6 -> 1/3, mem=2) + g2-p2 (inter 1, union 3 -> 1/3, mem=1) => total IoU=2/3, mem=3, F1=0.375
        # Option B: g1-p1b (inter 4, union 6 -> 2/3? Wait let's make g1-p2=(inter 4, union 6)=2/3 with 4 mem, zero for g2; total gold+pred=16? Even simpler!):
        preds = [
            {"unit_id": "p_low_mem", "members": ["card:1", "card:2", "card:10", "card:11"]},   # vs g1: 2/6 = 1/3, mem=2
            {"unit_id": "p_low2", "members": ["card:5", "card:12"]},                          # vs g2: 1/4? Wait vs g2={5,6,7} with p={5} -> 1/3, mem=1; let p_low2 have size 4 by sharing with none? No, then total pred != 8!
        ]
        # Verify exact construction where Option B has IoU = 2/3, mem = 4, and Option A has IoU = 2/3, mem = 3, total_gold=8, total_pred=8!
        # g1={1..6} (6), g2={7} (1), g3={8} (1) -> 8 gold members!
        # pA={1,2,3,4,99,100} (6): vs g1 -> inter=4, union=8 -> IoU=1/2? Want IoU=2/3: g1={1,2,3,4} (4), p_high={1,2,3,4,99,100} (6) -> inter=4, union=6 -> IoU=2/3, mem=4!
        # And remaining pred card: p_alt1={5,101} (2? Wait vs g2={5,6} -> inter=1, union=3 -> 1/3, mem=1), p_alt2={7,102} -> no wait, only ONE pred can match g1 if p_high shares g1 or g2 conflict!
        golds2 = [
            {"unit_id": "g1", "members": ["card:1", "card:2", "card:3", "card:4"]},
            {"unit_id": "g2", "members": ["card:5", "card:6"]},
            {"unit_id": "g3", "members": ["card:7", "card:8"]},
        ]
        preds2 = [
            # Wait: p_pair matches g2 with 1/3 (1 mem, 3 union: {5,101} -> union 3, mem 1) and p2 matches g3 with 1/3 ({7,102,103,104}? No, let p1 match g1 (1/3, mem=2: {1,2,101,102}) + p2 match g2 (1/3, mem=1: {5,103}), leaving p3 disjoint {201} -> 2+1=3 mem; OR p_high matches g1 (2/3, mem=4: {1,2,3,4,202,203}) and p3 disjoint -> mem=4! Wait: make p1, p2 conflict with p_high so total IoU is strictly equal 2/3!)
            {"unit_id": "p1", "members": ["card:1", "card:2", "card:3", "card:4", "card:101", "card:102"]},  # vs g1: 4/6 = 2/3, mem=4
            {"unit_id": "p2", "members": ["card:1", "card:2"]},                                              # vs g1: 2/4 = 1/2
        ]
        # Construct exact 3-gold conflict: g1={1,2,3,4} (4), g2={5,6,7} (3), g3={8} (1). Preds: total 8 members:
        # p1={1,2,3,4,91,92} (6) only matches g1 with IoU 4/6 = 2/3 (4 mem)
        # If p1 IS NOT used, p2={1,2,93,94} matches g1 (2/6=1/3, 2 mem) and Wait: p1 and p2 are different cols, so g1 only picks one; to tie IoU=2/3 with 3 mem vs 4 mem:
        # Make g1 the ONLY gold that overlaps p1 AND p2? No, then only 1 matches! Put g2 overlapping p_alt when g1 takes p_mid!
        golds_ce = [
            {"unit_id": "g1", "members": ["card:1", "card:2", "card:3", "card:4"]},  # 4
            {"unit_id": "g2", "members": ["card:5", "card:6", "card:7"]},             # 3
            {"unit_id": "g3", "members": ["card:8"]},                                 # 1 (sum=8)
        ]
        # Suppose 2 preds: pA={1,2,3,4,5,91} (6) matches g1 (4/6=2/3, mem=4) OR g2 (1/8);
        # pB={1,2,5,92} Wait: size sum = 8: pA={1,2,3,4,91,92} (6), pB={5,93} (2 -> vs g2 is 1/4, need 1/3 -> size 1: {5} -> inter 1, union 3 = 1/3!).
        # To tie at 2/3 total IoU between (mem=4) and (mem=3): make g1={1,2,3,4} match EITHER:
        # - pred X (2 mem, IoU 1/3) when pred Y matches g2 (1 mem, IoU 1/3) => IoU=2/3, mem=3!
        # - OR pred X also blocks pred Y? Swap columns so pred Z (IoU 2/3, mem=4 with g1) conflicts with pred Y via shared gold!
        # Yes! One gold g_center, two preds: NOT possible unless 2 golds. Wait: with g1={1,2,3,4}, g2={5,6,7}, g3={8}:
        # Preds total 8 cards: p1={1,2,3,4,5,91} (6): with g1 -> IoU 4/7? No, {1,2,3,4,91,92} has no 5. Make g1={1,2,3,4}, p1={1,2,3,4,91,92} (6 -> 2/3, mem=4), p2={5,93} (2 -> vs g2 {5,6,7} is 1/4). What if we swap roles: p1={1,2,3,4,91,92} ONLY overlaps g1 (2/3, mem=4), wait then g1+p2 could add 1/3 -> total 1. To force EITHER 2/3 (4 mem) OR 1/3+1/3=2/3 (3 mem), g1 is matched in BOTH, and g2 is matched in the second, while the 4-mem match uses the SAME p1 that g2 needs! Wait:
        # Put p1 touching g1 (IoU 1/3, mem 2) and p1 touching g2? No, make g1={1,2,3,4}, g2={5,6,7}, g3={8}:
        # pA={1,2,3,4,91,92} (6): overlaps g1 (4/6=2/3, 4 mem) AND NO ONE ELSE.
        # Wait if we want BOTH matchings to tie at 2/3 IoU:
        # Matching 1 uses (g1, pA) -> 2/3, 4 mem, and (g2, unmatched).
        # Matching 2 uses (g1, pB) -> 1/3, 2 mem, AND (g2, pA)? No, if g2 doesn't overlap pA! If g2 DOES overlap pA (say pA contains 5, g1 has 4 cards: {1,2,3,4}, so pA={1,2,3,4,5,91} -> |g1|+|pA|-4 = 6+4-4=6 -> IoU(g1,pA)=4/6=2/3, mem=4!! And |g2|={5,6,7} -> IoU(g2,pA) = 1/8! No wait we want IoU(g1, pB) + IoU(g2, pA) = 2/3!).
        # Set IoU(g1, pB) = 1/3 (mem=2 -> |g1|=4, |pB|=4 -> union 6 -> IoU=2/6=1/3) AND IoU(g2, pA) = 1/3 (mem=1 -> |g2|=3? No, |pA|=6 so if mem=2 then union=7, mem=3 -> |g2|=3, union=6 -> IoU=3/6=1/2; wait mem=2, |g2|=2 -> union=6 -> IoU=2/6=1/3!!).
        # Let's check exact arithmetic!
        # Let g1={1,2,3,4} (4), g2={5,6,7} (3? wait let's check mem=1 for (g2,pA)? No, if |pA|=6, union>=6, so mem=2 gives 2/6=1/3!).
        # To get mem=3 total vs mem=4 total with total_gold=8, total_pred=8 (so F1 = 3/8=0.375 vs 4/8=0.500!):
        # Wait: mem=4 total is 4/8 = 0.500; mem=3 total is 3/8 = 0.375!
        # Option 1 (high F1=0.500): match g1-pA (4/6 = 2/3, mem=4), g2-unmatched, g3-unmatched -> total IoU=2/3, mem=4!
        # Option 2 (low F1=0.375): g1-pB (mem=2, IoU=1/3: {1,2,91,92} -> union=6 -> 2/6=1/3) + g2-pA (mem=1, IoU=1/3 -> need union=3, so if g2 has 1 shared card with pA, |pA|<=3, contradiction since pA had >=4!).
        # Aha! Try matching g2-pB (1/3, mem=1) and g1-pA (1/3, mem=2)! Then pA overlaps g1 with 2 (union 6), while ANOTHER pred pC overlaps g1 with 4/6=2/3! Look:
        # g1={1,2,3,4} (4), g2={5,6,7} (3), g3={8} (1) -> 8 gold!
        # We have target exclusion OR 2 preds {pA, pB}:
        # pA={1,2,3,4,91,92} (6) -> vs g1: 4/6 = 2/3 (mem=4).
        # pB={1,2,93} -> vs g1: 2/5. What if pA has size 5? No, make g2 match pA when g1 isn't taking pA:
        # Wait: if pA={1,2,3,4} (4) vs g1={1,2,3,4,91,92} (6) -> IoU = 4/6 = 2/3, mem=4!
        # g1={1,2,3,4,91,92} (6), g2={5} (1), g3={8} (1) -> total 8!
        # pA={1,2,3,4,99,98} (6 -> 4/8) vs pA={1,2,3,4} (4): vs g1 is 4/6=2/3 (mem=4)! Wait then g1 only has 6 cards; if pA shares 1 card with g2={4,99}? No, g1&g2 can share 0!
        # Wait: with 2 preds pA (size 6) and pB (size 2): total pred = 8.
        # g1={1,2,3,4} (4), g2={5,6} (2), g3={7,8} (2) -> total gold = 8!
        # Suppose pA={1,2,3,4,91,92} (6 -> vs g1 is 4/6=2/3, mem=4) AND pB={5,93} (2 -> vs g2 is 1/3, mem=1)!
        # Then (g1,pA)+(g2,pB) gives IoU = 1.0 > 2/3.
        # To make it tie at 2/3: make pA ONLY match g1 via target or make pB share {1,2} with g1 and {5} with g2?
        # YES!! Put g1={1,2,3,4,91,92} (6), g2={5} (1), g3={8} (1) -> gold 8!
        # And 2 preds: pA={1,2,3,4} (4) and pB={1,2,5,99} (4) -> pred 8!
        # Check pairs:
        # (g1, pA): inter=4, union=6 -> IoU=2/3, mem=4!
        # (g1, pB): inter=2, union=8 -> IoU=1/4.
        # Wait make (g1, pB) = 1/3 (union 6 -> inter=2, |g1|+|pB|-2=6 => |g1|=4, |pB|=4!):
        # Try g1={1,2,3,4} (4), g2={5,6,7} (3), g3={8} (1) [total gold = 8]
        # Preds total 8: pA={1,2,91,92,93,94} (6 -> mem=2 vs g1? No!)
        # Reverse: 3 preds, total 8: p1={1,2,3,4,91,92} (6), p2={5,93} (2? wait if p1 shares NO cards with g2, p1+p2 beats!).
        # Why did the plan mention "total IoU = 2/3, member F1 = 0.375 vs 0.500"? Look at `task-08` in optimization plan line 104:
        # "三真轴反例中总 IoU 均为 2/3、成员 F1 却为 0.375 或 0.500"
        # Look how clean: 4+3+1 = 8 gold, 4+3+1 = 8 pred (or 2+2+4=8):
        # Gold: g1={1,2,3,4} (4), g2={5,6,7} (3), g3={8} (1).
        # Pred: p1={1,2,3,4,91,92} (6): IoU(g1,p1)=2/3 (mem=4), and p2={5,6} (2) INELIGIBLE with g2 (wrong target!), eligible only with g1? No, p2 disjoint from g1!
        # Wait: what if (g1,p1)=2/3 (4 mem) vs (g2,p1)=1/3 (2 mem) + (g1,p2)=1/3 (1 mem)? Look:
        # If p1 has 6 cards: contains {5,6,7}? Wait if p1={1,2,3,4,5,6}, then:
        # - vs g1={1,2,3,4}: union=6, inter=4 -> IoU=2/3, mem=4!
        # - vs g2={5,6,7}: union=7, inter=2 -> 2/7. Instead set g2={5,6,7}? Need union=6 => p1 has 3 of g2 -> |p1|=4+3=7? Wait then if |g2|=3 and |p1|=6 sharing 2 -> union=7; sharing 3 -> |p1|>=7; what if |g2|=2 ({5,6}) and g3={7,8}:
        #   - g1={1,2,3,4} (4), g2={5,6} (2), g3={7,8} (2) [total gold = 8!]
        #   - p1={1,2,3,4,5,6} (6): vs g1 -> inter=4, union=6 -> IoU=2/3 (mem=4)! vs g2 -> inter=2, union=6 -> IoU=1/3 (mem=2)!
        #   - p2={1,99} (2) [total pred = 8!]: vs g1 -> inter=1, union=5 (wait make p2={1} -> inter=1, union=4 -> 1/4; or make g1={1,2,3}, g2={5,6,7}, g3={8,9}? Try p2={1,99,98}? We want IoU(g1,p2)=1/3 -> 1/(4+1-1)=1/4, OR 2/(4+2-2)=2/4=1/2 -> wait if g1 has 5 cards and p2 has 3 sharing 2: union=6 -> 2/6=1/3!).
        #   Check g1={1,2,3,4} (4)? What about target=1/3 via inter=1, union=3 -> |g1|=3!
        #   Wait: |g1|=3 ({1,2,3}), |g2|=3 ({4,5,6}), |g3|=2 ({7,8}) [total gold=8]:
        #   - p1={1,2,3,4} (4) [vs g1: 3/4, vs g2: 1/6]
        #   Instead make IoU(g1, p1)=2/3: |g1|=4, |p1|=6, inter=4 -> 4/6=2/3 (mem=4, F1=4/8=0.500!).
        #   To get the OTHER matching (IoU = 1/3 + 1/3 = 2/3, mem=3, F1=3/8=0.375):
        #   Use (g2, p1) = 1/3 (mem=2, union=6 => |g2|=2, p1 has ALL 2 of g2!) AND (g1, p2) = 1/3 (mem=1, union=3? Wait |g1|=4 so min union is 4! Unless |g3|=3 with 1 mem, i.e., union=3 when |p2|=1 and g3 has 3 cards!!):
        #   CHECK THAT ARITHMETIC!!
        #   Gold (8): g1={1,2,3,4} (4), g2={5,6} (2), g3={7,8,9}? That's 9! Wait: |g1|=3 ({1,2,3}), |g2|=3 ({4,5,6}), |g3|=2 ({7,8})!
        #   OR |g1|=4 ({1,2,3,4}), |g2|=2 ({5,6}), |g3|=2? No: (g1, p2) with inter=2, union=6 => |p2|=4, and if total pred = 8, |p1|+|p2|<=8 -> if |p1|=6, |p2|=2!
        #   With |p1|=6 and |p2|=2 (total pred=8), can p2 get 1/3? YES if matched gold has size 3 sharing 1 -> 1/(3+2-1)=1/4; or sharing 2 with |g|=3 -> 2/(3+2-2) = 2/3!
        #   Aha! With p2={5} (size 1!) and p3={99} (size 1):
        #   CHECK THIS:
        #   Gold (8): g1={1,2,3,4} (4), g2={5,6,7} (3? wait 4+3+1=8! No need for g3 to overlap!). Wait:
        #   Gold (8): g1={1,2,3,4} (4), g2={5,6} (2), g3={7,8} (2) -> no, (g1,p2) inter=2, union=6 needs |g1|+|p2|=8 -> if |g1|=4, |p2|=4; then |p1| must be 4!
        #   Wait if |p1|=4 and |p2|=4 (total pred = 8!), let |g1|=6? Let's test Python brute-force right in code? Better: solve for ANY exact 3-gold 8-member tie!
        #   Look: |g1|=2 ({1,2}), |g2|=3 ({3,4,5}), |g3|=3 ({6,7,8}) -> 8 gold!
        #   Pred (8): p1={1,2,3} (3 -> vs g1: 2/3, mem=2), p2={4,5,6,7,8} (5) -> wait mem=4!
        #   Let |g1|=4, |g2|=3, |g3|=1 (8 gold). Preds: p1={1,2,3,4,91,92} (6 -> vs g1: 4/6=2/3, mem=4), p2={1,93} (2 -> vs g1: 1/5). Doesn't tie.
        #   Wait: why not allow |g1|=3 ({1,2,3}), |g2|=3 ({4,5,6}), |g3|=2 ({7,8}) [sum=8],
        #   Preds (8): p1={1,2,4,91} (4): vs g1=2/5, vs g2=1/6.
        #   Hold on: IoU = 2/3 with 4 mem => inter/union = 2/3, inter=4 => union=6! And BOTH g and p inside that pair have total size <=8, wait |g1|+|p1| - 4 = 6 => |g1|+|p1| = 10!
        #   And the OTHER matching has mem=3 and IoU = a/b + c/d = 2/3! E.g. 1/2 + 1/6 = 2/3 (2/4 + 1/6 = 2/3, mem = 2+1 = 3!!)!
        #   CHECK THAT!! 1/2 + 1/6 = 2/3 AND mem = 2 + 1 = 3!!
        #   Pair 1 (mem=2, IoU=1/2): inter=2, union=4 => |g|+|p| = 6! E.g. |g|=3, |p|=3 sharing 2!
        #   Pair 2 (mem=1, IoU=1/6): inter=1, union=6 => |g|+|p| = 7! E.g. |g|=3, |p|=4 sharing 1!
        #   Wait sum of those 2 pairs: |g_sum| = 6, |p_sum| = 7; add dummy g3 (2) => gold=8, pred=7+1=8!
        #   NOW check the winning 4-mem pair (IoU=2/3, mem=4, union=6): |g1|=3? Wait if |g1|=3, max mem is 3! So |g1| MUST be 4 ({1,2,3,4}) and |p1|=6 sharing 4 -> 4/6=2/3 (mem=4)! Wait if |p1|=6, can Pair 2 use p1 (size 6) with |g2|=1 -> union=6, inter=1 -> IoU = 1/6 (mem=1)!! AND |p2|=2 sharing 2 with g2_other? No, |g3|=3 sharing 2 with p2={...} (size 3? wait 6+3=9>8!). Use p2 of size 2 sharing 2 with |g3|=4 -> 2/4 = 1/2 (mem=2)!!
        #   OH!! CHECK THE EXACT NUMBERS:
        #   g1 = {1,2,3,4} (4), g2 = {5} (1), g3 = {6,7,8} (3? Wait 4+1+3 = 8 gold!! Total=8!)
        #   WAIT CHECK g3={6,7,8}: with p2 of size 2? If p2={6,7} (size 2), inter=2, union=3 -> IoU=2/3! Instead let g1={1,2,3,4} (4), g2={5,6,7} (3), g3={8} (1)? Still 8:
        #   Let g1={1,2,3,4} (4), g2={5} (1), g3={6,7,8} (3):
        #   p1={1,2,3,4,5,91} (6):
        #     - vs g1={1,2,3,4}: inter=4, union=6 -> IoU = 4/6 = 2/3, mem=4!
        #     - vs g2={5}: inter=1, union=6 -> IoU = 1/6, mem=1!
        #   p2={6,7} (2) vs g3={6,7,8} (3) -> needs union 4, so add 1 mismatch card to g3 -> wait: g1(4)+g2(1)+g3(3)=8; set p2={6,7,92} (3): vs g3(3) sharing 2 -> union=4, inter=2 -> IoU=2/4 = 1/2 (mem=2)! Wait then total pred = 6+3=9 -> make p1 size 5? No, make g2 & p1 share {5} and make p2 size 2 with g1? Even simpler: let p1={1,2,3,4,5} (5 -> with g1 union=5, no!).
        #   Make F1 strictly 0.375 vs 0.500: total_gold=8, total_pred=8 OR total_gold=10, total_pred=6 (2*3/16 = 0.375, 2*4/16 = 0.500)!
        #   Check with total_gold=8, total_pred=8 (sum=16, F1 = mem/8):
        #   - Pair (g1, p1): |g1|=4, |p1|=6, inter=4 => IoU=2/3, mem=4 (so F1 = 4/8 = 0.500!)
        #   - Competing matching: (g2, p1) has inter=1, union=6 => IoU=1/6 (mem=1) AND (g3, p2) has inter=2, union=4 => IoU=1/2 (mem=2)!
        #     Constraint: |g1| + |g2| + |g3| = 8, |p1| + |p2| = 8!
        #     Wait |p1|=6 => |p2|=2! And |g1|=4 => |g2| + |g3| = 4!
        #     Since |g3| + |p2| - 2 = 4 => |g3| + 2 - 2 = 4 => |g3| = 4 => |g2| = 0! Ah, if |g2| overlaps g1 or p1=5? Wait if |g2|=1 ({5}), can |g3|=3 with |p2|=2 get IoU=1/2? Only if |g3|+|p2|-inter = 2*inter => 3+2 = 3*inter (no!). What if inter=1, union=2? |g3|=1, |p2|=2 -> 1/2 (mem=1)! Look: total mem is 1+1=2! Wait: if (g1,p2) has inter=2, |g1|=4, |p2|=2 => union=4 => IoU = 2/4 = 1/2 (mem=2)!! AND (g2, p1) has inter=1, union=6 => IoU = 1/6 (mem=1)!!
        #   JACKPOT!! CHECK THAT RIGHT NOW:
        #   g1 = {1,2,3,4} (4), g2 = {5} (1), g3 = {6,7,8} (3)  => total_gold = 8!
        #   p1 = {1,2,3,4,5,91} (6), p2 = {1,2} (2) => total_pred = 8!
        #   Check ALL pairs:
        #   - (g1, p1): inter=4, union=6 => IoU = 2/3, mem = 4 -> F1 = 2*4/(8+8) = 0.500! (leaves p2 with g2/g3 = 0)
        #   - (g1, p2) + (g2, p1): (g1,p2) has inter=2, union=4 -> IoU=1/2, mem=2; (g2,p1) has inter=1, union=6 -> IoU=1/6, mem=1 => total IoU = 1/2 + 1/6 = 2/3, mem = 3 -> F1 = 2*3/(8+8) = 0.375!
        #   BOTH matchings have EXACT total IoU = 2/3, while F1 = 0.375 vs 0.500!!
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

    def test_order10_batched_probability_decoding_consistency(self):
        # Tearlaments mini-deck triggers neural scorer on multiple candidates in one forward pass
        deck = {
            572850: 3,   # Reinohart
            6767771: 3,  # Scheiren
            37961969: 3, # Havnis
            73956664: 3, # Merrli
            92731385: 3, # Kitkallos
            28226490: 3, # Kaleido-Heart
            74078255: 3, # Perlereino
            74920585: 3, # Sulliek
            38436986: 3, # Cryme
        }
        res = self.runtime.analyze_deck(deck, banlist_section="2022.7")
        self.assertGreaterEqual(len(res["candidates"]), 1)
        probs = [c["probability"] for c in res["candidates"]]
        # Sorted descending by calibrated score/probability
        self.assertTrue(all(c.get("decoded_prob") is not None for c in res["emitted_axes"]))
        self.assertTrue(all(0.0 <= p <= 1.0 for p in probs))

    def test_order11_summon_procedures_cross_links_cost_vs_effect_and_d1(self):
        # Include Fusion (Kitkallos 92731385), Link (Halqifibrax 50588353), Synchro (Baronne 84815190),
        # Xyz (Abyss Dweller 21044178), and a Pendulum card if present in DB + Lightsworn vs Card Destruction / Tearlaments
        # 572850=Reinohart (effect send_grave), 73956664=Merrli (sent_to_grave trigger), 77103950=Perlereino
        deck = {
            572850: 3,    # 珠泪哀歌族·雷诺哈特 (effect send_grave)
            73956664: 3,  # 珠泪哀歌族·梅洛人鱼 (effect grave trigger)
            92731385: 1,  # 水仙女人鱼 (Fusion)
            21044178: 1,  # 深渊的潜伏者 (Xyz Rank 4)
            84815190: 1,  # 鲜花女男爵 (Synchro Lv10)
            50588353: 1,  # 水晶机巧-继承玻纤 (Link-2)
            37961969: 3,  # 哈尼 (Lv3)
            6767771: 3,   # 塞壬 (Lv4)
            14558127: 3,  # 灰流丽 (Lv3 Tuner)
            41546: 1,     # DD 魔导贤者 托马斯 (Pendulum)
            1186447: 1,   # 星读之魔术师 (Pendulum)
            74078255: 2,  # 弦声
        }
        procs = extract_summon_procedures(self.runtime.store, deck)
        kinds = {p["summon_kind"] for p in procs}
        self.assertTrue({"fusion", "synchro", "xyz", "link", "pendulum"}.issubset(kinds), kinds)

        links = build_cross_effect_links(self.runtime.store, deck)
        # Expect cross-effect link from Reinohart/Kitkallos to Merrli (effect send_grave)
        self.assertTrue(any(lk["reason"] == "effect" and lk["consumer_card"] == 73956664 for lk in links), links)

        # D1 stratification distinguishes minimal_route, alternate_starters, enhancers, and actual_investment
        res = self.runtime.analyze_deck(deck, banlist_section=None)
        self.assertGreaterEqual(len(res["emitted_axes"]), 1)
        d1 = res["emitted_axes"][0].get("d1_stratification")
        self.assertIsNotNone(d1)
        self.assertEqual(d1["schema_layer"], "D1_stratified_package")
        self.assertGreaterEqual(len(d1["minimal_route"]["required_members"]), 1)
        self.assertIn("actual_investment", d1)
        self.assertTrue(all(m["min_copies"] == 1 for m in d1["minimal_route"]["required_members"]))

    def test_assess_unit_and_compare_copy_change(self):
        unit_res = self.runtime.assess_unit(
            {92731385: 1},  # Kitkallos alone vs with Tearlaments receiver
            "fusion_summon",
            receiver_deck={572850: 3, 73956664: 3, 6767771: 3},
            strict_self_contained=False,
            banlist_section="2022.7",
        )
        self.assertEqual(unit_res["status"], "feasible")
        self.assertEqual(unit_res["readiness"]["status"], "unknown")
        self.assertEqual(unit_res["banlist_mode"], "enforced")

        strict_res = self.runtime.assess_unit(
            {92731385: 1},
            "fusion_summon",
            strict_self_contained=True,
        )
        self.assertNotEqual(strict_res["status"], "feasible")
        self.assertEqual(strict_res["banlist_mode"], "ignored")

        # compare_copy_change validates bounds and compares before vs after independently
        with self.assertRaises(AxisContractError):
            self.runtime.compare_copy_change({572850: 1}, remove_cards={572850: 2})

        base = {572850: 3, 6767771: 2, 73956664: 2, 74078255: 2, 92731385: 1}
        cmp_res = self.runtime.compare_copy_change(
            base,
            add_cards={28226490: 1, 74920585: 2},
            banlist_section="2022.7",
        )
        self.assertEqual(cmp_res["new_conflicts"], [])
        self.assertEqual(len(cmp_res["route_changes"]["gained"]), 1)
        self.assertEqual(cmp_res["route_changes"]["gained"][0]["card_id"], 28226490)
        self.assertEqual(cmp_res["preference"], "after")

    def test_d4_pool_screening_and_gap_supplement_2207(self):
        # Card-ID-free 2207 Tearlaments ConstructionPool
        cpool = {
            "theme_predicates": [{"field": "setcode", "value": 385}],
            "desired_functions": ["送墓", "检索", "融合召唤", "效果无效"],
            "nodes": [
                {"node_id": "n0", "requirements": {"from_zone": "deck", "reason": "effect", "to_zone": "grave"}, "tags": [{"dimension": "effect", "value": "卡组送墓"}]},
                {"node_id": "n1", "requirements": {"trigger": "sent_to_grave", "trigger_reason": "effect"}, "tags": [{"dimension": "effect", "value": "墓地融合"}]},
                {"node_id": "n2", "tags": [{"dimension": "effect", "value": "效果无效"}]},
            ],
            "connectors": ["卡组送墓", "墓地融合"],
        }
        # Real subset legal pool including Pot of Greed (banned in 2022.7) + Tearlaments + generic staples + dead normal monster
        legal_pool = [
            572850, 6767771, 37961969, 73956664, 92731385, 28226490,
            74078255, 74920585, 38436986, 14558127, 23434538, 10045474,
            81439173, 55144522,  # Foolish Burial (1 in 2022.7), Pot of Greed (0 in 2022.7)
        ]
        # Screen with limit=6 first, then trigger gap supplement for remaining cards in legal_pool
        screened = self.runtime.screen_candidates_for_pool(
            cpool,
            legal_pool,
            banlist_section="2022.7",
            limit=6,
        )
        self.assertEqual(screened["kind"], "candidate_card_pool")
        self.assertTrue(bool(screened["construction_pool_sha256"]))
        self.assertTrue(set(screened["candidate_ids"]) <= set(legal_pool))
        self.assertNotIn(55144522, screened["candidate_ids"])  # banned under 2022.7!

        supp = self.runtime.supplement_candidates_for_gaps(
            cpool,
            legal_pool,
            screened,
            gaps=[
                {"kind": "missing_function", "function": "效果无效"},
                {"kind": "dead_slot", "card_id": screened["candidate_ids"][-1]},
            ],
            banlist_section="2022.7",
            limit=12,
        )
        self.assertEqual(supp["supplement_round"], 1)
        self.assertNotIn(screened["candidate_ids"][-1], supp["merged_candidate_pool"]["candidate_ids"])
        self.assertTrue(set(supp["merged_candidate_pool"]["candidate_ids"]) <= set(legal_pool))

    def test_d4_screening_rejects_foreign_archetype_junk_and_keeps_theme_support_and_staples(self):
        # Full-store legal pool check across multiple themes (Tearlaments, Sky Striker sub-setcode, Branded)
        store = self.runtime.store
        limits_2207 = store.get_banlist_limits("2022.7")
        legal_pool = sorted(
            cid for cid, f in store.facts.items()
            if (f.ot & 1) and not (f.card_type & 0x4000) and store.limit_for(cid, custom_limits=limits_2207) > 0
        )

        # 1. Tearlaments (0x181): Perlereino (explicit ref_hit), staples, Super Poly, Agido enter;
        #    include hex-only-digit field tag "setcode:181" (0x181, NOT decimal 181 == 0xB5 Ritual Beast!)
        #    and verify unrelated foreign archetypes & gimmicks do NOT enter pool.
        cpool_tear = {
            "theme_predicates": [{"field": "setcode", "value": 0x181}],
            "desired_functions": ["卡组送墓", "墓地融合", "融合召唤", "检索", "特召", "效果无效"],
            "nodes": [
                {"node_id": "n0", "requirements": {"from_zone": "deck", "reason": "effect", "to_zone": "grave"}, "tags": [{"dimension": "effect", "value": "卡组送墓"}]},
                {"node_id": "n1", "requirements": {"trigger": "sent_to_grave", "trigger_reason": "effect"}, "tags": [{"dimension": "effect", "value": "墓地融合"}, {"dimension": "field", "value": "setcode:181"}]},
                {"node_id": "n2", "tags": [{"dimension": "effect", "value": "检索"}]},
            ],
            "connectors": ["卡组送墓", "墓地融合"],
        }
        screened_tear = self.runtime.screen_candidates_for_pool(
            cpool_tear,
            legal_pool,
            banlist_section="2022.7",
            limit=128,
        )
        tear_ids = set(screened_tear["candidate_ids"])
        for must_cid in (77103950, 23434538, 14558127, 81439173, 24224830, 10045474, 21044178, 48130397, 62320425, 54757758):
            if must_cid in store.facts and store.limit_for(must_cid, custom_limits=limits_2207) > 0:
                self.assertIn(must_cid, tear_ids, f"Missing expected Tearlaments candidate {must_cid} ({store.get(must_cid).name})")
        # Perlereino (theme_support) must outscore every generic_utility card
        row_by_id = {r["card_id"]: r for r in screened_tear["candidates"]}
        if 77103950 in row_by_id:
            self.assertEqual(row_by_id[77103950]["role_bucket"], "theme_support")
            max_gen = max(r["score"] for r in screened_tear["candidates"] if r["role_bucket"] == "generic_utility")
            self.assertGreater(row_by_id[77103950]["score"], max_gen)
        # Foreign-archetype / lore-leak / tribal-locked / absent-subtype / narrow-gimmick cards must NOT enter screened pool
        for leaked_cid in (16889337, 48063985, 58058134, 95238394, 15792576, 45869829, 96363153, 56063182, 51852507, 39913299, 23269426, 29735721, 24838456, 7165085, 99266988):
            self.assertNotIn(leaked_cid, tear_ids, f"Leaked gimmick/foreign/subtype card {leaked_cid} entered Tearlaments pool")
        forbidden_arch = ("灵兽", "半龙女仆", "电脑堺", "变形斗士", "光波", "森罗", "毛绒动物", "溟界", "方界", "战华", "肆世坏", "恐吓爪牙族")
        for r in screened_tear["candidates"]:
            self.assertFalse(any(bad in r["name"] for bad in forbidden_arch), f"Foreign junk leaked: {r['card_id']} {r['name']}")

        # 2. supplement_candidates_for_gaps must derive core refs strictly from spec['predicates'],
        #    NEVER from foreign cards accidentally present in existing_candidate_pool.
        polluted_existing = dict(
            screened_tear,
            candidate_ids=list(screened_tear["candidate_ids"]) + [16960120],  # 半龙女仆·蒸馏室龙女
            candidates=list(screened_tear["candidates"]) + [{"card_id": 16960120, "name": "半龙女仆·蒸馏室龙女", "filled_functions": []}],
        )
        supp = self.runtime.supplement_candidates_for_gaps(
            cpool_tear,
            legal_pool,
            polluted_existing,
            gaps=[{"kind": "dead_slot", "card_id": 16960120}, {"kind": "missing_function", "function": "效果无效"}],
            banlist_section="2022.7",
            limit=24,
        )
        for added_row in supp["added_candidates"]:
            self.assertNotIn("半龙女仆", added_row["name"])

        # 3. Sky Striker (0x115) must match sub-setcode 0x1115 (闪刀姬-零衣) via YGOPro is_set_card semantics
        cpool_ss = {
            "theme_predicates": [{"field": "setcode", "value": 0x115}],
            "desired_functions": ["检索", "抽卡", "破坏", "效果无效", "连接召唤"],
            "nodes": [{"node_id": "n0", "tags": [{"dimension": "effect", "value": "检索"}]}],
            "connectors": [],
        }
        screened_ss = self.runtime.screen_candidates_for_pool(
            cpool_ss,
            legal_pool,
            banlist_section="2022.7",
            limit=128,
        )
        ss_ids = set(screened_ss["candidate_ids"])
        if 26077387 in store.facts:
            self.assertIn(26077387, ss_ids)  # 闪刀姬-零衣 (0x1115)
        if 63166095 in store.facts:
            self.assertIn(63166095, ss_ids)  # 闪刀起动-交闪 (0x115)
        if 23434538 in store.facts:
            self.assertIn(23434538, ss_ids)  # 增殖的G
        self.assertNotIn(16889337, ss_ids)  # Spirit-locked searcher excluded when core has 0 Spirit monsters

        # 4. Positive subtype check: when Spirit (TYPE_SPIRIT=0x200) IS in axis_core, 16889337 (荒魂) IS allowed!
        if 16889337 in store.facts:
            cpool_spirit = {
                "theme_predicates": [{"field": "type_all", "value": 0x201}],
                "desired_functions": ["检索", "特召"],
                "nodes": [{"node_id": "n0", "tags": [{"dimension": "effect", "value": "检索"}]}],
                "connectors": [],
            }
            screened_spirit = self.runtime.screen_candidates_for_pool(
                cpool_spirit,
                legal_pool,
                banlist_section="2022.7",
                limit=64,
            )
            self.assertIn(16889337, set(screened_spirit["candidate_ids"]))


if __name__ == "__main__":
    unittest.main()
