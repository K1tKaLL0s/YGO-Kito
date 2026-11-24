"""Deterministic hard-rule checker guaranteeing zero illegal passes (G1 & Section 1.3.4)."""
from collections import Counter
from typing import Any, Optional

from .contracts import QuantityState, TriStateEvidence
from .facts_and_index import CardFactStore


def check_unit_completeness(quantities: QuantityState, members: tuple[str, ...]) -> TriStateEvidence:
    """Evaluate unit_completeness strictly from unit_required vs unit_allocated (never deck_inventory)."""
    if not quantities.unit_required:
        return TriStateEvidence(
            status="unknown",
            unknown_reason="unit_required_not_specified",
            verification_scope="unit_only",
        )
    missing = {}
    for ref, req_n in sorted(quantities.unit_required.items()):
        alloc_n = quantities.unit_allocated.get(ref, 0)
        if alloc_n < req_n:
            missing[ref] = {"required": req_n, "allocated": alloc_n}
    if missing:
        return TriStateEvidence(
            status="infeasible",
            certificate_ref="hard_rule:unit_allocation_shortfall:" + ",".join(sorted(missing)),
            unknown_reason=None,
            verification_scope="unit_only",
        )
    return TriStateEvidence(
        status="feasible",
        evidence_refs=("hard_rule:unit_required_satisfied_by_unit_allocated",),
        verification_scope="unit_only",
    )


def check_deck_compatibility(
    *,
    quantities: QuantityState,
    unit_members: tuple[str, ...],
    store: Optional[CardFactStore] = None,
    scope: str = "deck_only",
    unit_locks: tuple[str, ...] = (),
    deck_locks: tuple[str, ...] = (),
    extra_slots_needed: int = 0,
    extra_slots_available: Optional[int] = None,
    banlist_section: Optional[str] = None,
    banlist_limits: Optional[dict[int, int]] = None,
) -> TriStateEvidence:
    """Evaluate deck_compatibility: banlist, deck_inventory fulfillment, extra capacity, and lock conflicts."""
    if quantities.deck_inventory is None:
        return TriStateEvidence(
            status="unknown",
            unknown_reason="deck_inventory_missing",
            verification_scope=scope,
        )

    # 1. Banlist & alias combined limits
    if store is not None:
        alias_counts: Counter[int] = Counter()
        for ref, cnt in quantities.deck_inventory.items():
            if ref.startswith("card:") and ref[5:].isdigit():
                cid = int(ref[5:])
                fact = store.get(cid)
                if fact is None or not (fact.ot & 1) or (fact.card_type & 0x4000):
                    return TriStateEvidence(
                        status="infeasible",
                        certificate_ref=f"hard_rule:illegal_or_unknown_card:{ref}",
                        verification_scope=scope,
                    )
                alias_counts[fact.alias or cid] += cnt
        for alias_id, total_cnt in alias_counts.items():
            limit = store.limit_for(alias_id, banlist_section, custom_limits=banlist_limits)
            if total_cnt > limit:
                return TriStateEvidence(
                    status="infeasible",
                    certificate_ref=f"hard_rule:banlist_limit_exceeded:card:{alias_id}:{total_cnt}>{limit}",
                    verification_scope=scope,
                )

    # 2. Check receiver deck inventory against unit_required (for deck_only)
    if scope == "deck_only" and quantities.unit_required:
        shortfall = []
        for ref, req_n in sorted(quantities.unit_required.items()):
            inv_n = quantities.deck_inventory.get(ref, 0)
            if inv_n < req_n:
                shortfall.append(f"{ref}({inv_n}<{req_n})")
        if shortfall:
            return TriStateEvidence(
                status="infeasible",
                certificate_ref="hard_rule:deck_inventory_shortfall:" + ",".join(shortfall),
                verification_scope=scope,
            )

    # 3. Extra deck capacity check
    if extra_slots_available is not None and extra_slots_needed > extra_slots_available:
        return TriStateEvidence(
            status="infeasible",
            certificate_ref=f"hard_rule:extra_capacity_exceeded:{extra_slots_needed}>{extra_slots_available}",
            verification_scope=scope,
        )

    # 4. Deterministic irreversible lock/conflict checks (e.g., summon lock vs needed summon type, macro vs grave cost)
    conflict_pairs = {
        ("macro_cosmos_banish_replacement", "send_to_grave_cost"),
        ("special_summon_lock_dark_only", "requires_light_special_summon"),
        ("no_special_summon_lock", "requires_special_summon"),
        ("extra_deck_lock", "requires_extra_summon"),
    }
    lock_set_u = set(unit_locks)
    lock_set_d = set(deck_locks)
    for a, b in conflict_pairs:
        if (a in lock_set_u and b in lock_set_d) or (b in lock_set_u and a in lock_set_d) or (
            a in lock_set_u and b in lock_set_u
        ):
            return TriStateEvidence(
                status="infeasible",
                certificate_ref=f"hard_rule:irreversible_conflict:{a}_vs_{b}",
                verification_scope=scope,
            )

    return TriStateEvidence(
        status="feasible",
        evidence_refs=("hard_rule:deck_compatibility_passed",),
        verification_scope=scope,
    )


def check_state_readiness(
    *,
    quantities: QuantityState,
    state_flags: Optional[dict[str, Any]] = None,
) -> TriStateEvidence:
    """Evaluate state_readiness strictly from state_accessible, reserved_resources, and state flags."""
    if quantities.state_accessible is None:
        return TriStateEvidence(
            status="unknown",
            unknown_reason="state_accessible_not_observed",
            verification_scope="live_state",
        )

    flags = state_flags or {}
    # Check face-down / negated / OPT exhausted / active player locks
    if flags.get("target_negated") is True:
        return TriStateEvidence(
            status="infeasible",
            certificate_ref="hard_rule:state_effect_negated",
            verification_scope="live_state",
        )
    if flags.get("requires_face_up") is True and flags.get("is_face_down") is True:
        return TriStateEvidence(
            status="infeasible",
            certificate_ref="hard_rule:state_face_down_conflict",
            verification_scope="live_state",
        )
    if flags.get("opt_already_used") is True:
        return TriStateEvidence(
            status="infeasible",
            certificate_ref="hard_rule:state_once_per_turn_exhausted",
            verification_scope="live_state",
        )
    if flags.get("active_player_lock_conflict") is True:
        return TriStateEvidence(
            status="infeasible",
            certificate_ref="hard_rule:state_player_lock_conflict",
            verification_scope="live_state",
        )

    reserved = quantities.reserved_resources or {}
    reusable = set(flags.get("reusable_resources") or ())
    if quantities.unit_required:
        for ref, req_n in sorted(quantities.unit_required.items()):
            acc = quantities.state_accessible.get(ref, 0)
            res = 0 if ref in reusable else reserved.get(ref, 0)
            net = acc - res
            if net < req_n:
                return TriStateEvidence(
                    status="infeasible",
                    certificate_ref=f"hard_rule:state_accessible_insufficient:{ref}:{net}<{req_n}",
                    verification_scope="live_state",
                )

    return TriStateEvidence(
        status="feasible",
        evidence_refs=("hard_rule:state_readiness_satisfied",),
        verification_scope="live_state",
    )


def evaluate_gravekeeper_spiritualist_counterfactual(
    *,
    spiritualist_allocated: int,
    other_gk_allocated: int,
    deck_inventory: dict[str, int],
    state_accessible: Optional[dict[str, int]] = None,
) -> dict[str, Any]:
    """Explicitly check Gravekeeper's Spiritualist fusion (requires Spiritualist + 1 other GK)."""
    total_gk = spiritualist_allocated + other_gk_allocated
    q = QuantityState(
        unit_required={"card:spiritualist": 1, "group:gravekeeper_materials": 2},
        unit_allocated={
            "card:spiritualist": spiritualist_allocated,
            "group:gravekeeper_materials": total_gk,
        },
        deck_inventory=deck_inventory,
        state_accessible=state_accessible,
    )
    comp = check_unit_completeness(q, ("card:spiritualist", "group:gravekeeper_materials"))
    state_v = check_state_readiness(quantities=q)
    return {
        "spiritualist_allocated": spiritualist_allocated,
        "other_gk_allocated": other_gk_allocated,
        "total_materials_allocated": total_gk,
        "unit_completeness": comp.to_dict(),
        "state_readiness": state_v.to_dict(),
        "fusion_material_satisfied": (comp.status == "feasible"),
    }
