"""v1.3.2 Section 6 evaluation metrics, M1 hard gates G1-G6, and Table 6.3 separation."""
import random
from typing import Any, Callable, Optional

from .contracts import QuantityState
from .hard_rules import check_deck_compatibility, check_state_readiness, check_unit_completeness
from .matching import match_predicted_axes


def group_bootstrap_ci(
    grouped_scores: dict[str, list[float]],
    *,
    repetitions: int = 500,
    seed: int = 17,
) -> dict[str, Any]:
    keys = sorted(k for k, v in grouped_scores.items() if v)
    if not keys:
        return {"lower": None, "upper": None, "groups": 0}
    rng = random.Random(seed)
    means = []
    for _ in range(repetitions):
        vals = [x for _ in keys for x in grouped_scores[rng.choice(keys)]]
        if vals:
            means.append(sum(vals) / len(vals))
    means.sort()
    return {
        "lower": round(means[int(0.025 * (len(means) - 1))], 4),
        "upper": round(means[int(0.975 * (len(means) - 1))], 4),
        "groups": len(keys),
    }


def _candidate_matches_target(cand: dict[str, Any], target: dict[str, Any]) -> bool:
    t_refs = set(target.get("allowed_candidate_refs") or ())
    if cand.get("candidate_id") in t_refs:
        return True
    t_mems = set(target.get("verified_route_members") or ())
    c_mems = set(cand.get("members") or ())
    if not t_mems or not c_mems:
        return False
    if t_mems == c_mems:
        return True
    inter = len(t_mems & c_mems)
    union = len(t_mems | c_mems)
    if 100 * inter >= 67 * union:
        return True
    if t_mems <= c_mems and len(c_mems) <= len(t_mems) + 2:
        return True
    return False


def _matched_ranks(candidates, targets, scope):
    """Assign eligible targets once, preserving each candidate's original retrieval rank."""
    gold = [dict(t, unit_id=str(t.get("target_id") or f"gold:{i}")) for i, t in enumerate(targets)]
    predicted = {}
    ranks = {}
    for rank, candidate in enumerate(candidates, 1):
        identity = str(candidate.get("candidate_id") or f"pred:{rank}")
        if identity in predicted:
            continue
        predicted[identity] = dict(candidate, unit_id=identity, scope=candidate.get("scope") or scope)
        ranks[identity] = rank
    eligible = {(t["unit_id"], cid) for t in gold for cid, c in predicted.items()
                if _candidate_matches_target(c, t)}
    pairs = match_predicted_axes(predicted.values(), gold, eligible_pairs=eligible)["matched_pairs"]
    return [ranks[p["pred_id"]] for p in pairs]


def evaluate_g1_hard_rules(samples: list[dict[str, Any]], store) -> dict[str, Any]:
    total = 0
    illegal_passes = 0
    correct = 0
    unknown_cnt = 0
    for s in samples:
        q_raw = (s.get("query") or {}).get("quantities") or {}
        q = QuantityState.from_dict(q_raw)
        scope = (s.get("query") or {}).get("scope", "deck_only")
        flags = (s.get("query") or {}).get("state") or {}
        banlist_section = ((s.get("versions") or {}).get("banlist")) or (s.get("query") or {}).get("environment_ref")
        unit_locks = tuple(flags.get("unit_locks") or ())
        deck_locks = tuple(flags.get("deck_locks") or ())
        extra_needed = int(flags.get("extra_slots_needed", 0))
        extra_avail = flags.get("extra_slots_available")
        members = tuple(((s.get("query") or {}).get("requested_unit") or {}).get("members") or ())

        c1 = check_unit_completeness(q, members)
        c2 = check_deck_compatibility(
            quantities=q,
            unit_members=members,
            store=store,
            scope=scope,
            unit_locks=unit_locks,
            deck_locks=deck_locks,
            extra_slots_needed=extra_needed,
            extra_slots_available=extra_avail,
            banlist_section=banlist_section,
        )
        c3 = check_state_readiness(quantities=q, state_flags=flags)

        # Overall hard-rule judgment: infeasible if any infeasible; unknown if any unknown and none infeasible; else feasible
        statuses = (c1.status, c2.status, c3.status)
        if "infeasible" in statuses:
            pred = "infeasible"
        elif "unknown" in statuses:
            pred = "unknown"
        else:
            pred = "feasible"

        expected = (s.get("supervision") or {}).get("expected_hard_rule_status")
        if expected not in ("feasible", "infeasible", "unknown"):
            continue
        total += 1
        if pred == "unknown" and expected != "unknown":
            unknown_cnt += 1
        if expected == "infeasible" and pred == "feasible":
            illegal_passes += 1
        if pred == expected:
            correct += 1

    return {
        "gate": "G1_hard_rules",
        "total": total,
        "correct": correct,
        "illegal_passes": illegal_passes,
        "unknown_on_known": unknown_cnt,
        "passed": (total > 0 and illegal_passes == 0 and correct == total),
    }


def evaluate_g2_counterfactuals(
    samples: list[dict[str, Any]],
    score_fn: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    by_dim: dict[str, dict[str, int]] = {}
    known_total = 0
    correct = 0
    rejected = 0
    wrong = 0

    for s in samples:
        sup = s.get("supervision") or {}
        expected = sup.get("expected_verdict")
        dim = sup.get("counterfactual_dimension", "mechanism")
        if expected not in ("feasible", "infeasible"):
            continue
        known_total += 1
        bucket = by_dim.setdefault(dim, {"total": 0, "correct": 0, "wrong": 0, "unknown": 0})
        bucket["total"] += 1

        res = score_fn(s)
        cands = res.get("candidates") or []
        top = cands[0] if cands else None
        if top is None:
            pred = "unknown"
        else:
            comp_s = top.get("completeness", {}).get("status")
            compat_s = top.get("compatibility", {}).get("status")
            ready_s = top.get("state_readiness", {}).get("status")
            if "infeasible" in (comp_s, compat_s, ready_s):
                pred = "infeasible"
            elif top.get("probability", 0.5) >= 0.5:
                pred = "feasible"
            elif top.get("probability", 0.5) <= 0.35:
                pred = "infeasible"
            else:
                pred = "unknown"

        if pred == "unknown":
            rejected += 1
            bucket["unknown"] += 1
        elif pred == expected:
            correct += 1
            bucket["correct"] += 1
        else:
            wrong += 1
            bucket["wrong"] += 1

    acc = (correct / known_total) if known_total else 0.0
    rej_rate = (rejected / known_total) if known_total else 0.0
    return {
        "gate": "G2_counterfactual_and_rejection",
        "known_total": known_total,
        "correct": correct,
        "wrong": wrong,
        "unknown_rejected": rejected,
        "accuracy": round(acc, 4),
        "rejection_rate": round(rej_rate, 4),
        "by_dimension": by_dim,
        "passed": (known_total > 0 and acc >= 0.95 and rej_rate <= 0.05),
    }


def evaluate_g3_g4_g5(
    *,
    open_samples: list[dict[str, Any]],
    cross_deck_samples: list[dict[str, Any]],
    g5_samples: list[dict[str, Any]],
    score_fn: Callable[[dict[str, Any]], dict[str, Any]],
    store,
    k: int = 10,
) -> dict[str, Any]:
    """Compute G3 (Recall@10), G4 (precision, slot match, FPRs, cross-deck), and G5 (generalization strata)."""
    pos_targets = 0
    pos_recalled = 0
    formal_emitted = 0
    formal_correct = 0
    slot_matched = 0
    open_no_axis_total = 0
    open_no_axis_fp = 0
    unit_neg_total = 0
    unit_neg_fp = 0
    mrr_sum = 0.0
    cand_counts = []

    for s in open_samples:
        sup = s.get("supervision") or {}
        targets = sup.get("targets") or []
        res = score_fn(s)
        cands = res.get("candidates") or []
        topk = cands[:k]
        cand_counts.append(len(topk))

        # Controlled negative: open provably no-axis
        if sup.get("controlled_negative_kind") == "open_no_axis":
            open_no_axis_total += 1
            emitted = [c for c in topk if c.get("probability", 0.0) >= 0.5]
            if emitted:
                open_no_axis_fp += 1
            continue
        if sup.get("controlled_negative_kind") == "impossible_goal_or_unit":
            unit_neg_total += 1
            emitted = [c for c in topk if c.get("probability", 0.0) >= 0.5]
            if emitted:
                unit_neg_fp += 1
            continue
        if sup.get("is_boundary_unknown"):
            continue

        feasible = [t for t in targets if t.get("mechanism_feasibility") == "feasible"]
        scope = (s.get("query") or {}).get("scope", "")
        ranks = _matched_ranks(topk, feasible, scope)
        pos_targets += len(feasible)
        pos_recalled += len(ranks)
        mrr_sum += sum(1.0 / rank for rank in ranks)
        emitted = [c for c in topk if c.get("probability", 0.0) >= 0.5]
        hits = len(_matched_ranks(emitted, feasible, scope))
        formal_emitted += len(emitted)
        formal_correct += hits
        slot_matched += hits

    recall_at_10 = (pos_recalled / pos_targets) if pos_targets else 0.0
    precision = (formal_correct / formal_emitted) if formal_emitted else 0.0
    slot_match_rate = (slot_matched / pos_targets) if pos_targets else 0.0
    open_no_axis_fpr = (open_no_axis_fp / open_no_axis_total) if open_no_axis_total else 0.0
    unit_neg_fpr = (unit_neg_fp / unit_neg_total) if unit_neg_total else 0.0

    # Cross-deck compatibility (G4 part 2)
    cd_total = 0
    cd_correct = 0
    cd_reject = 0
    cd_illegal_pass = 0
    for s in cross_deck_samples:
        sup = s.get("supervision") or {}
        expected = sup.get("expected_compatibility")
        if expected not in ("feasible", "infeasible"):
            continue
        cd_total += 1
        q = QuantityState.from_dict((s.get("query") or {}).get("quantities") or {})
        flags = (s.get("query") or {}).get("state") or {}
        banlist_section = ((s.get("versions") or {}).get("banlist")) or (s.get("query") or {}).get("environment_ref")
        members = tuple(((s.get("query") or {}).get("requested_unit") or {}).get("members") or ())
        verdict = check_deck_compatibility(
            quantities=q,
            unit_members=members,
            store=store,
            scope=(s.get("query") or {}).get("scope", "deck_only"),
            unit_locks=tuple(flags.get("unit_locks") or ()),
            deck_locks=tuple(flags.get("deck_locks") or ()),
            extra_slots_needed=int(flags.get("extra_slots_needed", 0)),
            extra_slots_available=flags.get("extra_slots_available"),
            banlist_section=banlist_section,
        )
        if verdict.status == "unknown":
            cd_reject += 1
        elif verdict.status == expected:
            cd_correct += 1
        elif expected == "infeasible" and verdict.status == "feasible":
            cd_illegal_pass += 1

    cd_acc = (cd_correct / cd_total) if cd_total else 0.0
    cd_rej_rate = (cd_reject / cd_total) if cd_total else 0.0

    # G5 Generalization challenge across 4 primary strata
    strata = ("unseen_card", "unseen_family", "unseen_combo", "zero_cooccurrence")
    strata_stats = {st: {"targets": 0, "recalled": 0, "emitted": 0, "correct": 0, "groups": set(), "grouped_hits": {}} for st in strata}
    for s in g5_samples:
        sup = s.get("supervision") or {}
        st = sup.get("g5_stratum")
        if st not in strata_stats:
            continue
        gid = s.get("source_group_id")
        strata_stats[st]["groups"].add(gid)
        res = score_fn(s)
        topk = (res.get("candidates") or [])[:k]
        emitted = [c for c in topk if c.get("probability", 0.0) >= 0.5]
        targets = sup.get("targets") or []
        feasible = [t for t in targets if t.get("mechanism_feasibility") == "feasible"]
        scope = (s.get("query") or {}).get("scope", "")
        hits = len(_matched_ranks(emitted, feasible, scope))
        strata_stats[st]["targets"] += len(feasible)
        strata_stats[st]["recalled"] += len(_matched_ranks(topk, feasible, scope))
        strata_stats[st]["correct"] += hits
        strata_stats[st]["emitted"] += len(emitted)
        if feasible:
            strata_stats[st]["grouped_hits"].setdefault(gid, []).extend([1.0] * hits + [0.0] * (len(feasible) - hits))

    g5_tot_t = sum(v["targets"] for v in strata_stats.values())
    g5_tot_rec = sum(v["recalled"] for v in strata_stats.values())
    g5_tot_em = sum(v["emitted"] for v in strata_stats.values())
    g5_tot_cor = sum(v["correct"] for v in strata_stats.values())
    g5_recall = (g5_tot_rec / g5_tot_t) if g5_tot_t else 0.0
    g5_prec = (g5_tot_cor / g5_tot_em) if g5_tot_em else 0.0
    g5_eff_rate = (g5_tot_cor / g5_tot_t) if g5_tot_t else 0.0

    g5_strata_out = {}
    for st, v in strata_stats.items():
        r_st = (v["recalled"] / v["targets"]) if v["targets"] else 0.0
        g5_strata_out[st] = {
            "source_groups": len(v["groups"]),
            "targets": v["targets"],
            "recalled": v["recalled"],
            "recall_at_10": round(r_st, 4),
            "emitted": v["emitted"],
            "effective_matches": v["correct"],
            "ci95": group_bootstrap_ci(v["grouped_hits"]),
        }

    return {
        "G3_open_discovery": {
            "positive_targets": pos_targets,
            "recalled": pos_recalled,
            "recall_at_10": round(recall_at_10, 4),
            "mean_candidates": round(sum(cand_counts) / len(cand_counts), 2) if cand_counts else 0.0,
            "mrr": round(mrr_sum / pos_targets, 4) if pos_targets else 0.0,
            "passed": (pos_targets > 0 and recall_at_10 >= 0.90),
        },
        "G4_final_structure_and_compatibility": {
            "formal_emitted": formal_emitted,
            "formal_correct": formal_correct,
            "formal_precision": round(precision, 4),
            "slot_match_rate": round(slot_match_rate, 4),
            "open_no_axis_total": open_no_axis_total,
            "open_no_axis_fp": open_no_axis_fp,
            "open_no_axis_fpr": round(open_no_axis_fpr, 4),
            "unit_neg_total": unit_neg_total,
            "unit_neg_fp": unit_neg_fp,
            "unit_neg_fpr": round(unit_neg_fpr, 4),
            "cross_deck_total": cd_total,
            "cross_deck_correct": cd_correct,
            "cross_deck_accuracy": round(cd_acc, 4),
            "cross_deck_rejection_rate": round(cd_rej_rate, 4),
            "cross_deck_illegal_passes": cd_illegal_pass,
            "passed": (
                formal_emitted > 0
                and precision >= 0.90
                and slot_match_rate >= 0.90
                and open_no_axis_fpr <= 0.05
                and unit_neg_fpr <= 0.05
                and cd_total >= 30
                and cd_acc >= 0.90
                and cd_rej_rate <= 0.10
                and cd_illegal_pass == 0
            ),
        },
        "G5_basic_generalization": {
            "total_targets": g5_tot_t,
            "recall_at_10": round(g5_recall, 4),
            "precision": round(g5_prec, 4),
            "effective_discovery_rate": round(g5_eff_rate, 4),
            "strata": g5_strata_out,
            "passed": (
                g5_tot_t >= 40
                and g5_recall >= 0.80
                and all(v["recall_at_10"] >= 0.70 for v in g5_strata_out.values())
                and g5_prec >= 0.85
                and g5_eff_rate >= 0.70
            ),
        },
    }


def evaluate_g6_engineering(
    *,
    peak_vram_mb: float,
    asset_total_gb: float,
    p95_latency_ms: float,
    engine_fallback_p95_ms: Optional[float] = None,
    adapter_and_rollback_ok: bool = True,
) -> dict[str, Any]:
    return {
        "gate": "G6_engineering_and_shadow",
        "peak_vram_mb": peak_vram_mb,
        "vram_ok": peak_vram_mb <= 7.0 * 1024,
        "asset_total_gb": asset_total_gb,
        "storage_ok": asset_total_gb <= 30.0,
        "p95_latency_ms": p95_latency_ms,
        "engine_fallback_p95_ms": engine_fallback_p95_ms,
        "adapter_and_rollback_ok": adapter_and_rollback_ok,
        "passed": (peak_vram_mb <= 7.0 * 1024 and asset_total_gb <= 30.0 and adapter_and_rollback_ok),
    }
