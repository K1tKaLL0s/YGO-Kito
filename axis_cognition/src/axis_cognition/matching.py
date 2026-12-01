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
        uid = str(item.get("unit_id") or item.get("candidate_id") or item.get("target_id")
                  or item.get("candidate_ref") or item.get("id") or fallback_id)
        raw_members = item.get("members") or item.get("proposed_members") or item.get("verified_route_members") or ()
        target = str(item.get("target") or item.get("function") or item.get("function_id")
                     or item.get("derived_function") or item.get("goal") or "")
        scope = str(item.get("scope") or item.get("zone") or item.get("proof_scope") or "")
        branch = str(item.get("branch") or "")
    else:
        uid = str(getattr(item, "unit_id", None) or getattr(item, "candidate_id", None)
                  or getattr(item, "target_id", None) or fallback_id)
        raw_members = getattr(item, "members", ()) or getattr(item, "verified_route_members", ())
        target = str(getattr(item, "target", None) or getattr(item, "function", None)
                     or getattr(item, "derived_function", None) or getattr(item, "goal", None) or "")
        scope = str(getattr(item, "scope", None) or getattr(item, "proof_scope", None) or "")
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
    *,
    eligible_pairs: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Match predicted axes against gold axes with exact lexicographic tie-breaking.

    Objective hierarchy over eligible ``(target, scope, branch)`` pairs:
      1. Maximize total IoU across matched pairs (``sum(|G & P| / |G | P|)``).
      2. Among equal-IoU matchings, maximize total matched member count ``sum(|G & P|)``.
      3. Break residual exact ties deterministically by sorted ``(gold_id, pred_id)``.
    """
    import networkx as nx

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

    pairs = {}
    denominator = 1
    for i, gold in enumerate(golds):
        for j, pred in enumerate(preds):
            if not _pair_eligible(gold, pred):
                continue
            if eligible_pairs is not None and (gold.unit_id, pred.unit_id) not in eligible_pairs:
                continue
            shared = len(gold.members & pred.members)
            if not shared and eligible_pairs is None:
                continue
            union = len(gold.members) + len(pred.members) - shared
            iou = Fraction(shared, union) if union else Fraction(0)
            denominator = math.lcm(denominator, iou.denominator)
            pairs[i, j] = (shared, union, iou)

    # All IoU totals share this denominator. The second objective can gain at
    # most total_gold_members. The last objective is a base-(n_p+1) numeral:
    # each gold row prefers the lowest predicted ID, with unmatched ranked last.
    radix = n_p + 1
    identity_bound = radix ** n_g
    identity_places = [radix ** (n_g - 1 - i) for i in range(n_g)]
    graph = nx.Graph()
    for (i, j), (shared, _, iou) in pairs.items():
        scaled_iou = iou.numerator * (denominator // iou.denominator)
        main_score = scaled_iou * (total_gold_members + 1) + shared
        graph.add_edge(i, n_g + j, weight=main_score * identity_bound + (n_p - j) * identity_places[i])
    assignment = nx.max_weight_matching(graph)

    matched_pairs: list[dict[str, Any]] = []
    matched_g_idx: set[int] = set()
    matched_p_idx: set[int] = set()
    total_iou_frac = Fraction(0, 1)
    matched_members = 0

    for first, second in assignment:
        i, j = min(first, second), max(first, second) - n_g
        inter, union, iou_frac = pairs[i, j]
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
