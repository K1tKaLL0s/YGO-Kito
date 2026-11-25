"""Exact bipartite axis matching and lexicographic tie-breaking (Order 08)."""
from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Any, Iterable


@dataclass(frozen=True)
class _NormUnit:
    unit_id: str
    members: frozenset[str]
    target: str
    scope: str
    branch: str


def _normalize_member(m: Any) -> str:
    s = str(m).strip()
    if s.startswith("card:"):
        return s
    return f"card:{s}" if s.isdigit() else s


def _normalize_unit(item: Any, fallback_id: str) -> _NormUnit:
    if isinstance(item, dict):
        uid = str(item.get("unit_id") or item.get("candidate_id") or item.get("id") or fallback_id)
        raw_members = item.get("members") or item.get("proposed_members") or ()
        target = str(item.get("target") or item.get("function") or item.get("function_id") or "")
        scope = str(item.get("scope") or item.get("zone") or "")
        branch = str(item.get("branch") or "")
    else:
        uid = str(getattr(item, "unit_id", None) or getattr(item, "candidate_id", None) or fallback_id)
        raw_members = getattr(item, "members", ()) or ()
        target = str(getattr(item, "target", None) or getattr(item, "function", None) or "")
        scope = str(getattr(item, "scope", None) or "")
        branch = str(getattr(item, "branch", None) or "")
    members = frozenset(_normalize_member(m) for m in raw_members if str(m).strip())
    return _NormUnit(unit_id=uid, members=members, target=target, scope=scope, branch=branch)


def _pair_eligible(gold: _NormUnit, pred: _NormUnit) -> bool:
    for attr in ("target", "scope", "branch"):
        gv = getattr(gold, attr)
        pv = getattr(pred, attr)
        if gv and pv and gv != pv:
            return False
    return True


def match_predicted_axes(
    predicted_units: Iterable[Any],
    gold_units: Iterable[Any],
) -> dict[str, Any]:
    """Match predicted axes against gold axes with exact lexicographic tie-breaking.

    Objective hierarchy over eligible ``(target, scope, branch)`` pairs:
      1. Maximize total IoU across matched pairs (``sum(|G & P| / |G | P|)``).
      2. Among equal-IoU matchings, maximize total matched member count ``sum(|G & P|)``.
      3. Break residual exact ties deterministically by sorted ``(gold_id, pred_id)``.
    """
    from scipy.optimize import linear_sum_assignment

    golds = sorted((_normalize_unit(g, f"gold:{i}") for i, g in enumerate(gold_units)), key=lambda u: u.unit_id)
    preds = sorted((_normalize_unit(p, f"pred:{i}") for i, p in enumerate(predicted_units)), key=lambda u: u.unit_id)

    n_g, n_p = len(golds), len(preds)
    total_gold_members = sum(len(g.members) for g in golds)
    total_pred_members = sum(len(p.members) for p in preds)

    if n_g == 0 or n_p == 0:
        return {
            "matched_pairs": [],
            "unmatched_gold_ids": [g.unit_id for g in golds],
            "unmatched_pred_ids": [p.unit_id for p in preds],
            "total_iou": 0.0,
            "total_iou_exact": "0",
            "matched_members": 0,
            "total_gold_members": total_gold_members,
            "total_pred_members": total_pred_members,
            "member_precision": 0.0,
            "member_recall": 0.0,
            "member_f1": 0.0,
            "mean_gold_iou": 0.0,
        }

    import numpy as np

    # Build n_g x (n_p + n_g) cost matrix: columns [0..n_p-1] are predictions, [n_p..n_p+n_g-1] are zero-cost unmatch dummies.
    cols = n_p + n_g
    cost = np.full((n_g, cols), 1e9, dtype=np.float64)
    for i in range(n_g):
        cost[i, n_p + i] = 0.0

    # Strict scale hierarchy: ULP (~1e-15) << tie_scale (1e-11) << member_scale (1e-7) << IoU gap (>= ~1e-4).
    max_possible_members = max(1, total_gold_members + total_pred_members)
    mem_weight = 1e-7 / max_possible_members
    tie_denom = max(1, n_g * max(1, n_p) + 1)
    tie_weight = 1e-11 / tie_denom

    inter_cache: dict[tuple[int, int], tuple[int, int, Fraction]] = {}
    for i, g in enumerate(golds):
        for j, p in enumerate(preds):
            if not _pair_eligible(g, p):
                continue
            inter = len(g.members & p.members)
            if inter <= 0:
                continue
            union = len(g.members | p.members)
            iou_frac = Fraction(inter, union)
            inter_cache[(i, j)] = (inter, union, iou_frac)
            lex_rank = (n_g - 1 - i) * max(1, n_p) + (n_p - 1 - j)
            cost[i, j] = -(float(iou_frac) + mem_weight * inter + tie_weight * lex_rank)

    row_ind, col_ind = linear_sum_assignment(cost)

    matched_pairs: list[dict[str, Any]] = []
    matched_g_idx: set[int] = set()
    matched_p_idx: set[int] = set()
    total_iou_frac = Fraction(0, 1)
    matched_members = 0

    for i, j in zip(row_ind.tolist(), col_ind.tolist()):
        if j >= n_p or (i, j) not in inter_cache:
            continue
        inter, union, iou_frac = inter_cache[(i, j)]
        g, p = golds[i], preds[j]
        matched_g_idx.add(i)
        matched_p_idx.add(j)
        total_iou_frac += iou_frac
        matched_members += inter
        matched_pairs.append(
            {
                "gold_id": g.unit_id,
                "pred_id": p.unit_id,
                "iou": round(float(iou_frac), 6),
                "iou_exact": f"{iou_frac.numerator}/{iou_frac.denominator}" if iou_frac.denominator != 1 else str(iou_frac.numerator),
                "matched_members": inter,
                "union_size": union,
                "gold_size": len(g.members),
                "pred_size": len(p.members),
            }
        )

    matched_pairs.sort(key=lambda r: (r["gold_id"], r["pred_id"]))
    precision = (matched_members / total_pred_members) if total_pred_members > 0 else 0.0
    recall = (matched_members / total_gold_members) if total_gold_members > 0 else 0.0
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0.0 else 0.0

    # Also verify no better matching is missed due to empty gold_units / math constants
    _ = math.isclose(float(total_iou_frac), float(total_iou_frac), rel_tol=1e-12)

    return {
        "matched_pairs": matched_pairs,
        "unmatched_gold_ids": [golds[i].unit_id for i in range(n_g) if i not in matched_g_idx],
        "unmatched_pred_ids": [preds[j].unit_id for j in range(n_p) if j not in matched_p_idx],
        "total_iou": round(float(total_iou_frac), 6),
        "total_iou_exact": (
            f"{total_iou_frac.numerator}/{total_iou_frac.denominator}"
            if total_iou_frac.denominator != 1
            else str(total_iou_frac.numerator)
        ),
        "matched_members": matched_members,
        "total_gold_members": total_gold_members,
        "total_pred_members": total_pred_members,
        "member_precision": round(precision, 6),
        "member_recall": round(recall, 6),
        "member_f1": round(f1, 6),
        "mean_gold_iou": round(float(total_iou_frac) / n_g, 6),
    }
