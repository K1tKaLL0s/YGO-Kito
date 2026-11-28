"""Strict task input isolation & supervision-invariance verification (Section 3.1 & 4.3).

Prevents gold members, target sets, necessary copy counts, answer edges, or
future knowledge from leaking into natural inputs across all three task modes.
"""
from copy import deepcopy
import random
from typing import Any, Callable

from .contracts import AxisContractError, QuantityState, SampleRecord, TASK_MODES, canonical_digest

FORBIDDEN_QUERY_KEYS = frozenset({
    "target_set",
    "targets",
    "supervision",
    "gold_members",
    "verified_route_members",
    "proven_necessary_cards",
    "allowed_candidate_refs",
    "negative_certificate_ref",
    "answer_edges",
    "future_knowledge",
    "unit_required_gold",
})

WHITELIST_QUERY_KEYS = {
    "open_discovery": frozenset({
        "task_mode",
        "scope",
        "deck_ref",
        "deck",
        "card_pool_ref",
        "card_pool",
        "state_ref",
        "state",
        "environment_ref",
        "environment",
        "quantities",
        "search_budget",
    }),
    "goal_search": frozenset({
        "task_mode",
        "scope",
        "goal",
        "deck_ref",
        "deck",
        "card_pool_ref",
        "card_pool",
        "state_ref",
        "state",
        "environment_ref",
        "environment",
        "quantities",
        "search_budget",
    }),
    "unit_evaluation": frozenset({
        "task_mode",
        "scope",
        "goal",
        "requested_unit_ref",
        "requested_unit",
        "deck_ref",
        "deck",
        "card_pool_ref",
        "card_pool",
        "state_ref",
        "state",
        "environment_ref",
        "environment",
        "quantities",
        "search_budget",
    }),
}


class IsolationViolationError(AxisContractError):
    """Raised whenever forbidden supervision or task-mode leakage is detected."""


def project_natural_input(sample: SampleRecord | dict[str, Any]) -> dict[str, Any]:
    """Return a strict whitelist projection of natural inputs; never reads `supervision`."""
    raw = sample.to_dict() if isinstance(sample, SampleRecord) else dict(sample)
    query = raw.get("query")
    if not isinstance(query, dict):
        raise IsolationViolationError("sample.query must be a dict")
    mode = query.get("task_mode")
    if mode not in TASK_MODES:
        raise IsolationViolationError(f"unsupported task_mode: {mode!r}")

    leaked = FORBIDDEN_QUERY_KEYS & set(query.keys())
    if leaked:
        raise IsolationViolationError(f"forbidden supervision keys in query: {sorted(leaked)}")

    if mode == "open_discovery":
        if query.get("goal") is not None:
            raise IsolationViolationError("open_discovery must have goal=None")
        if query.get("requested_unit_ref") is not None or query.get("requested_unit") is not None:
            raise IsolationViolationError("open_discovery must not receive requested_unit")
    elif mode == "goal_search":
        if not query.get("goal"):
            raise IsolationViolationError("goal_search requires caller-supplied goal")
        if query.get("requested_unit_ref") is not None or query.get("requested_unit") is not None:
            raise IsolationViolationError("goal_search must not receive answer members")
    elif mode == "unit_evaluation":
        if not (query.get("requested_unit_ref") or query.get("requested_unit")):
            raise IsolationViolationError("unit_evaluation requires requested_unit")

    allowed = WHITELIST_QUERY_KEYS[mode]
    projected_query = {k: deepcopy(v) for k, v in query.items() if k in allowed and v is not None}

    # Ensure open_discovery / goal_search do not inject gold unit_required/unit_allocated into query.quantities.
    quantities = projected_query.get("quantities")
    if isinstance(quantities, dict):
        q = QuantityState.from_dict(quantities)
        if mode in ("open_discovery", "goal_search") and (q.unit_required or q.unit_allocated):
            raise IsolationViolationError(
                f"{mode} must not inject gold unit_required/unit_allocated in query.quantities"
            )

    return {
        "schema_version": raw["schema_version"],
        "sample_id": raw["sample_id"],
        "as_of": raw["as_of"],
        "versions": deepcopy(raw["versions"]),
        "query": projected_query,
        "natural_candidates": deepcopy((raw.get("candidate_generation") or {}).get("natural_candidates")),
    }


def _scramble_supervision(sample_dict: dict[str, Any], seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    mutated = deepcopy(sample_dict)
    sup = mutated.get("supervision") or {}
    if isinstance(sup.get("targets"), list):
        for t in sup["targets"]:
            if isinstance(t, dict):
                t["path_validity"] = rng.choice(["feasible", "infeasible", "unknown"])
                t["mechanism_feasibility"] = rng.choice(["feasible", "infeasible", "unknown"])
                t["verified_route_members"] = [f"card:{rng.randint(100000, 999999)}"]
                t["hard_requirements"] = {f"card:{rng.randint(100000, 999999)}": rng.randint(1, 3)}
                t["allowed_candidate_refs"] = [f"cand:scrambled:{rng.randint(1, 9999)}"]
                t["goal"] = "scrambled_goal_" + str(rng.randint(1, 999))
    sup["target_set_ref"] = "scrambled_ref_" + str(rng.randint(1, 999))
    sup["evidence_refs"] = ["scrambled_ev_" + str(rng.randint(1, 999))]
    sup["negative_certificate_ref"] = "scrambled_neg_" + str(rng.randint(1, 999))
    sup["scope_exhaustive"] = not bool(sup.get("scope_exhaustive", False))
    mutated["supervision"] = sup
    return mutated


def _delete_supervision(sample_dict: dict[str, Any]) -> dict[str, Any]:
    mutated = deepcopy(sample_dict)
    mutated["supervision"] = {
        "target_set_ref": None,
        "targets": [],
        "evidence_refs": [],
        "negative_certificate_ref": None,
        "scope_exhaustive": False,
    }
    return mutated


def verify_supervision_invariance(
    pipeline_fn: Callable[[dict[str, Any]], dict[str, Any]],
    sample: SampleRecord | dict[str, Any],
    *,
    seed: int = 42,
) -> dict[str, Any]:
    """Assert deleting or scrambling supervision leaves natural tensors, candidates, and traces identical."""
    raw = sample.to_dict() if isinstance(sample, SampleRecord) else deepcopy(sample)
    out_orig = pipeline_fn(raw)
    out_del = pipeline_fn(_delete_supervision(raw))
    out_scr = pipeline_fn(_scramble_supervision(raw, seed))

    d_orig = canonical_digest(out_orig)
    d_del = canonical_digest(out_del)
    d_scr = canonical_digest(out_scr)
    passed = (d_orig == d_del == d_scr)
    if not passed:
        raise IsolationViolationError(
            f"Supervision invariance failed for sample {raw.get('sample_id')}: "
            f"orig={d_orig[:12]}, deleted={d_del[:12]}, scrambled={d_scr[:12]}"
        )
    return {
        "sample_id": raw.get("sample_id"),
        "passed": True,
        "digest": d_orig,
    }
