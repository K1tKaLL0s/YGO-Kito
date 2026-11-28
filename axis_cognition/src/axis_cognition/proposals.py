"""Three-channel natural candidate proposer with multi-card axes, standalone generics & 20% exploration quota."""
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from .contracts import FUNCTION_VOCAB, NaturalCandidate, canonical_digest
from .facts_and_index import (
    CardFactStore,
    CooccurrencePriorIndex,
    MechanismEvidenceLibrary,
    PredicateInvertedIndex,
)


@dataclass(frozen=True)
class SearchBudget:
    mode: str
    beam_width: int
    max_depth: int
    max_states: int
    max_engine_calls: int
    wall_timeout_ms: int
    trigger_reason: Optional[str] = None


ONLINE_REGULAR_BUDGET = SearchBudget(
    mode="online_regular",
    beam_width=16,
    max_depth=4,
    max_states=256,
    max_engine_calls=0,
    wall_timeout_ms=250,
)

ONLINE_SUPPLEMENT_BUDGET = SearchBudget(
    mode="online_supplement",
    beam_width=32,
    max_depth=6,
    max_states=1024,
    max_engine_calls=0,
    wall_timeout_ms=500,
    trigger_reason="low_confidence_or_incomplete_beam",
)

FINAL_ENGINE_FALLBACK_BUDGET = SearchBudget(
    mode="final_engine_fallback",
    beam_width=5,
    max_depth=20,
    max_states=64,
    max_engine_calls=5,
    wall_timeout_ms=2000,
)

OFFLINE_EXPLORATION_BUDGET = SearchBudget(
    mode="offline_exploration",
    beam_width=32,
    max_depth=6,
    max_states=10000,
    max_engine_calls=50,
    wall_timeout_ms=60000,
)


@dataclass
class PruningLedger:
    """Distinguishes irreversible hard conflicts from heuristic/budget truncation."""
    hard_conflict_pruned: list[dict[str, Any]] = field(default_factory=list)
    heuristic_pruned: list[dict[str, Any]] = field(default_factory=list)
    budget_pruned: list[dict[str, Any]] = field(default_factory=list)
    expanded_states: int = 0
    budget_exhausted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "expanded_states": self.expanded_states,
            "budget_exhausted": self.budget_exhausted,
            "hard_conflict_count": len(self.hard_conflict_pruned),
            "heuristic_pruned_count": len(self.heuristic_pruned),
            "budget_pruned_count": len(self.budget_pruned),
            "hard_conflict_pruned": self.hard_conflict_pruned[:16],
            "heuristic_pruned": self.heuristic_pruned[:16],
            "budget_pruned": self.budget_pruned[:16],
        }


def _infer_function(store: CardFactStore, card_ids: list[int], link_reasons: tuple[str, ...]) -> str:
    roles = set()
    for cid in card_ids:
        f = store.get(cid)
        if f:
            roles.update(f.semantic_roles)
    if roles & {"fusion", "synchro", "xyz", "link", "ritual"}:
        return "summon_extension"
    if "search" in roles or "search_to_target" in link_reasons:
        return "search"
    if "recover" in roles or "grave_supply_to_consumer" in link_reasons:
        return "recover"
    if "negate_disrupt" in roles:
        return "response_disruption"
    if "removal" in roles:
        return "board_removal"
    if "protection" in roles:
        return "protection"
    if "special_summon" in roles:
        return "material_supply"
    if "draw" in roles:
        return "sustain_loop"
    return FUNCTION_VOCAB[0]


def _select_component_core(
    comp_cards: list[int],
    adj: dict[int, set[int]],
    store: CardFactStore,
    max_members: int = 16,
) -> list[int]:
    if len(comp_cards) <= max_members:
        return sorted(comp_cards)
    ranked = sorted(
        comp_cards,
        key=lambda cid: (
            -(0 if (store.get(cid) and store.get(cid).is_extra) else 1),
            -len(adj.get(cid, ())),
            cid,
        ),
    )
    return sorted(ranked[:max_members])


class NaturalCandidateProposer:
    """Three-channel proposer: prioritized inverted pairs + multi-card playable axes + standalone generics + 20% exploration."""

    def __init__(
        self,
        store: CardFactStore,
        predicate_index: PredicateInvertedIndex,
        cooccurrence_prior: Optional[CooccurrencePriorIndex] = None,
        mechanism_lib: Optional[MechanismEvidenceLibrary] = None,
        exploration_quota_ratio: float = 0.20,
    ):
        self.store = store
        self.predicate_index = predicate_index
        self.cooccurrence_prior = cooccurrence_prior
        self.mechanism_lib = mechanism_lib
        self.exploration_quota_ratio = exploration_quota_ratio

    def _build_cand(
        self,
        *,
        member_cids: list[int],
        deck_card_counts: dict[int, int],
        reasons: tuple[str, ...],
        score_prior: float,
        source_channel: str,
        is_low_freq: bool,
    ) -> NaturalCandidate:
        uniq_cids = sorted(set(member_cids))
        members = tuple(f"card:{c}" for c in uniq_cids)
        func = _infer_function(self.store, uniq_cids, reasons)
        unit_req = {f"card:{c}": 1 for c in uniq_cids}
        unit_alloc = {f"card:{c}": min(deck_card_counts.get(c, 0), 1) for c in uniq_cids}
        cid = "cand:" + canonical_digest({"members": members, "func": func})[:20]
        return NaturalCandidate(
            candidate_id=cid,
            derived_function=func,
            members=members,
            unit_required=unit_req,
            unit_allocated=unit_alloc,
            evidence_refs=tuple(f"predicate:{r}" for r in sorted(set(reasons))),
            source_channel=source_channel,
            score_prior=round(score_prior, 4),
            is_exploration_quota=False,
            is_low_freq_or_zero_cooccur=is_low_freq,
        )

    def propose(
        self,
        deck_card_counts: dict[int, int],
        *,
        pool_card_ids: Optional[list[int]] = None,
        scope: str = "deck_only",
        top_k: int = 10,
        budget: SearchBudget = ONLINE_REGULAR_BUDGET,
        use_cache: bool = True,
        banlist_section: Optional[str] = None,
        banlist_limits: Optional[dict[int, int]] = None,
    ) -> dict[str, Any]:
        ledger = PruningLedger()
        cards_in_deck = sorted(c for c, n in deck_card_counts.items() if n > 0)
        search_pool = list(cards_in_deck)
        if scope == "card_pool" and pool_card_ids:
            extra = [c for c in sorted(set(pool_card_ids)) if c not in deck_card_counts]
            search_pool.extend(extra[:64])

        main_pool: list[NaturalCandidate] = []
        exploration_pool: list[NaturalCandidate] = []
        seen_member_sets: set[frozenset[str]] = set()

        # Prioritized candidate pairs from predicate/text-reference/ritual inverted buckets
        prioritized_pairs = self.predicate_index.deck_candidate_pairs(
            search_pool,
            max_pairs=max(2048, budget.max_states * 8),
        )
        strong_adj: dict[int, set[int]] = defaultdict(set)
        edge_info: dict[tuple[int, int], tuple[float, tuple[str, ...]]] = {}
        deck_set = set(cards_in_deck)

        for static_score, a, b, reasons in prioritized_pairs:
            if scope != "card_pool" and (a not in deck_set or b not in deck_set):
                continue
            if a not in deck_set and b not in deck_set:
                continue
            fa = self.store.get(a)
            fb = self.store.get(b)
            if fa is None or fb is None:
                continue
            if (
                self.store.limit_for(a, banlist_section, custom_limits=banlist_limits) == 0
                or self.store.limit_for(b, banlist_section, custom_limits=banlist_limits) == 0
            ):
                ledger.hard_conflict_pruned.append({"pair": [a, b], "reason": "forbidden_banlist_limit_0"})
                continue
            if ledger.expanded_states >= budget.max_states:
                ledger.budget_exhausted = True
                ledger.budget_pruned.append({"pair": [a, b], "reason": "max_states_reached"})
                break
            ledger.expanded_states += 1

            edge_info[(min(a, b), max(a, b))] = (static_score, reasons)
            if static_score >= 0.45:
                strong_adj[a].add(b)
                strong_adj[b].add(a)

        # 1. Extract multi-card connected playable axes from strong_adj
        visited: set[int] = set()
        components: list[list[int]] = []
        for c in sorted(strong_adj.keys()):
            if c in visited:
                continue
            comp = []
            stack = [c]
            visited.add(c)
            while stack:
                u = stack.pop()
                comp.append(u)
                for v in sorted(strong_adj[u]):
                    if v not in visited:
                        visited.add(v)
                        stack.append(v)
            if len(comp) >= 2:
                components.append(sorted(comp))

        def _canon(cid: int) -> int:
            f = self.store.get(cid)
            return (f.alias or cid) if (f is not None and f.alias) else cid

        def _dedup_by_alias(cids: list[int]) -> list[int]:
            by_ca: dict[int, int] = {}
            for c in sorted(cids):
                ca = _canon(c)
                if ca not in by_ca or c == ca:
                    by_ca[ca] = c
            return sorted(by_ca.values())

        axis_member_cards: set[int] = set()
        axis_canon_cards: set[int] = set()
        playable_component_sets: list[frozenset[str]] = []

        for comp in components:
            dedup_comp = _dedup_by_alias(comp)
            core = _select_component_core(dedup_comp, strong_adj, self.store, max_members=16)
            sub_edges = [
                edge_info[(min(core[i], core[j]), max(core[i], core[j]))]
                for i in range(len(core))
                for j in range(i + 1, len(core))
                if (min(core[i], core[j]), max(core[i], core[j])) in edge_info
            ]
            avg_sc = (sum(x[0] for x in sub_edges) / len(sub_edges)) if sub_edges else 0.55
            merged_reasons = tuple(sorted({r for x in sub_edges for r in x[1]}))
            has_main_effect = any(
                self.store.get(c) is not None and not self.store.get(c).is_extra and not self.store.get(c).is_normal
                for c in core
            )
            has_explicit_pair = "explicit_name_ref" in merged_reasons
            is_playable = has_main_effect or has_explicit_pair
            bonus = min(0.18, 0.04 * max(0, len(core) - 2)) if is_playable else -0.15
            comp_score = max(0.05, min(1.0, avg_sc + bonus))

            mset = frozenset(f"card:{c}" for c in core)
            if mset not in seen_member_sets:
                seen_member_sets.add(mset)
                low_freq_any = any(
                    (self.cooccurrence_prior.pair_count(core[i], core[j]) <= 1 if self.cooccurrence_prior else True)
                    for i in range(len(core))
                    for j in range(i + 1, len(core))
                    if (min(core[i], core[j]), max(core[i], core[j])) in edge_info
                )
                cand = self._build_cand(
                    member_cids=core,
                    deck_card_counts=deck_card_counts,
                    reasons=merged_reasons,
                    score_prior=comp_score,
                    source_channel="multi_card_axis_graph",
                    is_low_freq=low_freq_any,
                )
                main_pool.append(cand)
                if is_playable:
                    axis_member_cards.update(comp)
                    axis_canon_cards.update(_canon(c) for c in comp)
                    if len(core) >= 3:
                        playable_component_sets.append(mset)

            # If the component bridges genuinely distinct sub-archetypes (<=78% overlap), also emit sub-axes (>=3 cards)
            field_buckets: dict[str, list[int]] = defaultdict(list)
            for c in dedup_comp:
                f = self.store.get(c)
                if f:
                    for af in f.archetype_fields:
                        field_buckets[af].append(c)
            if len(field_buckets) >= 2:
                for af, fcards in sorted(field_buckets.items()):
                    uniq_fc = sorted(set(fcards))
                    if 3 <= len(uniq_fc) < len(dedup_comp):
                        sub_core = _select_component_core(uniq_fc, strong_adj, self.store, max_members=16)
                        if len(sub_core) / max(1, len(core)) > 0.78:
                            continue
                        sub_mset = frozenset(f"card:{c}" for c in sub_core)
                        if sub_mset not in seen_member_sets:
                            seen_member_sets.add(sub_mset)
                            sub_cand = self._build_cand(
                                member_cids=sub_core,
                                deck_card_counts=deck_card_counts,
                                reasons=(f"sub_axis_field:{af}", "shared_archetype_field"),
                                score_prior=max(0.55, comp_score - 0.05),
                                source_channel="archetype_sub_axis",
                                is_low_freq=True,
                            )
                            main_pool.append(sub_cand)

        # 2. Retain non-redundant 2-card pairs + low-freq 20% exploration pairs
        for (a, b), (static_score, reasons) in sorted(edge_info.items(), key=lambda kv: (-kv[1][0], kv[0])):
            if _canon(a) == _canon(b):
                continue
            mset = frozenset((f"card:{a}", f"card:{b}"))
            if mset in seen_member_sets:
                continue
            pair_cooccur = self.cooccurrence_prior.pair_count(a, b) if self.cooccurrence_prior else 0
            pmi = self.cooccurrence_prior.smoothed_pmi(a, b) if self.cooccurrence_prior else 0.0
            is_low_freq = (pair_cooccur <= 1)
            pmi_bonus = max(-0.05, min(0.15, pmi * 0.02))
            cand = self._build_cand(
                member_cids=[a, b],
                deck_card_counts=deck_card_counts,
                reasons=reasons,
                score_prior=min(0.95, static_score + pmi_bonus),
                source_channel="static_predicate_index",
                is_low_freq=is_low_freq,
            )
            seen_member_sets.add(mset)
            if is_low_freq and static_score >= 0.30:
                exploration_pool.append(cand)
            is_redundant_subpair = any(mset < pset for pset in playable_component_sets)
            if not is_redundant_subpair:
                main_pool.append(cand)

        # Channel 3: mechanism evidence library (only when use_cache=True)
        cache_hits = []
        if use_cache and self.mechanism_lib is not None:
            deck_ref_set = {f"card:{c}" for c in cards_in_deck}
            for key, entry in self.mechanism_lib.entries.items():
                mem = tuple(entry.get("members") or ())
                mset = frozenset(mem)
                if mem and set(mem) <= deck_ref_set and mset not in seen_member_sets:
                    seen_member_sets.add(mset)
                    func = entry.get("derived_function", FUNCTION_VOCAB[0])
                    cache_hits.append(NaturalCandidate(
                        candidate_id="cand:" + canonical_digest({"members": mem, "func": func})[:20],
                        derived_function=func,
                        members=mem,
                        unit_required={m: 1 for m in mem},
                        unit_allocated={m: 1 for m in mem},
                        evidence_refs=(f"mechanism_lib:{key[:16]}",),
                        source_channel="mechanism_evidence_library",
                        score_prior=0.95,
                        is_exploration_quota=False,
                        is_low_freq_or_zero_cooccur=False,
                    ))

        # Assemble top_k with explicit 20% reserved quota for low-freq / zero-cooccur static candidates
        explore_slots = max(1, round(top_k * self.exploration_quota_ratio)) if top_k >= 5 else 0
        exploration_pool.sort(key=lambda c: (-c.score_prior, -len(c.members), c.candidate_id))
        main_pool.sort(key=lambda c: (-len(c.members) if len(c.members) >= 3 else 0, -c.score_prior, c.candidate_id))
        cache_hits.sort(key=lambda c: (-c.score_prior, c.candidate_id))

        selected: list[NaturalCandidate] = []
        selected_ids = set()

        for c in exploration_pool:
            if len(selected) >= explore_slots:
                break
            tagged = NaturalCandidate(
                candidate_id=c.candidate_id,
                derived_function=c.derived_function,
                members=c.members,
                unit_required=c.unit_required,
                unit_allocated=c.unit_allocated,
                evidence_refs=c.evidence_refs,
                source_channel=c.source_channel,
                score_prior=c.score_prior,
                is_exploration_quota=True,
                is_low_freq_or_zero_cooccur=c.is_low_freq_or_zero_cooccur,
            )
            selected.append(tagged)
            selected_ids.add(tagged.candidate_id)

        for c in cache_hits + main_pool:
            if len(selected) >= top_k:
                ledger.heuristic_pruned.append({"candidate_id": c.candidate_id, "reason": "top_k_beam_limit"})
                continue
            if c.candidate_id not in selected_ids:
                selected.append(c)
                selected_ids.add(c.candidate_id)

        selected.sort(key=lambda c: (-c.score_prior, c.candidate_id))

        # Summarize standalone generics / unlinked techs outside playable axes (deduplicated by canonical alias)
        standalone_by_canon: dict[int, dict[str, Any]] = {}
        for cid in cards_in_deck:
            ca = _canon(cid)
            if cid in axis_member_cards or ca in axis_canon_cards:
                continue
            f = self.store.get(cid)
            if f is None:
                continue
            role = f.generic_role or ("unlinked_filler" if f.is_normal else "standalone_tech")
            copies = deck_card_counts.get(cid, 1)
            if ca in standalone_by_canon:
                standalone_by_canon[ca]["copies"] += copies
            else:
                base_f = self.store.get(ca) if ca != cid else f
                disp_f = base_f or f
                best_role = disp_f.generic_role or role
                standalone_by_canon[ca] = {
                    "card_ref": f"card:{cid}",
                    "card_id": cid,
                    "name": disp_f.name,
                    "role": best_role,
                    "copies": copies,
                }
        standalone_generics = list(standalone_by_canon.values())

        return {
            "candidates": selected,
            "standalone_generics": standalone_generics,
            "exploration_quota_target": explore_slots,
            "exploration_quota_filled": sum(1 for c in selected if c.is_exploration_quota),
            "pruning_ledger": ledger.to_dict(),
            "use_cache": use_cache,
        }


def b_idx_start(search_pool: list[int], a: int, i: int) -> Optional[int]:
    return None if a in search_pool else 0
