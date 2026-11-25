"""D4 workflow: screen CandidateCardPool from card-ID-free ConstructionPool and re-screen gaps."""
from collections import defaultdict
from typing import Any, Iterable, Optional

from .contracts import SCHEMA_VERSION, canonical_digest
from .facts_and_index import CardFact, CardFactStore, EXTRA_TYPE_MASK, GENERIC_EXCLUDED_FIELDS, GENERIC_EXCLUDED_SETCODES, PredicateInvertedIndex
from .mechanism_enrichment import build_cross_effect_links, extract_summon_procedures, stratify_mechanism_package

_TAG_TO_ROLES = {
    "检索": ("search",),
    "加入手牌": ("search",),
    "特召": ("special_summon",),
    "送墓": ("send_grave",),
    "卡组送墓": ("send_grave",),
    "盲堆": ("send_grave",),
    "精堆": ("send_grave",),
    "墓地送墓": ("send_grave",),
    "墓地效果": ("send_grave", "recover", "fusion"),
    "融合召唤": ("fusion",),
    "墓地融合": ("fusion", "send_grave"),
    "同调召唤": ("synchro",),
    "超量召唤": ("xyz",),
    "连接召唤": ("link",),
    "仪式召唤": ("ritual",),
    "效果无效": ("negate_disrupt",),
    "发动无效": ("negate_disrupt",),
    "干扰": ("negate_disrupt", "removal"),
    "破坏": ("removal",),
    "除外": ("removal",),
    "回收": ("recover",),
    "抽卡": ("draw",),
    "泛用": ("standalone_generic",),
    "手坑": ("standalone_generic",),
}


def _match_predicate(fact: CardFact, pred: dict[str, Any]) -> bool:
    field = pred.get("field")
    value = pred.get("value")
    if field == "setcode":
        try:
            target_sc = int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)
            return target_sc in fact.setcodes
        except (TypeError, ValueError):
            return False
    if field == "race":
        return fact.race == value
    if field == "attribute":
        return fact.attribute == value
    if field == "name_contains":
        return isinstance(value, str) and value in fact.name
    if field == "archetype_field":
        return isinstance(value, str) and value in fact.archetype_fields
    if field == "type_mask":
        return bool(fact.card_type & int(value))
    return False


def _extract_pool_spec(construction_pool: dict[str, Any], theme_predicates: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    predicates: list[dict[str, Any]] = [dict(p) for p in theme_predicates if isinstance(p, dict)]
    for p in construction_pool.get("theme_predicates") or ():
        if isinstance(p, dict) and p not in predicates:
            predicates.append(dict(p))

    desired_functions: list[str] = []
    node_reqs: list[dict[str, Any]] = []
    for f in construction_pool.get("desired_functions") or ():
        s = str(f).strip()
        if s and s not in desired_functions:
            desired_functions.append(s)
    for node in construction_pool.get("nodes") or ():
        if not isinstance(node, dict):
            continue
        tags = [t.get("value") for t in (node.get("tags") or ()) if isinstance(t, dict) and t.get("dimension") in ("effect", "effect_type", "role") and t.get("value")]
        for tv in tags:
            if tv not in desired_functions:
                desired_functions.append(tv)
        for t in node.get("tags") or ():
            if isinstance(t, dict) and t.get("dimension") == "field" and isinstance(t.get("value"), str) and t["value"].startswith("setcode:"):
                sc_str = t["value"].split(":", 1)[1]
                if sc_str.isdigit():
                    sc_pred = {"field": "setcode", "value": int(sc_str)}
                    if sc_pred not in predicates:
                        predicates.append(sc_pred)
        reqs = node.get("requirements") or {}
        if reqs or tags:
            node_reqs.append({"node_id": str(node.get("node_id") or ""), "tags": tags, "requirements": dict(reqs)})

    return {
        "predicates": predicates,
        "desired_functions": desired_functions,
        "node_reqs": node_reqs,
        "connectors": list(construction_pool.get("connectors") or ()),
    }


def _banlist_max_copies(
    cid: int,
    fact: CardFact,
    banlist_limits: Optional[dict[int, int]],
) -> int:
    if not banlist_limits:
        return 3
    canon = fact.alias if (fact.alias and fact.alias in banlist_limits) else cid
    return int(banlist_limits.get(canon, banlist_limits.get(cid, 3)))


def _score_pool_card(
    fact: CardFact,
    spec: dict[str, Any],
    *,
    max_copies: int,
    core_refs: set[str],
    core_setcodes: set[int],
    missing_queries: list[dict[str, Any]] = (),
    current_deck: Optional[dict[int, int]] = None,
) -> dict[str, Any]:
    archetype_hit = any(_match_predicate(fact, p) for p in spec["predicates"])
    ref_hit = (
        any(q in core_refs for q in fact.quoted_refs)
        or (fact.name in core_refs)
        or bool(set(fact.archetype_fields) & core_refs)
        or bool(set(fact.archetype_setcodes) & core_setcodes)
    )
    filled_functions: list[str] = []
    matched_nodes: list[str] = []

    card_eff_tags = set(fact.tags.get("effect", ())) | set(fact.semantic_roles) | set(fact.connectors)
    for func in spec["desired_functions"]:
        roles = _TAG_TO_ROLES.get(func, (func,))
        if func in card_eff_tags or (set(roles) & set(fact.semantic_roles)):
            filled_functions.append(func)
        elif func == "盲堆" and ("random" in (fact.desc or "") or "从卡组上面把" in (fact.desc or "") or "送去墓地" in (fact.desc or "")) and "send_grave" in fact.semantic_roles:
            filled_functions.append(func)
        elif func == "精堆" and "send_grave" in fact.semantic_roles and ("选1" in (fact.desc or "") or "从卡组" in (fact.desc or "")):
            filled_functions.append(func)

    for nr in spec["node_reqs"]:
        nid = nr["node_id"]
        reqs = nr["requirements"]
        tag_ok = any(t in card_eff_tags or (set(_TAG_TO_ROLES.get(t, ())) & set(fact.semantic_roles)) for t in nr["tags"])
        req_ok = False
        if reqs.get("from_zone") == "deck" and reqs.get("to_zone") == "grave" and "send_grave" in fact.semantic_roles:
            req_ok = True
        if reqs.get("trigger") == "sent_to_grave" and ("被效果送去墓地" in (fact.desc or "") or "从手卡·卡组送去墓地" in (fact.desc or "")):
            req_ok = True
        if tag_ok or req_ok:
            matched_nodes.append(nid)

    gap_hits = 0
    for q in missing_queries or ():
        if _match_predicate(fact, q):
            gap_hits += 1

    if archetype_hit:
        role_bucket = "axis_core"
    elif matched_nodes and (ref_hit or not fact.is_extra):
        role_bucket = "cross_effect_bridge" if ref_hit or fact.archetype_setcodes else "generic_utility"
    elif ref_hit:
        role_bucket = "summon_companion"
    elif fact.generic_role in ("handtrap", "consistency_spell", "board_breaker", "trap_disruption", "generic_extra"):
        role_bucket = "generic_utility"
    else:
        role_bucket = "candidate"

    score = (
        4.0 * float(archetype_hit)
        + 2.5 * float(ref_hit)
        + 2.2 * float(gap_hits)
        + 1.4 * len(matched_nodes)
        + 0.7 * len(filled_functions)
        + (0.9 if fact.generic_role in ("handtrap", "consistency_spell", "board_breaker") else 0.0)
        + (0.35 if current_deck and fact.card_id in current_deck else 0.0)
        + 0.05 * min(3, max_copies)
    )
    if "has_restriction" in fact.semantic_roles:
        score -= 0.1
    if max_copies == 1:
        score += 0.05

    conditions: list[str] = []
    if max_copies < 3:
        conditions.append(f"banlist_limit={max_copies}")
    if "has_restriction" in fact.semantic_roles and fact.tags.get("restriction"):
        conditions.extend(f"restriction:{r}" for r in fact.tags["restriction"][:3])
    if fact.tags.get("condition"):
        conditions.extend(f"condition:{c}" for c in fact.tags["condition"][:2])

    return {
        "card_id": fact.card_id,
        "name": fact.name,
        "zone": "extra" if fact.is_extra else "main",
        "max_legal_copies": max_copies,
        "filled_functions": filled_functions,
        "matched_nodes": matched_nodes,
        "role_bucket": role_bucket,
        "generic_role": fact.generic_role,
        "conditions": conditions,
        "prerequisites": list(fact.quoted_refs[:4]),
        "score": round(score, 4),
        "evidence_refs": [
            f"bucket:{role_bucket}",
            *(["archetype_match"] if archetype_hit else []),
            *(["cross_ref_match"] if ref_hit else []),
            *(["gap_match"] if gap_hits else []),
        ],
    }


def screen_candidates_for_pool(
    store: CardFactStore,
    pred: PredicateInvertedIndex,
    construction_pool: dict[str, Any],
    legal_pool: Iterable[int],
    *,
    banlist_limits: Optional[dict[int, int]] = None,
    banlist_section: Optional[str] = None,
    theme_predicates: Iterable[dict[str, Any]] = (),
    current_deck: Optional[dict[int, int]] = None,
    limit: int = 128,
    catalog: Any = None,
    assets: Any = None,
) -> dict[str, Any]:
    """D4 screening: project a card-ID-free ConstructionPool onto legal_pool to return CandidateCardPool."""
    _ = pred
    spec = _extract_pool_spec(construction_pool, theme_predicates)
    pool_sha = canonical_digest({"construction_pool": construction_pool, "theme_predicates": spec["predicates"]})
    legal_ids = [int(c) for c in legal_pool]

    # Pre-collect archetype refs from core hits inside legal_pool
    core_refs: set[str] = set()
    core_setcodes: set[int] = set()
    eligible_facts: list[tuple[CardFact, int]] = []
    for cid in legal_ids:
        fact = store.get(cid)
        if fact is None:
            continue
        max_c = _banlist_max_copies(cid, fact, banlist_limits)
        if max_c <= 0:
            continue
        eligible_facts.append((fact, max_c))
        if any(_match_predicate(fact, p) for p in spec["predicates"]):
            core_refs.add(fact.name)
            core_refs.update(fact.archetype_fields)
            core_refs.update(fact.quoted_refs)
            core_setcodes.update(sc for sc in fact.archetype_setcodes if sc not in GENERIC_EXCLUDED_SETCODES)

    scored_rows = []
    for fact, max_c in eligible_facts:
        row = _score_pool_card(
            fact,
            spec,
            max_copies=max_c,
            core_refs=core_refs,
            core_setcodes=core_setcodes,
            current_deck=current_deck,
        )
        if row["score"] > 0.2 or (current_deck and fact.card_id in current_deck):
            scored_rows.append(row)

    scored_rows.sort(key=lambda r: (-r["score"], 0 if r["zone"] == "main" else 1, r["card_id"]))

    # Ensure balanced quota across core, extra targets, cross-effect bridges & staples
    selected: list[dict[str, Any]] = []
    seen_cids: set[int] = set()
    for bucket in ("axis_core", "cross_effect_bridge", "summon_companion", "generic_utility", "candidate"):
        cap = limit if bucket == "candidate" else max(16, limit // 3)
        taken = 0
        for row in scored_rows:
            if len(selected) >= limit or taken >= cap:
                break
            if row["role_bucket"] == bucket and row["card_id"] not in seen_cids:
                selected.append(row)
                seen_cids.add(row["card_id"])
                taken += 1
    for row in scored_rows:
        if len(selected) >= limit:
            break
        if row["card_id"] not in seen_cids:
            selected.append(row)
            seen_cids.add(row["card_id"])

    by_function: dict[str, list[int]] = defaultdict(list)
    for row in selected:
        for fn in row["filled_functions"]:
            by_function[fn].append(row["card_id"])
    unfilled_functions = [fn for fn in spec["desired_functions"] if not by_function.get(fn)]

    # Synthesize D1-stratified mechanism group summary over screened core/bridge cards
    screened_counts = {row["card_id"]: row["max_legal_copies"] for row in selected[:48]}
    summon_procs = extract_summon_procedures(store, screened_counts, catalog=catalog, assets=assets)
    cross_links = build_cross_effect_links(store, screened_counts, catalog=catalog, assets=assets)
    core_members = [row["card_id"] for row in selected if row["role_bucket"] in ("axis_core", "cross_effect_bridge")][:16]
    mechanism_groups = (
        [stratify_mechanism_package(store, core_members, screened_counts, summon_procs, cross_links, evidence_refs=("pool_screening",))]
        if core_members
        else []
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "candidate_card_pool",
        "construction_pool_sha256": pool_sha,
        "legal_pool_count": len(legal_ids),
        "screened_count": len(selected),
        "banlist_mode": "enforced" if (banlist_section or banlist_limits) else "ignored",
        "banlist_section": banlist_section,
        "candidates": selected,
        "candidate_ids": [r["card_id"] for r in selected],
        "by_function": dict(by_function),
        "unfilled_functions": unfilled_functions,
        "mechanism_groups": mechanism_groups,
    }


def supplement_candidates_for_gaps(
    store: CardFactStore,
    pred: PredicateInvertedIndex,
    construction_pool: dict[str, Any],
    legal_pool: Iterable[int],
    existing_candidate_pool: dict[str, Any],
    gaps: Iterable[dict[str, Any]],
    *,
    banlist_limits: Optional[dict[int, int]] = None,
    banlist_section: Optional[str] = None,
    current_deck: Optional[dict[int, int]] = None,
    limit: int = 48,
    catalog: Any = None,
    assets: Any = None,
) -> dict[str, Any]:
    """Re-screen legal_pool specifically targeting missing functions, material queries, or replacing dead cards."""
    _ = pred
    _ = (catalog, assets)
    spec = _extract_pool_spec(construction_pool)
    existing_ids = {int(c) for c in (existing_candidate_pool.get("candidate_ids") or ())}
    excluded_dead: set[int] = set()
    missing_queries: list[dict[str, Any]] = []
    gap_functions: list[str] = []

    for g in gaps or ():
        if not isinstance(g, dict):
            continue
        if g.get("kind") == "dead_slot" and isinstance(g.get("card_id"), int):
            excluded_dead.add(int(g["card_id"]))
        if isinstance(g.get("query"), dict):
            missing_queries.append(dict(g["query"]))
        for fn in (g.get("functions") or ()):
            s = str(fn).strip()
            if s and s not in gap_functions:
                gap_functions.append(s)
        if g.get("function"):
            s = str(g["function"]).strip()
            if s and s not in gap_functions:
                gap_functions.append(s)

    if gap_functions:
        spec = dict(spec, desired_functions=list(dict.fromkeys([*gap_functions, *spec["desired_functions"]])))

    core_refs: set[str] = set()
    core_setcodes: set[int] = set()
    for cid in existing_ids - excluded_dead:
        f = store.get(cid)
        if f is not None and (f.archetype_fields or f.archetype_setcodes):
            core_refs.add(f.name)
            core_refs.update(f.archetype_fields)
            core_setcodes.update(f.archetype_setcodes)

    scored_additions: list[dict[str, Any]] = []
    for raw_cid in legal_pool:
        cid = int(raw_cid)
        if cid in existing_ids or cid in excluded_dead:
            continue
        fact = store.get(cid)
        if fact is None:
            continue
        max_c = _banlist_max_copies(cid, fact, banlist_limits)
        if max_c <= 0:
            continue
        row = _score_pool_card(
            fact,
            spec,
            max_copies=max_c,
            core_refs=core_refs,
            core_setcodes=core_setcodes,
            missing_queries=missing_queries,
            current_deck=current_deck,
        )
        if any(fn in gap_functions for fn in row["filled_functions"]) or "gap_match" in row["evidence_refs"] or row["score"] >= 2.0:
            scored_additions.append(row)

    scored_additions.sort(key=lambda r: (-r["score"], 0 if r["zone"] == "main" else 1, r["card_id"]))
    added = scored_additions[:limit]

    base_cands = [dict(c) for c in (existing_candidate_pool.get("candidates") or ()) if int(c["card_id"]) not in excluded_dead]
    merged_cands = base_cands + added
    by_function: dict[str, list[int]] = defaultdict(list)
    for row in merged_cands:
        for fn in row.get("filled_functions") or ():
            by_function[fn].append(int(row["card_id"]))

    addressed = [fn for fn in gap_functions if by_function.get(fn)]
    remaining = [fn for fn in gap_functions if not by_function.get(fn)]

    merged_pool = {
        **existing_candidate_pool,
        "screened_count": len(merged_cands),
        "candidates": merged_cands,
        "candidate_ids": [int(r["card_id"]) for r in merged_cands],
        "by_function": dict(by_function),
        "unfilled_functions": [fn for fn in spec["desired_functions"] if not by_function.get(fn)],
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "supplement_round": int(existing_candidate_pool.get("supplement_round", 0)) + 1,
        "excluded_dead_cards": sorted(excluded_dead),
        "added_candidates": added,
        "added_ids": [int(r["card_id"]) for r in added],
        "addressed_gaps": addressed,
        "remaining_gaps": remaining,
        "merged_candidate_pool": merged_pool,
    }
