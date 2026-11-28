"""Unified 5-summon-type procedure representation, cross-effect linking, and D1 stratification."""
from collections import Counter
import re
from typing import Any, Iterable, Optional

from .facts_and_index import CardFact, CardFactStore, EXTRA_TYPE_MASK, RITUAL_MONSTER_MASK

FUSION_TYPE = 0x40
SYNCHRO_TYPE = 0x2000
XYZ_TYPE = 0x800000
LINK_TYPE = 0x4000000
PENDULUM_TYPE = 0x1000000
NORMAL_SUMMONABLE_EXCLUDE = EXTRA_TYPE_MASK | 0x80 | 0x2000000  # extra / ritual / TYPE_SPSUMMON

_SYNCHRO_MAT_RE = re.compile(r"调整(?:\+|＋|之外的)[^。\n]+")
_XYZ_MAT_RE = re.compile(r"(\d+)星怪兽×(\d+|[1-9]只以上)")
_LINK_MAT_RE = re.compile(r"(?:包含)?[^。\n]{1,40}怪兽(\d+|[1-9]只以上|至少\d+只)")

_PRODUCER_TO_TRIGGER = {
    "send_grave": ("墓地", "sent_to_grave", "grave"),
    "search": ("手卡", "加入手卡", "检索", "hand"),
    "special_summon": ("特殊召唤", "场上", "field"),
    "fusion": ("融合召唤", "送去墓地", "extra"),
    "banish": ("除外", "banished"),
    "recover": ("手卡", "墓地", "recover"),
}


def _card_id_from_member(m: Any) -> Optional[int]:
    s = str(m).split(":")[-1].strip()
    return int(s) if s.isdigit() else None


def _pendulum_scales(fact: CardFact) -> tuple[int, int]:
    lscale = (fact.level >> 24) & 0xFF
    rscale = (fact.level >> 16) & 0xFF
    return lscale, rscale


def _link_arrow_count(fact: CardFact) -> int:
    if not (fact.card_type & LINK_TYPE):
        return 0
    return bin(fact.defense & 0x1FF).count("1")


def _static_summon_routes_map(deck_counts: dict[int, int], catalog: Any, assets: Any) -> dict[tuple[str, int], dict[str, Any]]:
    if catalog is None and assets is None:
        return {}
    try:
        from ygo_kito.build_contracts import DeckParts
        from ygo_kito.construction_inventory import InventoryDependencies
        from ygo_kito.construction_layer_flow import DeckView, summon_route_evidence
    except Exception:
        return {}
    try:
        rows = assets.rows if assets is not None else catalog.assets.rows
        main_ids = [cid for cid, n in sorted(deck_counts.items()) if cid in rows and not (rows[cid]["type"] & 0x40402000) for _ in range(n)]
        extra_ids = [cid for cid, n in sorted(deck_counts.items()) if cid in rows and (rows[cid]["type"] & 0x40402000) for _ in range(n)]
        deck = DeckParts(tuple(main_ids), tuple(extra_ids), ())
        deps = InventoryDependencies(catalog)
        view = DeckView(tuple(main_ids), tuple(extra_ids))
        routes = summon_route_evidence(deck, {"resident": view}, deps, catalog)
        return {(r["kind"], int(r["card_id"])): r for r in routes if isinstance(r, dict) and r.get("card_id")}
    except Exception:
        return {}


def extract_summon_procedures(
    store: CardFactStore,
    deck_counts: dict[int, int],
    *,
    catalog: Any = None,
    assets: Any = None,
) -> list[dict[str, Any]]:
    """Build unified procedure records across Fusion, Synchro, Xyz, Link, Pendulum, Ritual & Tribute."""
    static_map = _static_summon_routes_map(deck_counts, catalog, assets)
    present_facts = [(cid, n, store.get(cid)) for cid, n in sorted(deck_counts.items()) if n > 0 and store.get(cid) is not None]
    main_monsters = [(cid, n, f) for cid, n, f in present_facts if f is not None and not f.is_extra and f.is_monster]
    tuner_levels = sorted({f.printed_level for _, _, f in main_monsters if f.is_tuner and f.printed_level > 0})
    nontuner_levels = sorted({f.printed_level for _, _, f in main_monsters if not f.is_tuner and f.printed_level > 0})
    pendulum_scales = sorted((_pendulum_scales(f), cid) for cid, _, f in present_facts if f is not None and (f.card_type & PENDULUM_TYPE))

    procedures: list[dict[str, Any]] = []
    for cid, copies, fact in present_facts:
        assert fact is not None
        desc = fact.desc or ""
        ctype = fact.card_type

        if ctype & FUSION_TYPE:
            sr = static_map.get(("fusion_summon", cid))
            has_sub = any("融合素材的代替" in (f.desc or "") or "代替" in (f.desc or "") for _, _, f in main_monsters)
            mat_ids = list(sr.get("materials") or ()) if sr else [
                mcid for mcid, _, mf in main_monsters
                if mf is not None and (
                    mf.name in desc
                    or any(q and q in mf.name for q in fact.quoted_refs)
                    or (set(fact.archetype_setcodes) & set(mf.archetype_setcodes))
                    or ("水族" in desc and mf.race == 64)
                )
            ]
            # Fusion spells / fusion-capable monsters (e.g. Tearlaments grave fuse)
            fusers = [
                fcid for fcid, _, ff in present_facts
                if ff is not None and ("fusion" in ff.semantic_roles or "融合召唤" in (ff.desc or ""))
            ]
            status = "feasible" if (sr and sr.get("status") == "present") or (mat_ids and fusers) else ("partial" if mat_ids or fusers else "missing_materials")
            procedures.append({
                "card_id": cid,
                "name": fact.name,
                "summon_kind": "fusion",
                "copies": copies,
                "requirements": {"named_or_quoted_refs": list(fact.quoted_refs), "setcodes": list(fact.archetype_setcodes), "fusion_substitute_present": has_sub},
                "available_materials": sorted(set(mat_ids)),
                "enablers": sorted(set(fusers)),
                "status": status,
                "verified_by": "static_rules" if sr is not None else "fact_store",
            })

        elif ctype & SYNCHRO_TYPE:
            sr = static_map.get(("synchro_summon", cid))
            lvl = fact.printed_level
            matching_pairs = [
                (tl, ntl) for tl in tuner_levels for ntl in nontuner_levels if tl + ntl <= lvl
            ]
            tuner_ids = [mcid for mcid, _, mf in main_monsters if mf is not None and mf.is_tuner]
            nontuner_ids = [mcid for mcid, _, mf in main_monsters if mf is not None and not mf.is_tuner]
            status = "feasible" if (sr and sr.get("status") == "present") or (tuner_ids and nontuner_ids and matching_pairs) else "missing_materials"
            procedures.append({
                "card_id": cid,
                "name": fact.name,
                "summon_kind": "synchro",
                "copies": copies,
                "requirements": {"target_level": lvl, "needs_tuner": True, "mat_hint": (_SYNCHRO_MAT_RE.search(desc).group(0) if _SYNCHRO_MAT_RE.search(desc) else "")},
                "available_materials": sorted(set((sr.get("materials") or ()) if sr else (tuner_ids + nontuner_ids))),
                "enablers": tuner_ids,
                "status": status,
                "verified_by": "static_rules" if sr is not None else "fact_store",
            })

        elif ctype & XYZ_TYPE:
            sr = static_map.get(("xyz_summon", cid))
            rank = fact.printed_level
            same_lvl = [mcid for mcid, _, mf in main_monsters if mf is not None and mf.printed_level == rank]
            total_same_lvl_copies = sum(n for mcid, n, mf in main_monsters if mf is not None and mf.printed_level == rank)
            status = "feasible" if (sr and sr.get("status") == "present") or total_same_lvl_copies >= 2 else "missing_materials"
            procedures.append({
                "card_id": cid,
                "name": fact.name,
                "summon_kind": "xyz",
                "copies": copies,
                "requirements": {"rank": rank, "same_level_copies": total_same_lvl_copies, "mat_hint": (_XYZ_MAT_RE.search(desc).group(0) if _XYZ_MAT_RE.search(desc) else "")},
                "available_materials": sorted(set((sr.get("materials") or ()) if sr else same_lvl)),
                "enablers": same_lvl,
                "status": status,
                "verified_by": "static_rules" if sr is not None else "fact_store",
            })

        elif ctype & LINK_TYPE:
            sr = static_map.get(("link_summon", cid))
            rating = fact.link_rating
            arrows = _link_arrow_count(fact)
            total_monster_copies = sum(n for _, n, _ in main_monsters) + sum(
                n for ecid, n, ef in present_facts if ef is not None and ef.is_extra and ecid != cid
            )
            status = "feasible" if (sr and sr.get("status") == "present") or total_monster_copies >= rating else "missing_materials"
            procedures.append({
                "card_id": cid,
                "name": fact.name,
                "summon_kind": "link",
                "copies": copies,
                "requirements": {"link_rating": rating, "arrow_count": arrows, "arrows_mask": fact.defense & 0x1FF},
                "available_materials": sorted(set((sr.get("materials") or ()) if sr else [mcid for mcid, _, _ in main_monsters[:8]])),
                "enablers": [],
                "status": status,
                "verified_by": "static_rules" if sr is not None else "fact_store",
            })

        elif (ctype & PENDULUM_TYPE) and not fact.is_extra:
            lscale, rscale = _pendulum_scales(fact)
            procedures.append({
                "card_id": cid,
                "name": fact.name,
                "summon_kind": "pendulum",
                "copies": copies,
                "requirements": {"left_scale": lscale, "right_scale": rscale, "printed_level": fact.printed_level},
                "available_materials": [scid for _, scid in pendulum_scales if scid != cid],
                "enablers": [scid for _, scid in pendulum_scales],
                "status": "feasible" if len(pendulum_scales) >= 2 else "partial",
                "verified_by": "fact_store",
            })

        elif (ctype & RITUAL_MONSTER_MASK) == RITUAL_MONSTER_MASK:
            sr = static_map.get(("ritual_summon", cid))
            spells = [scid for scid, _, sf in present_facts if sf is not None and sf.is_ritual_spell]
            tributes = [mcid for mcid, _, mf in main_monsters if mcid != cid and mf is not None and mf.printed_level >= 1]
            status = "feasible" if (sr and sr.get("status") == "present") or (spells and tributes) else "missing_materials"
            procedures.append({
                "card_id": cid,
                "name": fact.name,
                "summon_kind": "ritual",
                "copies": copies,
                "requirements": {"level": fact.printed_level, "needs_ritual_spell": True},
                "available_materials": tributes,
                "enablers": spells,
                "status": status,
                "verified_by": "static_rules" if sr is not None else "fact_store",
            })

        elif fact.is_monster and not fact.is_extra and fact.printed_level >= 5 and not (ctype & NORMAL_SUMMONABLE_EXCLUDE):
            # Tribute summon eligibility only for Normal-Summonable Main Deck monsters
            fodder = [mcid for mcid, _, mf in main_monsters if mcid != cid and mf is not None and mf.printed_level <= 4]
            needed_tributes = 1 if fact.printed_level <= 6 else 2
            procedures.append({
                "card_id": cid,
                "name": fact.name,
                "summon_kind": "tribute",
                "copies": copies,
                "requirements": {"level": fact.printed_level, "needed_tributes": needed_tributes},
                "available_materials": fodder,
                "enablers": [],
                "status": "feasible" if len(fodder) >= needed_tributes else "partial",
                "verified_by": "static_rules" if ("tribute_summon", cid) in static_map else "fact_store",
            })

    return procedures


def build_cross_effect_links(
    store: CardFactStore,
    deck_counts: dict[int, int],
    *,
    catalog: Any = None,
    assets: Any = None,
) -> list[dict[str, Any]]:
    """Build cross-effect links distinguishing send-as-cost vs send-by-effect and producer outputs -> consumer preconditions."""
    present = [(cid, n, store.get(cid)) for cid, n in sorted(deck_counts.items()) if n > 0 and store.get(cid) is not None]

    static_records: dict[int, list[dict[str, Any]]] = {}
    if catalog is not None:
        for cid, _, _ in present:
            try:
                recs = catalog.effect_records(cid)
                if recs:
                    static_records[cid] = list(recs)
            except Exception:
                pass

    def producer_roles(cid: int, fact: CardFact) -> list[tuple[str, str, str]]:
        # Returns (kind, reason, verified_by)
        out: list[tuple[str, str, str]] = []
        if cid in static_records:
            for r in static_records[cid]:
                for cst in r.get("costs") or ():
                    ck = cst.get("kind") or ""
                    if ck in ("send_grave", "discard", "banish", "release"):
                        out.append((ck, "cost", "static_rules"))
                for op in r.get("operations") or ():
                    ok = op.get("kind") or ""
                    if ok:
                        out.append((ok, op.get("reason") or "effect", "static_rules"))
        if not out:
            desc = fact.desc or ""
            for role in fact.semantic_roles:
                if role in ("search", "send_grave", "special_summon", "fusion", "recover", "removal"):
                    reason = "cost" if f"cost_{role}" in fact.semantic_roles and role not in fact.tags.get("effect", ()) else "effect"
                    if role == "send_grave" and "卡组送墓" in fact.tags.get("effect", ()):
                        reason = "effect"
                    out.append((role, reason, "fact_store"))
                elif role == "cost_send_grave":
                    out.append(("send_grave", "cost", "fact_store"))
                elif role == "cost_discard":
                    out.append(("discard", "cost", "fact_store"))
                elif role == "cost_banish":
                    out.append(("banish", "cost", "fact_store"))
            if "墓地送" in desc or "卡组" in desc and "送去墓地" in desc and ("send_grave", "effect", "fact_store") not in out:
                if "送去墓地发动" not in desc or "效果" in desc:
                    out.append(("send_grave", "effect", "fact_store"))
        return list(dict.fromkeys(out))

    links: list[dict[str, Any]] = []
    seen_keys: set[tuple[int, int, str, str]] = set()
    for p_cid, _, pf in present:
        assert pf is not None
        p_roles = producer_roles(p_cid, pf)
        p_scs = set(pf.archetype_setcodes)
        p_fields = set(pf.archetype_fields)
        for c_cid, _, cf in present:
            if p_cid == c_cid or cf is None:
                continue
            c_desc = cf.desc or ""
            c_conns = set(cf.connectors)
            c_scs = set(cf.archetype_setcodes)
            c_fields = set(cf.archetype_fields)
            shared_archetype = bool(p_scs & c_scs) or bool(p_fields & c_fields)
            explicit_quote = (cf.name in pf.quoted_refs) or (pf.name in cf.quoted_refs) or any(f in cf.name for f in p_fields)

            for kind, reason, ver in p_roles:
                matched_rel: Optional[str] = None
                conds: list[str] = []
                if kind == "send_grave" and ("被效果送去墓地" in c_desc or "从手卡·卡组送去墓地" in c_desc):
                    if reason == "effect" or "送去墓地" in c_desc:
                        # Strictly respect effect-only grave triggers (e.g. Tearlaments) vs cost
                        if "被效果送" in c_desc and reason == "cost":
                            continue
                        matched_rel = "grave_trigger_bridge"
                        conds.append(f"requires_reason={reason}")
                elif kind == "search" and (shared_archetype or explicit_quote):
                    matched_rel = "search_to_starter_or_payoff"
                    conds.append("shared_archetype" if shared_archetype else "explicit_quote")
                elif kind == "fusion" and (cf.card_type & FUSION_TYPE) and (shared_archetype or explicit_quote or "水族" in c_desc):
                    matched_rel = "fusion_enabler"
                    conds.append("extra_fusion_target")
                elif kind in ("special_summon", "recover") and (shared_archetype or explicit_quote) and ("召唤·特殊召唤" in c_desc or "特殊召唤" in c_desc or "ss" in c_conns):
                    matched_rel = f"{kind}_extension"
                    conds.append("archetype_continuation")
                elif kind == "banish" and ("被除外的场合" in c_desc or "除外的场合" in c_desc) and (shared_archetype or explicit_quote):
                    matched_rel = "banish_trigger_bridge"
                    conds.append("banish_followup")

                if matched_rel is None:
                    continue
                k = (p_cid, c_cid, matched_rel, reason)
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                links.append({
                    "producer_card": p_cid,
                    "producer_name": pf.name,
                    "consumer_card": c_cid,
                    "consumer_name": cf.name,
                    "relation_kind": matched_rel,
                    "operation_kind": kind,
                    "reason": reason,
                    "conditions": conds,
                    "verified_by": ver,
                })
    return links


def stratify_mechanism_package(
    store: CardFactStore,
    members: Iterable[Any],
    deck_counts: dict[int, int],
    summon_procedures: list[dict[str, Any]],
    cross_links: list[dict[str, Any]],
    evidence_refs: Iterable[str] = (),
) -> dict[str, Any]:
    """Apply D1 policy: distinguish minimal required route vs alternate starters & enhancers vs actual copies."""
    member_cids = [cid for cid in (_card_id_from_member(m) for m in members) if cid is not None and store.get(cid) is not None]
    member_set = set(member_cids)
    actual_investment = {cid: int(deck_counts.get(cid, 0)) for cid in member_cids if deck_counts.get(cid, 0) > 0}

    pkg_links = [lk for lk in cross_links if lk["producer_card"] in member_set and lk["consumer_card"] in member_set]
    pkg_procs = [pr for pr in summon_procedures if pr["card_id"] in member_set]

    # Identify core minimal route: prefer strongest verified producer->consumer or feasible summon anchor
    core_cids: list[int] = []
    route_steps: list[dict[str, Any]] = []
    if pkg_links:
        first = sorted(pkg_links, key=lambda l: (0 if l["verified_by"] == "static_rules" else 1, l["producer_card"], l["consumer_card"]))[0]
        core_cids.extend([first["producer_card"], first["consumer_card"]])
        route_steps.append(first)
        for lk in pkg_links:
            if lk["producer_card"] == first["consumer_card"] and lk["consumer_card"] not in core_cids:
                core_cids.append(lk["consumer_card"])
                route_steps.append(lk)
                break
    elif pkg_procs:
        pr0 = pkg_procs[0]
        core_cids.append(pr0["card_id"])
        for mc in (pr0.get("available_materials") or ())[:2]:
            if mc in member_set and mc not in core_cids:
                core_cids.append(mc)
    else:
        starters = [
            cid for cid in member_cids
            if (f := store.get(cid)) is not None and ({"search", "send_grave", "special_summon"} & set(f.semantic_roles))
        ]
        core_cids = starters[:2] if starters else member_cids[:2]

    core_set = set(core_cids)
    required_members = []
    for cid in core_cids:
        f = store.get(cid)
        if f is None:
            continue
        role = "terminal_or_extra" if f.is_extra else ("starter" if "search" in f.semantic_roles or "send_grave" in f.semantic_roles else "core_member")
        required_members.append({
            "card_id": cid,
            "name": f.name,
            "min_copies": 1,
            "actual_copies": actual_investment.get(cid, 0),
            "role": role,
        })

    alternate_starters: list[dict[str, Any]] = []
    enhancers: list[dict[str, Any]] = []
    for cid in member_cids:
        if cid in core_set:
            continue
        f = store.get(cid)
        if f is None:
            continue
        is_alt_starter = (
            not f.is_extra
            and bool({"search", "send_grave", "special_summon"} & set(f.semantic_roles))
            and any(lk["producer_card"] == cid for lk in pkg_links)
        )
        entry = {
            "card_id": cid,
            "name": f.name,
            "actual_copies": actual_investment.get(cid, 0),
            "roles": list(f.semantic_roles),
        }
        if is_alt_starter:
            alternate_starters.append(entry)
        else:
            enhancers.append(entry)

    return {
        "schema_layer": "D1_stratified_package",
        "minimal_route": {
            "required_members": required_members,
            "route_steps": route_steps,
            "summon_routes": pkg_procs,
            "cross_effect_links": pkg_links[:8],
            "verified_by": "static_rules" if any(r.get("verified_by") == "static_rules" for r in route_steps + pkg_procs) else "fact_store",
        },
        "alternate_starters": alternate_starters,
        "enhancers": enhancers,
        "actual_investment": {str(k): v for k, v in sorted(actual_investment.items())},
        "evidence_refs": list(evidence_refs),
    }
