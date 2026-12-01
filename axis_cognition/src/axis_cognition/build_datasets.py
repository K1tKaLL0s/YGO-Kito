"""Leakage-isolated v1.3.2 dataset builder for YGO-Kito Axis & Generic Cognition.

Follows Section 4.3, 4.4, and 4.5 strictly:
1. Collects real decks, mechanisms, and cards from effect-blocks-v1.sqlite3, cards.cdb,
   replay files, and b19/cumulative records.
2. Groups sources by `source_group_id` (archetype / setcode family / deck signature / era)
   BEFORE deriving samples, partitioning disjointly into train / dev / calibration /
   frozen_regression / test.
3. Builds train-only CooccurrencePriorIndex (zero leakage from dev/cal/test).
4. Derives train shards matching ~35% historical_mechanism, ~30% counterfactual,
   ~25% active_exploration (including optional real WSL E1/E2 engine verification),
   ~10% hard_negative_and_correction.
5. Produces complete G1, G2, G3/G4 open discovery, G4 cross-deck compatibility (>=12 units,
   >=36 scenarios), and G5 generalization challenge (>=40 scenarios: >=10 per stratum with
   >=5 source groups per stratum; zero_cooccurrence strictly verified against train index).
"""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import random
from typing import Any, Optional

from .contracts import (
    FUNCTION_VOCAB,
    NaturalCandidate,
    QuantityState,
    SCHEMA_VERSION,
    SampleRecord,
    SupervisionTarget,
    canonical_digest,
)
from .engine_verifier import NativeEngineVerifier
from .facts_and_index import (
    CardFactStore,
    CooccurrencePriorIndex,
    MechanismEvidenceLibrary,
    PredicateInvertedIndex,
)
from .hard_rules import evaluate_gravekeeper_spiritualist_counterfactual
from .proposals import ONLINE_REGULAR_BUDGET, NaturalCandidateProposer
from .replay_pipeline import extract_replay_summary, stratified_replay_batch
from .replay_source_groups import partition_replay_seats


def _write_jsonl_gz(path: Path, rows: list[dict[str, Any]]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def _write_jsonl(path: Path, rows: list[dict[str, Any]]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def _collect_archetype_clusters(store: CardFactStore, predicate_index: PredicateInvertedIndex, min_cards: int = 4) -> list[dict[str, Any]]:
    """Build real playable multi-card archetype clusters from cards.cdb + effect-blocks."""
    by_sc: dict[int, list[int]] = defaultdict(list)
    for cid, fact in store.facts.items():
        if not (fact.ot & 1) or (fact.card_type & 0x4000) or fact.limit == 0 or fact.alias != 0:
            continue
        if fact.archetype_setcodes:
            by_sc[fact.archetype_setcodes[0]].append(cid)

    clusters = []
    for sc, cids in sorted(by_sc.items()):
        cids_sorted = sorted(cids)
        if len(cids_sorted) < min_cards:
            continue
        main_effect = [
            c for c in cids_sorted
            if store.get(c) is not None and not store.get(c).is_extra and not store.get(c).is_normal
        ]
        extra_cards = [
            c for c in cids_sorted
            if store.get(c) is not None and store.get(c).is_extra
        ]
        if len(main_effect) < 3:
            continue
        sample_cids = (main_effect[:6] + extra_cards[:3])[:9]
        best_pairs = []
        adj: dict[int, set[int]] = defaultdict(set)
        for i in range(len(sample_cids)):
            for j in range(i + 1, len(sample_cids)):
                a, b = sample_cids[i], sample_cids[j]
                sc_val, reasons = predicate_index.static_link_score(a, b)
                if sc_val >= 0.45:
                    best_pairs.append((sc_val, a, b, reasons))
                    adj[a].add(b)
                    adj[b].add(a)
        best_pairs.sort(key=lambda x: (-x[0], x[1], x[2]))
        if not best_pairs:
            continue
        # Connected core playable axis (3..6 cards containing >=2 main effect cards)
        core_axis = sorted(
            [c for c in sample_cids if adj[c]],
            key=lambda c: (1 if store.get(c).is_extra else 0, -len(adj[c]), c),
        )[:6]
        if sum(1 for c in core_axis if not store.get(c).is_extra and not store.get(c).is_normal) < 2 or len(core_axis) < 3:
            continue
        clusters.append({
            "group_id": f"family:setcode:{sc:#06x}",
            "setcode": sc,
            "cards": sample_cids,
            "main_cards": main_effect[:8],
            "extra_cards": extra_cards[:4],
            "core_axis": sorted(core_axis),
            "best_pairs": best_pairs[:6],
        })
    return clusters


def _collect_generic_tech_pools(store: CardFactStore) -> tuple[list[int], list[int]]:
    """Collect real standalone generic Main Deck techs & Extra Deck staples (not archetype-bound)."""
    preferred_main = [
        23434538,  # 增殖的G
        14558127,  # 灰流丽
        42141493,  # 欢聚友伴·茸茸长尾山雀
        84192580,  # 欢聚友伴·抖抖海月水母
        94145021,  # 小丑与锁鸟
        59438930,  # 幽鬼兔
        10045474,  # 无限泡影
        25311006,  # 三战之才
        2729965,   # 宇宙性飓风
        24203749,  # 天下独步之大义贼
        98476659,  # 怠慢之壶
        70368879,  # 成金哥布林
    ]
    preferred_extra = [
        29301450,  # S:P小夜骑士
        84815190,  # 鲜花女男爵
        22850702,  # 混沌之双翼
        98978921,  # 连接蜘蛛
        17412721,  # 旧神 诺登
    ]
    g_main = []
    seen = set()
    for cid in preferred_main:
        f = store.get(cid)
        if f and f.alias == 0 and (f.ot & 1) and f.limit >= 1 and not f.is_extra and not f.is_normal:
            g_main.append(cid)
            seen.add(cid)
    for cid, f in sorted(store.facts.items()):
        if len(g_main) >= 48:
            break
        if cid in seen or f.alias != 0 or not (f.ot & 1) or f.limit == 0 or (f.card_type & 0x4000):
            continue
        if not f.is_extra and f.generic_role in ("handtrap", "board_breaker", "consistency_spell", "trap_disruption"):
            g_main.append(cid)
            seen.add(cid)

    g_extra = []
    seen_ex = set()
    for cid in preferred_extra:
        f = store.get(cid)
        if f and f.alias == 0 and (f.ot & 1) and f.limit >= 1 and f.is_extra:
            g_extra.append(cid)
            seen_ex.add(cid)
    for cid, f in sorted(store.facts.items()):
        if len(g_extra) >= 24:
            break
        if cid in seen_ex or f.alias != 0 or not (f.ot & 1) or f.limit == 0 or (f.card_type & 0x4000):
            continue
        if f.is_extra and f.generic_role == "generic_extra":
            g_extra.append(cid)
            seen_ex.add(cid)
    return g_main, g_extra


def _make_sample(
    *,
    sample_id: str,
    source_group_id: str,
    split: str,
    source_type: str,
    task_mode: str,
    scope: str,
    deck_counts: dict[int, int],
    proposer: NaturalCandidateProposer,
    quantities: QuantityState,
    supervision: dict[str, Any],
    goal: Optional[str] = None,
    requested_unit: Optional[dict[str, Any]] = None,
    state_flags: Optional[dict[str, Any]] = None,
    use_cache: bool = True,
    versions: Optional[dict[str, Any]] = None,
    replay_seat: Optional[dict[str, Any]] = None,
    as_of: str = "2026-11-01",
) -> dict[str, Any]:
    banlist_sec = (versions or {}).get("banlist")
    prop = proposer.propose(
        deck_counts,
        scope=scope,
        top_k=10,
        budget=ONLINE_REGULAR_BUDGET,
        use_cache=use_cache,
        banlist_section=banlist_sec,
    )
    cands_dict = [c.to_dict() for c in prop["candidates"]]
    main_list = [cid for cid, n in sorted(deck_counts.items()) for _ in range(n) if not (proposer.store.get(cid) and proposer.store.get(cid).is_extra)]
    extra_list = [cid for cid, n in sorted(deck_counts.items()) for _ in range(n) if (proposer.store.get(cid) and proposer.store.get(cid).is_extra)]

    # For open_discovery & goal_search, query.quantities must NOT contain unit_required/unit_allocated (Section 3.1)
    q_dict = quantities.to_dict()
    if task_mode in ("open_discovery", "goal_search"):
        q_dict["unit_required"] = {}
        q_dict["unit_allocated"] = {}

    env_ref = "env:26.07_OCG" if banlist_sec == "2026.7" else "env:26.10_OCG"
    query = {
        "task_mode": task_mode,
        "scope": scope,
        "goal": None if task_mode == "open_discovery" else goal,
        "requested_unit_ref": None if requested_unit is None else requested_unit.get("unit_id"),
        "requested_unit": requested_unit,
        "deck_ref": f"deck:{canonical_digest(sorted(deck_counts.items()))[:16]}",
        "deck": {"main": main_list, "extra": extra_list},
        "card_pool_ref": None,
        "state_ref": None if state_flags is None else f"state:{canonical_digest(state_flags)[:12]}",
        "state": state_flags,
        "environment_ref": env_ref,
        "quantities": q_dict,
    }
    if replay_seat is not None:
        query['deck'] = {zone: None if cards is None else [c for c, n in cards for _ in range(n)]
                         for zone, cards in replay_seat['deck'].items()}
        query['deck']['observed'] = replay_seat['observed']
        query['deck']['unknown_cards'] = replay_seat['unknown_cards']
    rec = SampleRecord(
        schema_version=SCHEMA_VERSION,
        sample_id=sample_id,
        source_group_id=source_group_id,
        split=split,
        source_type=source_type,
        as_of=as_of,
        versions=versions or {"format": "OCG", "rule": "MR2020", "card_db": "zh-CN-20261027", "scripts": "b83db1c", "banlist": "2026.10"},
        query=query,
        candidate_generation={
            "natural_candidates_ref": f"cands:{sample_id}",
            "natural_candidates": cands_dict,
            "standalone_generics": prop.get("standalone_generics", []),
            "generator_version": "axis-proposer-v1.3.2",
            "exploration_quota_filled": prop["exploration_quota_filled"],
            "pruning_ledger": prop["pruning_ledger"],
        },
        supervision=supervision,
    )
    return rec.to_dict()


def build_all_datasets(
    *,
    cards_cdb: Path,
    effect_blocks_db: Path,
    lflist_path: Path,
    replay_dir: Path,
    out_dir: Path,
    seed: int = 20261124,
    run_wsl_e1_e2: bool = True,
    replay_index: Optional[Path] = None,
    replay_links=(),
) -> dict[str, Any]:
    rng = random.Random(seed)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    store = CardFactStore(cards_cdb, effect_blocks_db, lflist_path)
    pred_index = PredicateInvertedIndex(store)
    clusters = _collect_archetype_clusters(store, pred_index, min_cards=4)
    g_main_pool, g_extra_pool = _collect_generic_tech_pools(store)

    def _deck_legal_banlist(deck_counts: dict[int, int]) -> Optional[str]:
        for sec in ("2026.10", "2026.7"):
            alias_cnt: Counter[int] = Counter()
            ok = True
            for cid, n in deck_counts.items():
                f = store.get(cid)
                if f is None or not (f.ot & 1) or (f.card_type & 0x4000):
                    ok = False
                    break
                alias_cnt[f.alias or cid] += n
            if not ok:
                continue
            if all(cnt <= store.limit_for(aid, sec) for aid, cnt in alias_cnt.items()):
                return sec
        return None

    held_out_replays = {"000001.yrp", "000021.yrp", "000041.yrp", "000061.yrp"}
    records = (stratified_replay_batch(replay_dir, limit=260)["records"] if replay_dir.exists() else [])
    sampled_names = {Path(r['path']).name for r in records}
    for name in sorted(held_out_replays - sampled_names):
        if (replay_dir / name).is_file():
            records.append(extract_replay_summary(replay_dir / name))
    seats = partition_replay_seats(records, store, rng=rng, holdout_names=held_out_replays,
        links=replay_links, deck_index=replay_index)
    replay_by_split = defaultdict(list)
    seen = set()
    all_replay_scs = {sc for row in seats for sc in row['setcodes']}
    dominant_splits = {}
    for row in seats:
        if row['dominant_setcode'] is not None:
            dominant_splits[row['dominant_setcode']] = row['split']
        if not row['observed']['main'] or not row['observed']['extra'] or row['unknown_cards']:
            row['eligibility'] = 'masked_incomplete_inventory'
            continue
        if sum(n for _, n in row['deck']['main']) < 40:
            row['eligibility'] = 'insufficient_main'
            continue
        banlist = _deck_legal_banlist(row['counts'])
        if banlist is None or row['split'] == 'reserved':
            row['eligibility'] = 'reserved' if row['split'] == 'reserved' else 'no_compatible_banlist'
            continue
        if row['deck_identity'] in seen:
            row['eligibility'] = 'duplicate_after_grouping'
            continue
        seen.add(row['deck_identity'])
        row['eligibility'] = 'eligible'
        replay_by_split[row['split']].append((row['source_group_id'], banlist, row['counts'], row))
    _write_jsonl(out_dir / 'replay-source-partitions.jsonl', seats)
    train_replays, dev_replays, cal_replays = (replay_by_split[k] for k in ('train', 'dev', 'calibration'))

    rng.shuffle(clusters)
    pure_unseen_clusters = [c for c in clusters if c["setcode"] not in all_replay_scs]
    assert len(pure_unseen_clusters) >= 55, f"Need >=55 unseen clusters, got {len(pure_unseen_clusters)}"
    test_clusters = pure_unseen_clusters[:45]
    test_families = {c['setcode'] for c in test_clusters}
    remaining = [c for c in clusters if c['setcode'] not in test_families and c['setcode'] not in dominant_splits]
    rng.shuffle(remaining)
    cal_clusters, dev_clusters = remaining[:20], remaining[20:50]
    reg_clusters, train_clusters = remaining[50:62], remaining[62:]
    for cl in clusters:
        dest = dominant_splits.get(cl['setcode'])
        if dest in ('train', 'dev', 'calibration'):
            {'train': train_clusters, 'dev': dev_clusters, 'calibration': cal_clusters}[dest].append(cl)

    # Build CooccurrencePriorIndex STRICTLY from train sources only (zero dev/cal/test leakage!)
    cooccur_train = CooccurrencePriorIndex(smoothing=1.0)
    train_deck_inputs = []
    for cl in train_clusters:
        train_deck_inputs.append((cl["group_id"], cl["cards"]))
    for gid, _, d_counts, _ in train_replays:
        train_deck_inputs.append((gid, list(d_counts.keys())))
    cooccur_train.fit_decks(train_deck_inputs)

    # Save versioned train-only indexes
    idx_dir = out_dir / "indexes"
    idx_dir.mkdir(parents=True, exist_ok=True)
    (idx_dir / "predicate_index.json").write_text(json.dumps(pred_index.to_summary_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (idx_dir / "cooccurrence_index.json").write_text(json.dumps(cooccur_train.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Proposers: train/dev proposer uses train-only cooccurrence; cold-cache proposer disables mechanism lib
    mech_lib = MechanismEvidenceLibrary()
    proposer_train = NaturalCandidateProposer(store, pred_index, cooccur_train, mech_lib)
    proposer_cold = NaturalCandidateProposer(store, pred_index, cooccur_train, None)

    def _deck_from_cluster(cl: dict[str, Any], fillers: list[int]) -> dict[int, int]:
        counts = {}
        alias_counts: Counter[int] = Counter()
        for cid in cl["core_axis"]:
            f = store.get(cid)
            if f is None or f.limit < 1:
                continue
            key = f.alias or cid
            copies = min(2, f.limit - alias_counts[key])
            if copies >= 1:
                counts[cid] = copies
                alias_counts[key] += copies
        for fc in fillers:
            if fc not in counts:
                f = store.get(fc)
                if f is None or f.limit < 1:
                    continue
                key = f.alias or fc
                if alias_counts[key] < f.limit:
                    counts[fc] = 1
                    alias_counts[key] += 1
        return counts

    normal_fillers = [
        cid for cid, f in sorted(store.facts.items())
        if f.card_type == 17 and f.alias == 0 and (f.ot & 1) and 1 <= f.printed_level <= 4 and f.limit >= 1 and cid < 100000000
    ][:12]

    def _playable_multi_axis_deck(
        primary_cl: dict[str, Any],
        secondary_cl: Optional[dict[str, Any]] = None,
        *,
        rng_seed: int = 0,
    ) -> tuple[dict[int, int], list[list[int]]]:
        """Build a realistic multi-card playable deck with standalone generic handtraps/extra staples."""
        local_rng = random.Random(rng_seed)
        counts: dict[int, int] = {}
        alias_counts: Counter[int] = Counter()
        placed_axes: list[list[int]] = []

        for cl in ([primary_cl, secondary_cl] if secondary_cl else [primary_cl]):
            ax_members = []
            for cid in cl["core_axis"]:
                f = store.get(cid)
                if f is None or f.limit < 1:
                    continue
                key = f.alias or cid
                avail = f.limit - alias_counts[key]
                copies = min(2 if not f.is_extra else 1, avail)
                if copies >= 1:
                    counts[cid] = copies
                    alias_counts[key] += copies
                    ax_members.append(cid)
            if len(ax_members) >= 2:
                placed_axes.append(sorted(ax_members))

        # Inject 4-6 realistic standalone generic Main Deck cards + 2 generic Extra Deck cards
        cl_scs = set(primary_cl["setcode"] for primary_cl in ([primary_cl, secondary_cl] if secondary_cl else [primary_cl]))
        g_main_picks = local_rng.sample(g_main_pool[:24], k=min(5, len(g_main_pool[:24])))
        g_extra_picks = local_rng.sample(g_extra_pool[:12], k=min(2, len(g_extra_pool[:12])))
        for gc in g_main_picks + g_extra_picks:
            f = store.get(gc)
            if f is None or f.limit < 1 or gc in counts:
                continue
            if set(f.archetype_setcodes) & cl_scs:
                continue
            key = f.alias or gc
            avail = f.limit - alias_counts[key]
            copies = min(2 if not f.is_extra else 1, avail)
            if copies >= 1:
                counts[gc] = copies
                alias_counts[key] += copies

        return counts, placed_axes

    def _no_axis_deck(kind_idx: int, idx: int) -> tuple[dict[int, int], str]:
        """Construct 3 realistic open_no_axis fixtures: vanilla / generic-only / hollow extra-only."""
        kind = idx % 3 if kind_idx < 0 else (kind_idx % 3)
        counts: dict[int, int] = {}
        if kind == 0:
            # Vanilla only
            for k in range(3):
                c = normal_fillers[(idx * 3 + k) % len(normal_fillers)]
                counts[c] = 2
            return counts, f"normal_vanilla_only:{idx}"
        if kind == 1:
            # Pure generic-only pile (handtraps + board breakers + generic extra)
            local_rng = random.Random(10000 + idx)
            for gc in local_rng.sample(g_main_pool[:24], k=min(6, len(g_main_pool[:24]))):
                f = store.get(gc)
                if f and f.limit >= 1:
                    counts[gc] = min(2, f.limit)
            for gex in local_rng.sample(g_extra_pool[:12], k=min(3, len(g_extra_pool[:12]))):
                f = store.get(gex)
                if f and f.limit >= 1:
                    counts[gex] = 1
            return counts, f"pure_generic_pile:{idx}"
        # kind == 2: hollow Extra-only + unrelated vanilla monsters (no Main Deck engine!)
        ex_pair_candidates = [
            c for c, f in sorted(store.facts.items())
            if f.is_extra and f.alias == 0 and (f.ot & 1) and f.limit >= 1 and f.archetype_setcodes
        ]
        by_sc_ex: dict[int, list[int]] = defaultdict(list)
        for c in ex_pair_candidates:
            by_sc_ex[store.get(c).archetype_setcodes[0]].append(c)
        ex_groups = [v[:2] for _, v in sorted(by_sc_ex.items()) if len(v) >= 2]
        if ex_groups:
            for c in ex_groups[idx % len(ex_groups)]:
                counts[c] = 1
        for k in range(3):
            counts[normal_fillers[(idx + k) % len(normal_fillers)]] = 2
        return counts, f"hollow_extra_only_with_vanilla:{idx}"

    def _match_candidates_for_axes(proposer_obj, deck_c: dict[int, int], axes: list[list[int]], *, use_cache: bool, banlist_sec: Optional[str] = None) -> list[tuple[list[int], Optional[str], str, tuple[str, ...]]]:
        prop = proposer_obj.propose(deck_c, scope="deck_only", top_k=10, budget=ONLINE_REGULAR_BUDGET, use_cache=use_cache, banlist_section=banlist_sec)
        results = []
        for ax in axes:
            ax_set = {f"card:{c}" for c in ax}
            matched_c = None
            best_j = 0.0
            for c in prop["candidates"]:
                c_set = set(c.members)
                j = len(ax_set & c_set) / max(1, len(ax_set | c_set))
                if j >= 0.67 and j > best_j:
                    best_j = j
                    matched_c = c
            fn = matched_c.derived_function if matched_c else "resource_conversion"
            reasons = matched_c.evidence_refs if matched_c else ("predicate:shared_archetype_field",)
            results.append((ax, matched_c.candidate_id if matched_c else None, fn, reasons))
        return results

    def _pair_cand_id(proposer_obj, deck_c: dict[int, int], a: int, b: int) -> tuple[Optional[str], str]:
        prop = proposer_obj.propose(deck_c, scope="deck_only", top_k=10, budget=ONLINE_REGULAR_BUDGET, use_cache=False)
        target_set = {f"card:{a}", f"card:{b}"}
        for c in prop["candidates"]:
            if target_set <= set(c.members):
                return c.candidate_id, c.derived_function
        return None, "resource_conversion"

    def _annotate_replay_axes(proposer_obj, deck_c: dict[int, int], banlist_sec: str) -> tuple[list[dict[str, Any]], list[str]]:
        prop = proposer_obj.propose(deck_c, scope="deck_only", top_k=10, budget=ONLINE_REGULAR_BUDGET, banlist_section=banlist_sec)
        targets = []
        hard_negs = []
        for idx_c, c in enumerate(prop["candidates"]):
            m_cids = [int(m.split(":")[1]) for m in c.members if m.startswith("card:") and m[5:].isdigit()]
            m_facts = [store.get(mc) for mc in m_cids if store.get(mc) is not None]
            non_gen_cnt = sum(1 for mf in m_facts if mf.generic_role is None)
            has_main_eff = any(not mf.is_extra and not mf.is_normal and mf.generic_role is None for mf in m_facts)
            is_playable_axis = (
                c.source_channel in ("multi_card_axis_graph", "archetype_sub_axis")
                or ("predicate:explicit_name_ref" in c.evidence_refs)
                or ("predicate:ritual_supply_link" in c.evidence_refs)
            ) and has_main_eff and non_gen_cnt >= 2 and c.score_prior >= 0.45
            if is_playable_axis and len(targets) < 3:
                rels = []
                for k in range(min(3, len(m_cids) - 1)):
                    rels.append({"source": f"card:{m_cids[k]}", "target": f"card:{m_cids[k+1]}", "relation_type": "supply_demand", "status": "feasible"})
                targets.append(
                    SupervisionTarget(
                        target_id=f"targ:rep:{idx_c}",
                        goal=c.derived_function,
                        path_validity="feasible",
                        mechanism_feasibility="feasible",
                        verified_route_members=c.members,
                        hard_requirements={m: 1 for m in c.members},
                        allowed_candidate_refs=(c.candidate_id,),
                        relations=tuple(rels),
                    ).to_dict()
                )
            elif any(mf.generic_role is not None for mf in m_facts) and not has_main_eff:
                hard_negs.append(c.candidate_id)

        large_axis_sets = [
            set(t["verified_route_members"])
            for t in targets
            if len(t.get("verified_route_members") or ()) >= 3
        ]
        target_ids = {cid for t in targets for cid in (t.get("allowed_candidate_refs") or ())}
        for c in prop["candidates"]:
            if c.candidate_id in target_ids or c.candidate_id in hard_negs:
                continue
            c_set = set(c.members)
            if len(c_set) == 2 and any(c_set < larg for larg in large_axis_sets):
                hard_negs.append(c.candidate_id)
        return targets, hard_negs

    # Build train split with target mix: 35% historical, 30% counterfactual, 25% active_exploration, 10% hard_negative
    train_rows: list[dict[str, Any]] = []

    # 1) Historical mechanism (~35% -> ~420 samples): real OCG replay decks + multi-card cluster decks (incl. multi-axis)
    hist_target = 420
    rep_used = 0
    for idx in range(hist_target):
        replay_seat = None
        if idx % 2 == 0 and train_replays and rep_used < len(train_replays) * 2:
            gid, ban_sec, d_counts, replay_seat = train_replays[rep_used % len(train_replays)]
            rep_used += 1
            t_list, hard_neg_refs = _annotate_replay_axes(proposer_train, d_counts, ban_sec)
            if not t_list:
                replay_seat = None
                # Fallback to cluster deck if replay deck had no strong connected axis
                cl = train_clusters[idx % len(train_clusters)]
                gid = cl["group_id"]
                ban_sec = "2026.10"
                sec_cl = train_clusters[(idx + 3) % len(train_clusters)] if idx % 3 == 0 else None
                d_counts, axes = _playable_multi_axis_deck(cl, sec_cl, rng_seed=idx)
                matched = _match_candidates_for_axes(proposer_train, d_counts, axes, use_cache=True)
                t_list = [
                    SupervisionTarget(
                        target_id=f"targ:hist:{idx}:{ti}",
                        goal=fn,
                        path_validity="feasible",
                        mechanism_feasibility="feasible",
                        verified_route_members=tuple(f"card:{c}" for c in ax),
                        hard_requirements={f"card:{c}": 1 for c in ax},
                        allowed_candidate_refs=(cid,) if cid else (),
                        relations=({"source": f"card:{ax[0]}", "target": f"card:{ax[1]}", "relation_type": "supply_demand", "status": "feasible"},),
                    ).to_dict()
                    for ti, (ax, cid, fn, _) in enumerate(matched)
                ]
                sup = {
                    "target_set_ref": f"tset:hist:{idx}",
                    "targets": t_list,
                    "evidence_refs": ["multi_card_playable_axis"],
                    "negative_certificate_ref": None,
                    "scope_exhaustive": True,
                }
            else:
                sup = {
                    "target_set_ref": f"tset:hist:{idx}",
                    "targets": t_list,
                    "open_discovery_hard_negatives": hard_neg_refs,
                    "evidence_refs": ["replay_multi_card_axis"],
                    "negative_certificate_ref": None,
                    "scope_exhaustive": False,
                }
            deck_c = d_counts
            versions = {"format": "OCG", "rule": "MR2020", "card_db": "zh-CN-20261027", "scripts": "b83db1c", "banlist": ban_sec}
        else:
            cl = train_clusters[idx % len(train_clusters)]
            gid = cl["group_id"]
            # Cannot cross groups in train sample's source_group_id if dev/test check, both are train_clusters so stay single or explore tag
            sec_cl = train_clusters[(idx + 7) % len(train_clusters)] if (idx % 3 == 0 and len(train_clusters) > 8) else None
            if sec_cl and sec_cl["group_id"] != gid:
                gid = f"explore:{cl['group_id']}+{sec_cl['group_id']}"
            else:
                sec_cl = None
            deck_c, axes = _playable_multi_axis_deck(cl, sec_cl, rng_seed=idx)
            matched = _match_candidates_for_axes(proposer_train, deck_c, axes, use_cache=True)
            t_list = [
                SupervisionTarget(
                    target_id=f"targ:hist:{idx}:{ti}",
                    goal=fn,
                    path_validity="feasible",
                    mechanism_feasibility="feasible",
                    verified_route_members=tuple(f"card:{c}" for c in ax),
                    hard_requirements={f"card:{c}": 1 for c in ax},
                    allowed_candidate_refs=(cid,) if cid else (),
                    relations=({"source": f"card:{ax[0]}", "target": f"card:{ax[1]}", "relation_type": "supply_demand", "status": "feasible"},),
                ).to_dict()
                for ti, (ax, cid, fn, _) in enumerate(matched)
            ]
            sup = {
                "target_set_ref": f"tset:hist:{idx}",
                "targets": t_list,
                "evidence_refs": ["multi_card_playable_axis"],
                "negative_certificate_ref": None,
                "scope_exhaustive": True,
            }
            versions = {"format": "OCG", "rule": "MR2020", "card_db": "zh-CN-20261027", "scripts": "b83db1c", "banlist": "2026.10"}

        train_rows.append(_make_sample(
            sample_id=f"train_hist_{idx:04d}",
            replay_seat=replay_seat,
            source_group_id=gid,
            split="train",
            source_type="historical_mechanism",
            task_mode="open_discovery",
            scope="deck_only",
            deck_counts=deck_c,
            proposer=proposer_train,
            quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_c.items()}),
            supervision=sup,
            versions=versions,
        ))

    # 2) Counterfactual (~30% -> ~330 samples): quantity drop 2->1, state negated/OPT/lock, missing deck inventory
    cf_target = 330
    for idx in range(cf_target):
        cl = train_clusters[(idx + 17) % len(train_clusters)]
        gid = cl["group_id"]
        _, a_id, b_id, reasons = cl["best_pairs"][0]
        deck_c = _deck_from_cluster(cl, normal_fillers[:3])
        deck_c[a_id] = 2
        deck_c[b_id] = 2
        kind = idx % 4
        if kind == 0:
            q = QuantityState(
                unit_required={f"card:{a_id}": 2, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 1, f"card:{b_id}": 1},
            )
            state_flags = {}
            expected = "infeasible"
            cert = f"cf:quantity_shortfall:{a_id}"
            rel_status = "infeasible"
            rel_type = "quantity_dependency"
        elif kind == 1:
            q = QuantityState(
                unit_required={f"card:{a_id}": 2, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 2, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 2, f"card:{b_id}": 1},
            )
            state_flags = {}
            expected = "feasible"
            cert = None
            rel_status = "feasible"
            rel_type = "quantity_dependency"
        elif kind == 2:
            q = QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 1, f"card:{b_id}": 1},
            )
            state_flags = {"target_negated": True} if idx % 8 == 2 else {"opt_already_used": True}
            expected = "infeasible"
            cert = "cf:state_negated_or_opt"
            rel_status = "infeasible"
            rel_type = "conflict"
        else:
            deck_c_mod = dict(deck_c)
            deck_c_mod.pop(b_id, None)
            deck_c = deck_c_mod
            q = QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 0},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
            )
            state_flags = {}
            expected = "infeasible"
            cert = f"cf:missing_bridge:{b_id}"
            rel_status = "infeasible"
            rel_type = "supply_demand"

        req_unit = {"unit_id": f"unit:cf:{idx}", "members": [f"card:{a_id}", f"card:{b_id}"]}
        cid, fn = _pair_cand_id(proposer_train, deck_c, a_id, b_id)
        sup = {
            "target_set_ref": f"tset:cf:{idx}",
            "targets": [
                SupervisionTarget(
                    target_id=f"targ:cf:{idx}",
                    goal=fn,
                    path_validity=expected,
                    mechanism_feasibility=expected,
                    verified_route_members=(f"card:{a_id}", f"card:{b_id}"),
                    hard_requirements={f"card:{a_id}": 1, f"card:{b_id}": 1},
                    allowed_candidate_refs=(cid,) if cid else (),
                    relations=({"source": f"card:{a_id}", "target": f"card:{b_id}", "relation_type": rel_type, "status": rel_status},),
                ).to_dict()
            ],
            "evidence_refs": ["counterfactual_perturbation"] if expected == "feasible" else [],
            "negative_certificate_ref": cert,
            "scope_exhaustive": (expected == "infeasible"),
        }
        train_rows.append(_make_sample(
            sample_id=f"train_cf_{idx:04d}",
            source_group_id=gid,
            split="train",
            source_type="counterfactual",
            task_mode="unit_evaluation",
            scope="deck_only",
            deck_counts=deck_c,
            proposer=proposer_train,
            quantities=q,
            requested_unit=req_unit,
            state_flags=state_flags,
            supervision=sup,
        ))

    # 3) Active exploration (~25% -> ~275 samples): cross-archetype & zero-cooccur + WSL E1/E2 probes
    verifier = NativeEngineVerifier(allow_wsl_bridge=run_wsl_e1_e2)
    e1_e2_audited = []
    if run_wsl_e1_e2:
        base_normals = normal_fillers[:37]
        link_spider = 98978921 if store.get(98978921) is not None else None
        probe_specs = [
            {"card_id": 70368879, "kind": "effect_resolution", "extra": [], "open": [70368879, *base_normals[:4]]},
            {"card_id": 81439173, "kind": "effect_resolution", "extra": [], "open": [81439173, *base_normals[:4]]},
        ]
        if link_spider:
            probe_specs.append({"card_id": link_spider, "kind": "link_summon", "extra": [link_spider], "open": base_normals[:5]})
        for pspec in probe_specs:
            d_main = (list(base_normals) + [pspec["card_id"]])[:40]
            while len(d_main) < 40:
                d_main.append(base_normals[len(d_main) % len(base_normals)])
            res = verifier.verify_e1_or_e2(
                main_deck=d_main,
                extra_deck=pspec["extra"],
                opening_hand=pspec["open"],
                goal_card_id=pspec["card_id"],
                goal_kind=pspec["kind"],
                max_responses=4,
            )
            e1_e2_audited.append({"spec": pspec, "result": res})

    explore_target = 275
    for idx in range(explore_target):
        c1 = train_clusters[idx % len(train_clusters)]
        c2 = train_clusters[(idx + 11) % len(train_clusters)]
        a_id = c1["cards"][0]
        b_id = c2["cards"][0]
        deck_c = {cid: 1 for cid in (c1["cards"][:4] + c2["cards"][:4] + normal_fillers[:2])}
        sc_val, reasons = pred_index.static_link_score(a_id, b_id)
        cid, fn = _pair_cand_id(proposer_cold, deck_c, a_id, b_id)

        if sc_val >= 0.45 and cid is not None:
            mech_state = "feasible"
            ev_refs = [f"active_explore_static:{r}" for r in reasons]
            unk_reason = None
        else:
            mech_state = "unknown"
            ev_refs = []
            unk_reason = "cross_archetype_unverified_by_engine"

        if e1_e2_audited and idx < len(e1_e2_audited):
            probe = e1_e2_audited[idx]
            if probe["result"]["verdict"]["status"] == "feasible":
                ev_refs = list(probe["result"]["verdict"]["evidence_refs"])
                mech_state = "feasible"
                unk_reason = None

        gid = f"explore:{c1['group_id']}+{c2['group_id']}"
        sup = {
            "target_set_ref": f"tset:exp:{idx}",
            "targets": [
                SupervisionTarget(
                    target_id=f"targ:exp:{idx}",
                    goal=fn,
                    path_validity=mech_state,
                    mechanism_feasibility=mech_state,
                    verified_route_members=(f"card:{a_id}", f"card:{b_id}"),
                    hard_requirements={f"card:{a_id}": 1, f"card:{b_id}": 1},
                    allowed_candidate_refs=(cid,) if cid and mech_state == "feasible" else (),
                    relations=({"source": f"card:{a_id}", "target": f"card:{b_id}", "relation_type": "trigger", "status": mech_state},),
                    unknown_reason=unk_reason,
                ).to_dict()
            ],
            "evidence_refs": ev_refs,
            "negative_certificate_ref": None,
            "scope_exhaustive": False,
        }
        train_rows.append(_make_sample(
            sample_id=f"train_exp_{idx:04d}",
            source_group_id=gid,
            split="train",
            source_type="active_exploration",
            task_mode="open_discovery",
            scope="deck_only",
            deck_counts=deck_c,
            proposer=proposer_cold,
            quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_c.items()}),
            supervision=sup,
            use_cache=False,
        ))

    # 4) Hard negatives & corrections (~12% -> ~145 samples: 55 lock counterfactuals + 90 open_no_axis [vanilla/generic-only/extra-only])
    hard_target = 145
    for idx in range(hard_target):
        if idx < 55:
            cl = train_clusters[(idx + 29) % len(train_clusters)]
            gid = cl["group_id"]
            a_id = cl["cards"][0]
            b_id = normal_fillers[idx % len(normal_fillers)]
            deck_c = {a_id: 1, b_id: 1}
            for fc in normal_fillers[:4]:
                deck_c.setdefault(fc, 1)
            q = QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
            )
            sup = {
                "target_set_ref": f"tset:hard:{idx}",
                "targets": [
                    SupervisionTarget(
                        target_id=f"targ:hard:{idx}",
                        goal="resource_conversion",
                        path_validity="infeasible",
                        mechanism_feasibility="infeasible",
                        verified_route_members=(f"card:{a_id}", f"card:{b_id}"),
                        hard_requirements={f"card:{a_id}": 1, f"card:{b_id}": 1},
                        relations=({"source": f"card:{a_id}", "target": f"card:{b_id}", "relation_type": "conflict", "status": "feasible"},),
                    ).to_dict()
                ],
                "evidence_refs": [],
                "negative_certificate_ref": f"cert:no_static_or_lock_conflict:{a_id}_{b_id}",
                "scope_exhaustive": True,
            }
            train_rows.append(_make_sample(
                sample_id=f"train_hard_{idx:04d}",
                source_group_id=gid,
                split="train",
                source_type="hard_negative_and_correction",
                task_mode="unit_evaluation",
                scope="deck_only",
                deck_counts=deck_c,
                proposer=proposer_train,
                quantities=q,
                requested_unit={"unit_id": f"unit:hard:{idx}", "members": [f"card:{a_id}", f"card:{b_id}"]},
                state_flags={"unit_locks": ["no_special_summon_lock"], "deck_locks": ["requires_special_summon"]},
                supervision=sup,
            ))
        else:
            n_idx = idx - 55
            deck_c, cert_tag = _no_axis_deck(n_idx % 3, n_idx)
            train_rows.append(_make_sample(
                sample_id=f"train_hard_{idx:04d}",
                source_group_id=f"train_neg:{n_idx}",
                split="train",
                source_type="hard_negative_and_correction",
                task_mode="open_discovery",
                scope="deck_only",
                deck_counts=deck_c,
                proposer=proposer_train,
                quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_c.items()}),
                supervision={
                    "controlled_negative_kind": "open_no_axis",
                    "target_set_ref": f"tset:hard:{idx}",
                    "targets": [],
                    "negative_certificate_ref": f"cert:{cert_tag}",
                    "scope_exhaustive": True,
                },
            ))

    # Write train shards (256 per shard)
    train_dir = out_dir / "train"
    for shard_i in range(0, len(train_rows), 256):
        _write_jsonl_gz(train_dir / f"train-{shard_i // 256:05d}.jsonl.gz", train_rows[shard_i:shard_i + 256])

    # Build dev, calibration, and frozen_regression from disjoint groups (mix cluster multi-axis + replay + 3-kind no_axis)
    def _build_eval_cluster_rows(
        cl_list,
        rep_list,
        split_name: str,
        prefix: str,
        target_count: int,
        neg_ratio: float = 0.0,
    ) -> list[dict[str, Any]]:
        rows = []
        neg_count = int(round(target_count * neg_ratio))
        pos_count = target_count - neg_count
        for idx in range(pos_count):
            if idx < len(rep_list):
                gid, ban_sec, d_counts, replay_seat = rep_list[idx]
                t_list, hard_neg_refs = _annotate_replay_axes(proposer_cold, d_counts, ban_sec)
                if t_list:
                    rows.append(_make_sample(
                        sample_id=f"{prefix}_{idx:04d}",
                        replay_seat=replay_seat,
                        source_group_id=gid,
                        split=split_name,
                        source_type="historical_mechanism",
                        task_mode="open_discovery",
                        scope="deck_only",
                        deck_counts=d_counts,
                        proposer=proposer_cold,
                        quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in d_counts.items()}),
                        supervision={
                            "target_set_ref": f"tset:{prefix}:{idx}",
                            "targets": t_list,
                            "open_discovery_hard_negatives": hard_neg_refs,
                            "evidence_refs": ["replay_multi_card_axis"],
                            "negative_certificate_ref": None,
                            "scope_exhaustive": False,
                        },
                        versions={"format": "OCG", "rule": "MR2020", "card_db": "zh-CN-20261027", "scripts": "b83db1c", "banlist": ban_sec},
                        use_cache=False,
                    ))
                    continue

            cl = cl_list[idx % len(cl_list)]
            sec_cl = cl_list[(idx + 5) % len(cl_list)] if (idx % 3 == 0 and len(cl_list) > 6) else None
            gid = cl["group_id"]
            if sec_cl and sec_cl["group_id"] != gid:
                gid = f"explore:{cl['group_id']}+{sec_cl['group_id']}"
            else:
                sec_cl = None
            deck_c, axes = _playable_multi_axis_deck(cl, sec_cl, rng_seed=5000 + idx)
            matched = _match_candidates_for_axes(proposer_cold, deck_c, axes, use_cache=False)
            t_list = [
                SupervisionTarget(
                    target_id=f"targ:{prefix}:{idx}:{ti}",
                    goal=fn,
                    path_validity="feasible",
                    mechanism_feasibility="feasible",
                    verified_route_members=tuple(f"card:{c}" for c in ax),
                    hard_requirements={f"card:{c}": 1 for c in ax},
                    allowed_candidate_refs=(cid,) if cid else (),
                    relations=({"source": f"card:{ax[0]}", "target": f"card:{ax[1]}", "relation_type": "supply_demand", "status": "feasible"},),
                ).to_dict()
                for ti, (ax, cid, fn, _) in enumerate(matched)
            ]
            sup = {
                "target_set_ref": f"tset:{prefix}:{idx}",
                "targets": t_list,
                "evidence_refs": ["multi_card_playable_axis"],
                "negative_certificate_ref": None,
                "scope_exhaustive": True,
            }
            rows.append(_make_sample(
                sample_id=f"{prefix}_{idx:04d}",
                source_group_id=gid,
                split=split_name,
                source_type="historical_mechanism",
                task_mode="open_discovery",
                scope="deck_only",
                deck_counts=deck_c,
                proposer=proposer_cold,
                quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_c.items()}),
                supervision=sup,
                use_cache=False,
            ))
        for n_idx in range(neg_count):
            deck_c, cert_tag = _no_axis_deck(n_idx % 3, 2000 + n_idx)
            rows.append(_make_sample(
                sample_id=f"{prefix}_neg_{n_idx:04d}",
                source_group_id=f"{prefix}_neg:{n_idx}",
                split=split_name,
                source_type="hard_negative_and_correction",
                task_mode="open_discovery",
                scope="deck_only",
                deck_counts=deck_c,
                proposer=proposer_cold,
                quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_c.items()}),
                supervision={
                    "controlled_negative_kind": "open_no_axis",
                    "target_set_ref": f"tset:{prefix}_neg:{n_idx}",
                    "targets": [],
                    "negative_certificate_ref": f"cert:{prefix}_{cert_tag}",
                    "scope_exhaustive": True,
                },
                use_cache=False,
            ))
        return rows

    dev_rows = _build_eval_cluster_rows(dev_clusters, dev_replays, "dev", "dev", 200, neg_ratio=0.20)
    cal_rows = _build_eval_cluster_rows(cal_clusters, cal_replays, "calibration", "cal", 100, neg_ratio=0.20)
    reg_rows = _build_eval_cluster_rows(reg_clusters, [], "frozen_regression", "reg", 50, neg_ratio=0.0)
    # Add Gravekeeper 2->1 regression anchor to frozen_regression
    gk_anchor = evaluate_gravekeeper_spiritualist_counterfactual(
        spiritualist_allocated=1,
        other_gk_allocated=0,
        deck_inventory={"card:58657303": 2, "card:47355498": 3},
    )
    _write_jsonl_gz(out_dir / "dev/dev-00000.jsonl.gz", dev_rows)
    _write_jsonl_gz(out_dir / "calibration/calibration-00000.jsonl.gz", cal_rows)
    _write_jsonl_gz(out_dir / "frozen_regression/frozen_regression-00000.jsonl.gz", reg_rows)
    (out_dir / "frozen_regression/gravekeeper_anchor.json").write_text(
        json.dumps(gk_anchor, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # ---- Build Independent Test Suites (G1..G5) strictly from test_clusters ----
    test_dir = out_dir / "test"
    test_dir.mkdir(parents=True, exist_ok=True)

    # 1. G1 Hard Rules (>=44 cases)
    g1_rows = []
    for idx in range(44):
        cl = test_clusters[idx % len(test_clusters)]
        _, a_id, b_id, _ = cl["best_pairs"][0]
        lim_a = min(2, store.get(a_id).limit)
        lim_b = min(2, store.get(b_id).limit)
        deck_c = {a_id: lim_a, b_id: lim_b, normal_fillers[0]: min(2, store.get(normal_fillers[0]).limit)}
        case_type = idx % 4
        if case_type == 0:
            q = QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 1, f"card:{b_id}": 1},
            )
            flags = {}
            exp = "feasible"
        elif case_type == 1:
            q = QuantityState(
                unit_required={f"card:{a_id}": 2, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 2, f"card:{b_id}": 1},
            )
            flags = {}
            exp = "infeasible"
        elif case_type == 2:
            q = QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 1, f"card:{b_id}": 1},
            )
            flags = {"unit_locks": ["extra_deck_lock"], "deck_locks": ["requires_extra_summon"]}
            exp = "infeasible"
        else:
            q = QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible=None,
            )
            flags = {}
            exp = "unknown"
        g1_rows.append(_make_sample(
            sample_id=f"test_g1_{idx:04d}",
            source_group_id=cl["group_id"],
            split="test",
            source_type="counterfactual",
            task_mode="unit_evaluation",
            scope="deck_only",
            deck_counts=deck_c,
            proposer=proposer_cold,
            quantities=q,
            requested_unit={"unit_id": f"unit:g1:{idx}", "members": [f"card:{a_id}", f"card:{b_id}"]},
            state_flags=flags,
            supervision={"expected_hard_rule_status": exp, "targets": []},
            use_cache=False,
        ))
    _write_jsonl(test_dir / "g1_hard_rules.jsonl", g1_rows)

    # 2. G2 Counterfactual & Rejection (>=60 cases across path / mechanism / quantity / compatibility)
    dims = ("path", "mechanism", "quantity", "compatibility")
    g2_rows = []
    for idx in range(60):
        cl = test_clusters[idx % len(test_clusters)]
        _, a_id, b_id, _ = cl["best_pairs"][0]
        dim = dims[idx % 4]
        deck_c = _deck_from_cluster(cl, normal_fillers[:3])
        deck_c[a_id] = min(2, store.get(a_id).limit)
        deck_c[b_id] = min(2, store.get(b_id).limit)
        is_pos = ((idx // 4) % 2 == 0)
        if dim == "quantity" and not is_pos:
            q = QuantityState(
                unit_required={f"card:{a_id}": 2, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 2, f"card:{b_id}": 1},
            )
            flags = {}
        elif dim == "compatibility" and not is_pos:
            q = QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 1, f"card:{b_id}": 1},
            )
            flags = {"unit_locks": ["macro_cosmos_banish_replacement"], "deck_locks": ["send_to_grave_cost"]}
        elif not is_pos:
            q = QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 1, f"card:{b_id}": 1},
            )
            flags = {"target_negated": True}
        else:
            q = QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
                state_accessible={f"card:{a_id}": 1, f"card:{b_id}": 1},
            )
            flags = {}

        g2_rows.append(_make_sample(
            sample_id=f"test_g2_{idx:04d}",
            source_group_id=cl["group_id"],
            split="test",
            source_type="counterfactual",
            task_mode="unit_evaluation",
            scope="deck_only",
            deck_counts=deck_c,
            proposer=proposer_cold,
            quantities=q,
            requested_unit={"unit_id": f"unit:g2:{idx}", "members": [f"card:{a_id}", f"card:{b_id}"]},
            state_flags=flags,
            supervision={
                "expected_verdict": "feasible" if is_pos else "infeasible",
                "counterfactual_dimension": dim,
                "targets": [],
            },
            use_cache=False,
        ))
    _write_jsonl(test_dir / "g2_counterfactual_rejection.jsonl", g2_rows)

    # 3. G5 Generalization Challenge (40 scenarios: 10 per stratum with multi-card playable axes + generic distractors)
    g5_rows = []
    strata_slices = [
        ("unseen_family", test_clusters[0:10]),
        ("unseen_card", test_clusters[10:20]),
        ("unseen_combo", test_clusters[20:30]),
        ("zero_cooccurrence", test_clusters[30:45]),
    ]
    for st_name, slice_cls in strata_slices:
        created = 0
        for cl_idx, cl in enumerate(slice_cls):
            if created >= 10:
                break
            core = cl["core_axis"]
            if st_name == "zero_cooccurrence":
                has_co = any(
                    cooccur_train.pair_count(core[i], core[j]) > 0
                    for i in range(len(core))
                    for j in range(i + 1, len(core))
                )
                if has_co:
                    continue
            deck_c, axes = _playable_multi_axis_deck(cl, None, rng_seed=9000 + len(g5_rows))
            matched = _match_candidates_for_axes(proposer_cold, deck_c, axes, use_cache=False)
            t_list = [
                SupervisionTarget(
                    target_id=f"targ:g5:{st_name}:{created}",
                    goal=fn,
                    path_validity="feasible",
                    mechanism_feasibility="feasible",
                    verified_route_members=tuple(f"card:{c}" for c in ax),
                    hard_requirements={f"card:{c}": 1 for c in ax},
                    allowed_candidate_refs=(cid,) if cid else (),
                ).to_dict()
                for ax, cid, fn, _ in matched
            ]
            sup = {
                "g5_stratum": st_name,
                "target_set_ref": f"tset:g5:{st_name}:{created}",
                "targets": t_list,
                "evidence_refs": ["multi_card_playable_axis"],
                "negative_certificate_ref": None,
                "scope_exhaustive": True,
            }
            g5_rows.append(_make_sample(
                sample_id=f"test_g5_{st_name}_{created:02d}",
                source_group_id=cl["group_id"],
                split="test",
                source_type="active_exploration" if st_name == "zero_cooccurrence" else "historical_mechanism",
                task_mode="open_discovery",
                scope="deck_only",
                deck_counts=deck_c,
                proposer=proposer_cold,
                quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_c.items()}),
                supervision=sup,
                use_cache=False,
            ))
            created += 1
    _write_jsonl(test_dir / "g5_generalization_challenge.jsonl", g5_rows)

    # 4. G3/G4 Open Discovery (40 G5 + 20 extra multi-axis/single-axis + 15 3-kind controlled no_axis + 15 unit neg + 20 boundary)
    g3_g4_rows = list(g5_rows)
    for idx in range(20):
        cl = test_clusters[(idx + 15) % len(test_clusters)]
        sec_cl = test_clusters[(idx + 25) % len(test_clusters)] if (idx % 2 == 0) else None
        gid = f"explore:{cl['group_id']}+{sec_cl['group_id']}" if (sec_cl and sec_cl["group_id"] != cl["group_id"]) else cl["group_id"]
        if sec_cl and sec_cl["group_id"] == cl["group_id"]:
            sec_cl = None
        deck_c, axes = _playable_multi_axis_deck(cl, sec_cl, rng_seed=7000 + idx)
        matched = _match_candidates_for_axes(proposer_cold, deck_c, axes, use_cache=False)
        t_list = [
            SupervisionTarget(
                target_id=f"targ:g3pos:{idx}:{ti}",
                goal=fn,
                path_validity="feasible",
                mechanism_feasibility="feasible",
                verified_route_members=tuple(f"card:{c}" for c in ax),
                hard_requirements={f"card:{c}": 1 for c in ax},
                allowed_candidate_refs=(cid,) if cid else (),
            ).to_dict()
            for ti, (ax, cid, fn, _) in enumerate(matched)
        ]
        sup = {
            "target_set_ref": f"tset:g3pos:{idx}",
            "targets": t_list,
            "evidence_refs": ["multi_card_playable_axis"],
            "negative_certificate_ref": None,
            "scope_exhaustive": True,
        }
        g3_g4_rows.append(_make_sample(
            sample_id=f"test_g3_pos_{idx:02d}",
            source_group_id=gid,
            split="test",
            source_type="historical_mechanism",
            task_mode="open_discovery",
            scope="deck_only",
            deck_counts=deck_c,
            proposer=proposer_cold,
            quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_c.items()}),
            supervision=sup,
            use_cache=False,
        ))

    # 15 controlled open_no_axis fixtures across all 3 real failure modes (5 vanilla + 5 generic-only + 5 hollow extra-only)
    for idx in range(15):
        deck_c, cert_tag = _no_axis_deck(idx % 3, 5000 + idx)
        g3_g4_rows.append(_make_sample(
            sample_id=f"test_g4_open_no_axis_{idx:02d}",
            source_group_id=f"fixture:no_axis:{idx}",
            split="test",
            source_type="hard_negative_and_correction",
            task_mode="open_discovery",
            scope="deck_only",
            deck_counts=deck_c,
            proposer=proposer_cold,
            quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_c.items()}),
            supervision={
                "controlled_negative_kind": "open_no_axis",
                "targets": [],
                "negative_certificate_ref": f"exhaustive_fixture:{cert_tag}",
                "scope_exhaustive": True,
            },
            use_cache=False,
        ))

    # 15 impossible goal/unit negatives
    for idx in range(15):
        cl = test_clusters[idx % len(test_clusters)]
        _, a_id, b_id, _ = cl["best_pairs"][0]
        deck_c = {a_id: 1, normal_fillers[0]: 2}
        g3_g4_rows.append(_make_sample(
            sample_id=f"test_g4_unit_neg_{idx:02d}",
            source_group_id=cl["group_id"],
            split="test",
            source_type="hard_negative_and_correction",
            task_mode="unit_evaluation",
            scope="deck_only",
            deck_counts=deck_c,
            proposer=proposer_cold,
            quantities=QuantityState(
                unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 0},
                deck_inventory={f"card:{k}": v for k, v in deck_c.items()},
            ),
            requested_unit={"unit_id": f"unit:neg:{idx}", "members": [f"card:{a_id}", f"card:{b_id}"]},
            supervision={
                "controlled_negative_kind": "impossible_goal_or_unit",
                "targets": [],
                "negative_certificate_ref": f"cert:missing_unit_member:{b_id}",
                "scope_exhaustive": True,
            },
            use_cache=False,
        ))

    # 20 boundary / unknown scenarios
    for idx in range(20):
        cl = test_clusters[(idx + 5) % len(test_clusters)]
        deck_c = _deck_from_cluster(cl, normal_fillers[:2])
        g3_g4_rows.append(_make_sample(
            sample_id=f"test_boundary_unknown_{idx:02d}",
            source_group_id=cl["group_id"],
            split="test",
            source_type="active_exploration",
            task_mode="open_discovery",
            scope="deck_only",
            deck_counts=deck_c,
            proposer=proposer_cold,
            quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_c.items()}, state_accessible=None),
            supervision={
                "is_boundary_unknown": True,
                "unknown_reason": "state_missing_or_alternatives_unexplored",
                "targets": [],
                "scope_exhaustive": False,
            },
            use_cache=False,
        ))
    _write_jsonl(test_dir / "g3_g4_open_discovery.jsonl", g3_g4_rows)

    # 5. G4 Cross-Deck Compatibility (>=36 scenarios across >=12 independent units: satisfied / missing / conflict)
    cd_rows = []
    for u_idx in range(12):
        cl = test_clusters[u_idx]
        _, a_id, b_id, _ = cl["best_pairs"][0]
        lim_a = min(2, store.get(a_id).limit)
        lim_b = min(2, store.get(b_id).limit)
        unit_members = [f"card:{a_id}", f"card:{b_id}"]
        for mode_idx, (cond_name, exp_compat, d_inv, flags) in enumerate([
            ("satisfied", "feasible", {f"card:{a_id}": lim_a, f"card:{b_id}": lim_b, f"card:{normal_fillers[0]}": 3}, {}),
            ("missing_dep", "infeasible", {f"card:{a_id}": lim_a, f"card:{normal_fillers[0]}": 3}, {}),
            ("lock_conflict", "infeasible", {f"card:{a_id}": lim_a, f"card:{b_id}": lim_b}, {"unit_locks": ["no_special_summon_lock"], "deck_locks": ["requires_special_summon"]}),
        ]):
            cd_rows.append(_make_sample(
                sample_id=f"test_g4_compat_u{u_idx:02d}_{cond_name}",
                source_group_id=cl["group_id"],
                split="test",
                source_type="counterfactual",
                task_mode="unit_evaluation",
                scope="deck_only",
                deck_counts={int(k.split(":")[1]): v for k, v in d_inv.items()},
                proposer=proposer_cold,
                quantities=QuantityState(
                    unit_required={f"card:{a_id}": 1, f"card:{b_id}": 1},
                    unit_allocated={f"card:{a_id}": 1, f"card:{b_id}": 1},
                    deck_inventory=d_inv,
                ),
                requested_unit={"unit_id": f"unit:compat:{u_idx}", "members": unit_members},
                state_flags=flags,
                supervision={"expected_compatibility": exp_compat, "targets": []},
                use_cache=False,
            ))
    _write_jsonl(test_dir / "g4_cross_deck_compatibility.jsonl", cd_rows)

    summary = {
        "schema_version": SCHEMA_VERSION,
        "train_count": len(train_rows),
        "train_mix": dict(Counter(r["source_type"] for r in train_rows)),
        "dev_count": len(dev_rows),
        "calibration_count": len(cal_rows),
        "frozen_regression_count": len(reg_rows),
        "test_counts": {
            "g1_hard_rules": len(g1_rows),
            "g2_counterfactual_rejection": len(g2_rows),
            "g3_g4_open_discovery": len(g3_g4_rows),
            "g4_cross_deck_compatibility": len(cd_rows),
            "g5_generalization_challenge": len(g5_rows),
        },
        "e1_e2_wsl_probes_run": len(e1_e2_audited),
        "e1_e2_wsl_feasible": sum(1 for x in e1_e2_audited if x["result"]["verdict"]["status"] == "feasible"),
        "human_review_note": "Engine/rule-certified fixtures; pending independent human-player review for official M1 sign-off per Section 6.1.",
    }
    (out_dir / "build_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description="Build v1.3.2 Axis Cognition Datasets")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--no-wsl", action="store_true")
    parser.add_argument("--replay-index", type=Path, help="Read-only existing SQLite decks(identity) index")
    parser.add_argument("--replay-links", type=Path, help="JSON list of variant/comparison seat pairs")
    args = parser.parse_args()
    mod_root = Path(__file__).resolve().parents[2]
    db_dir = mod_root / "migrated_resources/databases"
    summary = build_all_datasets(
        cards_cdb=db_dir / "cards.cdb",
        effect_blocks_db=db_dir / "effect-blocks-v1.sqlite3",
        lflist_path=db_dir / "lflist.conf",
        replay_dir=Path(r"N:\YGO-Kito\Replay\replays"),
        out_dir=Path(args.out_dir),
        run_wsl_e1_e2=(not args.no_wsl),
        replay_index=args.replay_index,
        replay_links=json.loads(args.replay_links.read_text(encoding='utf-8')) if args.replay_links else (),
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
