"""Inductive v1.3.2 graph encoder & Plan A / B / C models (Section 5.1 & 1.2).

Zero card-ID identity embeddings; zero gold-label nodes or prompt leakage.
"""
from dataclasses import asdict, dataclass
import math
from typing import Any, Optional

import torch
from torch import nn

from .contracts import FUNCTION_VOCAB, RELATION_TYPES, TASK_MODES
from .facts_and_index import CardFactStore, PredicateInvertedIndex
from .hard_rules import check_deck_compatibility, check_state_readiness, check_unit_completeness
from .input_isolation import project_natural_input

# Node feature layout (purely inductive physical, semantic role, 5-quantity & state features):
# [0..5]: card_type flags (monster, spell, trap, extra, tuner, normal)
# [6..9]: normalized stats (level/12, atk/5000, def/5000, link_rating/6)
# [10..17]: Chinese effect-block semantic role flags:
#   (search, recover, special_summon, send_grave, fusion_or_ritual, synchro_xyz_link, negate_disrupt, standalone_generic)
# [18..27]: 5 independent quantities + known masks:
#   (unit_required, unit_allocated, deck_inventory, state_accessible, reserved_resources) x (val_log1p, is_known)
# [28..31]: state flags (is_face_down, target_negated, opt_used, lock_active)
NODE_FEATURE_DIM = 32
CAND_FEATURE_DIM = len(FUNCTION_VOCAB) + 18  # function + prior/rank/quantities + multi-card axis & generic composition
REL_FEATURE_DIM = len(RELATION_TYPES) + 2   # relation type + static_score + reason_norm


def _safe_log1p(v: float) -> float:
    return math.log1p(max(0.0, float(v)))


def build_v132_graph_tensors(
    sample: dict[str, Any],
    store: CardFactStore,
    predicate_index: PredicateInvertedIndex,
    *,
    device: str = "cpu",
) -> dict[str, Any]:
    """Build pure inductive graph tensors strictly via whitelist projection (never reads `supervision`)."""
    proj = project_natural_input(sample)
    query = proj["query"]
    q_raw = query.get("quantities") or {}
    unit_req = q_raw.get("unit_required") or {}
    unit_alloc = q_raw.get("unit_allocated") or {}
    deck_inv = q_raw.get("deck_inventory")
    state_acc = q_raw.get("state_accessible")
    reserved = q_raw.get("reserved_resources")

    deck = query.get("deck") or {}
    main_cards = list(deck.get("main") or ())
    extra_cards = list(deck.get("extra") or ())
    all_deck_cards = sorted(set(main_cards + extra_cards))

    # Collect cards from deck_inventory if deck lists aren't directly embedded
    if not all_deck_cards and isinstance(deck_inv, dict):
        all_deck_cards = sorted(
            int(k.split(":")[1]) for k in deck_inv if k.startswith("card:") and k.split(":")[1].isdigit()
        )

    cands = list(proj.get("natural_candidates") or ())
    for c in cands:
        for m in c.get("members", ()):
            if m.startswith("card:") and m[5:].isdigit():
                cid = int(m[5:])
                if cid not in all_deck_cards:
                    all_deck_cards.append(cid)
    all_deck_cards = sorted(set(all_deck_cards))
    if not all_deck_cards:
        # Ensure non-empty graph with a single unknown sentinel
        all_deck_cards = [0]

    state_flags = (query.get("state") or {}) if isinstance(query.get("state"), dict) else {}
    node_idx = {f"card:{cid}": i for i, cid in enumerate(all_deck_cards)}

    node_rows = []
    for cid in all_deck_cards:
        ref = f"card:{cid}"
        f = store.get(cid)
        row = [0.0] * NODE_FEATURE_DIM
        if f is not None:
            row[0] = float(f.is_monster)
            row[1] = float(f.is_spell)
            row[2] = float(f.is_trap)
            row[3] = float(f.is_extra)
            row[4] = float(f.is_tuner)
            row[5] = float(f.is_normal)
            row[6] = min(1.5, f.printed_level / 12.0)
            row[7] = max(-0.2, min(2.0, f.atk / 5000.0))
            row[8] = max(-0.2, min(2.0, f.defense / 5000.0))
            row[9] = min(1.5, f.link_rating / 6.0)
            roles = set(f.semantic_roles)
            row[10] = float("search" in roles)
            row[11] = float("recover" in roles)
            row[12] = float("special_summon" in roles)
            row[13] = float("send_grave" in roles or "cost_send_grave" in roles)
            row[14] = float(bool(roles & {"fusion", "ritual"}))
            row[15] = float(bool(roles & {"synchro", "xyz", "link"}))
            row[16] = float("negate_disrupt" in roles)
            row[17] = float("standalone_generic" in roles)

        # 5 independent quantities + explicit known masks
        q_pairs = [
            (unit_req.get(ref), ref in unit_req),
            (unit_alloc.get(ref), ref in unit_alloc),
            (None if deck_inv is None else deck_inv.get(ref, 0), deck_inv is not None),
            (None if state_acc is None else state_acc.get(ref, 0), state_acc is not None),
            (None if reserved is None else reserved.get(ref, 0), reserved is not None),
        ]
        for q_i, (val, known) in enumerate(q_pairs):
            row[18 + 2 * q_i] = _safe_log1p(val) if (known and val is not None) else 0.0
            row[18 + 2 * q_i + 1] = 1.0 if known else 0.0

        row[28] = float(bool(state_flags.get("is_face_down")))
        row[29] = float(bool(state_flags.get("target_negated")))
        row[30] = float(bool(state_flags.get("opt_already_used")))
        row[31] = float(bool(state_flags.get("active_player_lock_conflict")))
        node_rows.append(row)

    # Pairwise static edges among observed cards
    edge_src, edge_dst, edge_feat = [], [], []
    for i, a in enumerate(all_deck_cards):
        for j, b in enumerate(all_deck_cards):
            if i >= j or a == 0 or b == 0:
                continue
            sc, reasons = predicate_index.static_link_score(a, b)
            if sc <= 0.0:
                continue
            feat = [0.0] * REL_FEATURE_DIM
            if "grave_supply_to_consumer" in reasons or "search_to_target" in reasons or "ritual_supply_link" in reasons:
                feat[0] = 1.0
            if "extension_chain_connectors" in reasons or "explicit_name_ref" in reasons:
                feat[1] = 1.0
            if "shared_archetype_field" in reasons:
                feat[4] = 1.0
            feat[-2] = sc
            feat[-1] = float(len(reasons)) / 4.0
            edge_src.extend([i, j])
            edge_dst.extend([j, i])
            edge_feat.extend([feat, feat])

    # Natural candidate virtual hyperedge / set nodes (NO gold nodes)
    cand_rows = []
    cand_member_indices = []
    cand_ids = []
    cand_members = []
    max_prior = max((float(c.get("score_prior", 0.0)) for c in cands), default=0.0)
    sorted_priors = sorted((float(c.get("score_prior", 0.0)) for c in cands), reverse=True)
    for c in cands:
        crow = [0.0] * CAND_FEATURE_DIM
        fn = c.get("derived_function")
        if fn in FUNCTION_VOCAB:
            crow[FUNCTION_VOCAB.index(fn)] = 1.0
        base = len(FUNCTION_VOCAB)
        mems = [node_idx[m] for m in c.get("members", ()) if m in node_idx]
        req_map = c.get("unit_required") or {}
        alloc_map = c.get("unit_allocated") or {}
        req_tot = sum(req_map.values())
        alloc_tot = sum(alloc_map.values())
        gap = max(0, req_tot - alloc_tot)
        prior_val = float(c.get("score_prior", 0.0))
        prior_rank = sorted_priors.index(prior_val) if prior_val in sorted_priors else len(cands)
        mem_cids = [int(m.split(":")[1]) for m in c.get("members", ()) if m.startswith("card:") and m.split(":")[1].isdigit()]
        if isinstance(deck_inv, dict) and c.get("members"):
            min_inv = min(float(deck_inv.get(m, 0)) for m in c.get("members", ()))
        else:
            min_inv = 0.0
        n_mem_cids = len(mem_cids)
        max_anchor_scores = []
        explicit_members = 0
        archetype_members = 0
        for pi in range(n_mem_cids):
            best_sc = 0.0
            has_exp = False
            has_arch = False
            for pj in range(n_mem_cids):
                if pi == pj:
                    continue
                sc_ij, rs_ij = predicate_index.static_link_score(mem_cids[pi], mem_cids[pj])
                if sc_ij > best_sc:
                    best_sc = sc_ij
                if "explicit_name_ref" in rs_ij:
                    has_exp = True
                if "shared_archetype_field" in rs_ij or "ritual_supply_link" in rs_ij:
                    has_arch = True
            max_anchor_scores.append(best_sc)
            if has_exp:
                explicit_members += 1
            if has_arch:
                archetype_members += 1
        avg_static_link = (sum(max_anchor_scores) / len(max_anchor_scores)) if max_anchor_scores else 0.0
        n_mem_facts = max(1, n_mem_cids)
        mem_facts = [store.get(mc) for mc in mem_cids if store.get(mc) is not None]
        main_eff_cnt = sum(1 for mf in mem_facts if not mf.is_extra and not mf.is_normal)
        all_extra_flag = float(bool(mem_facts) and all(mf.is_extra for mf in mem_facts))
        generic_cnt = sum(1 for mf in mem_facts if mf.generic_role is not None)

        crow[base + 0] = prior_val
        crow[base + 1] = float(bool(c.get("is_exploration_quota", False)))
        crow[base + 2] = float(bool(c.get("is_low_freq_or_zero_cooccur", False)))
        crow[base + 3] = _safe_log1p(len(mems))
        crow[base + 4] = _safe_log1p(req_tot)
        crow[base + 5] = _safe_log1p(alloc_tot)
        crow[base + 6] = _safe_log1p(gap)
        crow[base + 7] = float(gap == 0 and req_tot > 0)
        crow[base + 8] = prior_val - max_prior
        crow[base + 9] = 1.0 / (1.0 + float(prior_rank))
        crow[base + 10] = min(1.0, min_inv / 3.0)
        crow[base + 11] = float(avg_static_link)
        crow[base + 12] = float(len(mems) >= 3)
        crow[base + 13] = float(main_eff_cnt) / float(n_mem_facts)
        crow[base + 14] = all_extra_flag
        crow[base + 15] = float(explicit_members) / float(n_mem_facts)
        crow[base + 16] = float(archetype_members) / float(n_mem_facts)
        crow[base + 17] = float(generic_cnt) / float(n_mem_facts)
        cand_rows.append(crow)
        cand_member_indices.append(mems)
        cand_ids.append(c["candidate_id"])
        cand_members.append(list(c.get("members") or ()))

    mode_idx = TASK_MODES.index(query["task_mode"])
    mode_oh = [1.0 if i == mode_idx else 0.0 for i in range(len(TASK_MODES))]

    return {
        "node_x": torch.tensor(node_rows, dtype=torch.float32, device=device),
        "edge_index": (
            torch.tensor([edge_src, edge_dst], dtype=torch.long, device=device)
            if edge_src
            else torch.empty((2, 0), dtype=torch.long, device=device)
        ),
        "edge_attr": (
            torch.tensor(edge_feat, dtype=torch.float32, device=device)
            if edge_feat
            else torch.empty((0, REL_FEATURE_DIM), dtype=torch.float32, device=device)
        ),
        "cand_x": (
            torch.tensor(cand_rows, dtype=torch.float32, device=device)
            if cand_rows
            else torch.empty((0, CAND_FEATURE_DIM), dtype=torch.float32, device=device)
        ),
        "cand_member_indices": cand_member_indices,
        "cand_ids": cand_ids,
        "cand_members": cand_members,
        "node_idx": node_idx,
        "mode_vec": torch.tensor(mode_oh, dtype=torch.float32, device=device),
        "projected_query": query,
    }


class RuleHeuristicScorer:
    """Plan A (mandatory non-learning baseline): deterministic rules + static predicates + weak prior."""

    model_name = "plan_a_rule_heuristic"
    parameter_count = 0

    def __init__(self, store: CardFactStore, predicate_index: PredicateInvertedIndex):
        self.store = store
        self.predicate_index = predicate_index

    def score_sample(self, sample: dict[str, Any]) -> dict[str, Any]:
        proj = project_natural_input(sample)
        query = proj["query"]
        q_raw = query.get("quantities") or {}
        cands = list(proj.get("natural_candidates") or ())
        state_flags = query.get("state") if isinstance(query.get("state"), dict) else {}
        banlist_section = (proj.get("versions") or {}).get("banlist") or query.get("environment_ref")
        env_dict = query.get("environment") if isinstance(query.get("environment"), dict) else {}
        raw_custom_limits = env_dict.get("banlist_limits")
        banlist_limits = (
            {int(k): int(v) for k, v in raw_custom_limits.items()}
            if isinstance(raw_custom_limits, dict)
            else None
        )

        from .contracts import QuantityState
        q_base = QuantityState.from_dict(q_raw)

        # In unit_evaluation mode, evaluate the requested_unit directly via deterministic hard rules
        if query["task_mode"] == "unit_evaluation" and query.get("requested_unit"):
            req_u = query["requested_unit"]
            members = tuple(req_u.get("members") or ())
            comp = check_unit_completeness(q_base, members)
            compat = check_deck_compatibility(
                quantities=q_base,
                unit_members=members,
                store=self.store,
                scope=query["scope"],
                unit_locks=tuple(state_flags.get("unit_locks") or ()),
                deck_locks=tuple(state_flags.get("deck_locks") or ()),
                extra_slots_needed=int(state_flags.get("extra_slots_needed", 0)),
                extra_slots_available=state_flags.get("extra_slots_available"),
                banlist_section=banlist_section,
                banlist_limits=banlist_limits,
            )
            ready = check_state_readiness(quantities=q_base, state_flags=state_flags)
            statuses = (comp.status, compat.status, ready.status)
            if "infeasible" in statuses:
                prob, score = 0.0, -10.0
            elif "unknown" in statuses:
                prob, score = 0.45, 0.0
            else:
                prob, score = 0.90, 0.90
            return {
                "model": self.model_name,
                "candidates": [{
                    "candidate_id": req_u.get("unit_id", "requested_unit"),
                    "members": list(members),
                    "derived_function": query.get("goal") or "unit_evaluation",
                    "score": score,
                    "probability": prob,
                    "completeness": comp.to_dict(),
                    "compatibility": compat.to_dict(),
                    "state_readiness": ready.to_dict(),
                    "is_exploration_quota": False,
                }],
            }

        scored_cands = []
        for c in cands:
            members = tuple(c.get("members") or ())
            cq = QuantityState(
                unit_required=dict(c.get("unit_required") or q_base.unit_required),
                unit_allocated=dict(c.get("unit_allocated") or q_base.unit_allocated),
                deck_inventory=q_base.deck_inventory,
                state_accessible=q_base.state_accessible,
                reserved_resources=q_base.reserved_resources,
            )
            comp = check_unit_completeness(cq, members)
            compat = check_deck_compatibility(
                quantities=cq,
                unit_members=members,
                store=self.store,
                scope=query["scope"],
                banlist_section=banlist_section,
                banlist_limits=banlist_limits,
            )
            ready = check_state_readiness(quantities=cq, state_flags=state_flags)

            rule_bad = (comp.status == "infeasible" or compat.status == "infeasible" or ready.status == "infeasible")
            if rule_bad:
                score = -10.0
                prob = 0.0
            else:
                score = float(c.get("score_prior", 0.0))
                # Static predicate score >= 0.45 maps cleanly above 0.5 emission threshold
                prob = round(1.0 / (1.0 + math.exp(-max(-10.0, min(10.0, (score - 0.35) * 6.0)))), 4)
            scored_cands.append({
                "candidate_id": c["candidate_id"],
                "members": list(members),
                "derived_function": c.get("derived_function"),
                "score": round(score, 4),
                "probability": prob,
                "completeness": comp.to_dict(),
                "compatibility": compat.to_dict(),
                "state_readiness": ready.to_dict(),
                "is_exploration_quota": bool(c.get("is_exploration_quota", False)),
            })
        scored_cands.sort(key=lambda x: (-x["score"], x["candidate_id"]))
        return {
            "model": self.model_name,
            "candidates": scored_cands,
        }


@dataclass(frozen=True)
class ModelArchConfig:
    arch: str = "plan_c_residual_inductive"
    hidden_dim: int = 96
    num_layers: int = 3
    dropout: float = 0.1
    seed: int = 20261124

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FixedTwoHopGNN(nn.Module):
    """Plan B (mandatory): leakage-fixed 2-hop inductive GNN with 5-quantity & state encoding."""

    def __init__(self, hidden_dim: int = 64, dropout: float = 0.1, seed: int = 20261124):
        super().__init__()
        self.arch = "plan_b_fixed_2hop"
        self.hidden_dim = hidden_dim
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(seed)
            self.node_enc = nn.Sequential(nn.Linear(NODE_FEATURE_DIM, hidden_dim), nn.SiLU())
            self.rel_enc = nn.Sequential(nn.Linear(REL_FEATURE_DIM, hidden_dim), nn.SiLU())
            self.cand_enc = nn.Sequential(nn.Linear(CAND_FEATURE_DIM, hidden_dim), nn.SiLU())
            self.msg_layers = nn.ModuleList(
                nn.Sequential(nn.Linear(3 * hidden_dim, hidden_dim), nn.SiLU()) for _ in range(2)
            )
            self.upd_layers = nn.ModuleList(
                nn.Sequential(nn.Linear(3 * hidden_dim, hidden_dim), nn.SiLU(), nn.LayerNorm(hidden_dim))
                for _ in range(2)
            )
            self.drop = nn.Dropout(dropout)
            self.relation_head = nn.Linear(3 * hidden_dim, len(RELATION_TYPES))
            self.candidate_head = nn.Linear(3 * hidden_dim, 1)
            self.member_head = nn.Linear(2 * hidden_dim, 1)
            self.reject_head = nn.Linear(2 * hidden_dim, 1)

    def encode_graph(self, g: dict[str, torch.Tensor]) -> dict[str, torch.Tensor]:
        h = self.node_enc(g["node_x"])
        edge_index = g["edge_index"]
        if edge_index.numel() > 0:
            r_emb = self.rel_enc(g["edge_attr"])
            src, dst = edge_index[0], edge_index[1]
            for msg_fn, upd_fn in zip(self.msg_layers, self.upd_layers):
                m = msg_fn(torch.cat((h[src], h[dst], r_emb), dim=-1))
                agg_in = torch.zeros_like(h)
                agg_out = torch.zeros_like(h)
                deg_in = h.new_zeros((h.size(0), 1))
                deg_out = h.new_zeros((h.size(0), 1))
                agg_in.index_add_(0, dst, m)
                agg_out.index_add_(0, src, m)
                ones = h.new_ones((src.size(0), 1))
                deg_in.index_add_(0, dst, ones)
                deg_out.index_add_(0, src, ones)
                h = upd_fn(torch.cat((h, agg_in / deg_in.clamp_min(1.0), agg_out / deg_out.clamp_min(1.0)), dim=-1))
        pooled = h.mean(dim=0, keepdim=True)
        return {"node_h": h, "global_h": pooled.squeeze(0)}

    def forward_sample(self, g: dict[str, Any]) -> dict[str, torch.Tensor]:
        enc = self.encode_graph(g)
        node_h, global_h = enc["node_h"], enc["global_h"]
        cand_x = g["cand_x"]
        if cand_x.size(0) == 0:
            empty = node_h.new_zeros((0,))
            return {"cand_logits": empty, "cand_reject_logits": empty, "node_h": node_h, "global_h": global_h}
        c_emb = self.cand_enc(cand_x)
        pooled_members = []
        for idxs in g["cand_member_indices"]:
            if idxs:
                m_t = node_h[idxs]
                pooled_members.append(0.5 * m_t.mean(dim=0) + 0.5 * m_t.max(dim=0).values)
            else:
                pooled_members.append(global_h)
        m_emb = torch.stack(pooled_members, dim=0)
        g_rep = global_h.unsqueeze(0).expand(cand_x.size(0), -1)
        joint = self.drop(torch.cat((c_emb, m_emb, g_rep), dim=-1))
        return {
            "cand_logits": self.candidate_head(joint).squeeze(-1),
            "cand_reject_logits": self.reject_head(torch.cat((c_emb, m_emb), dim=-1)).squeeze(-1),
            "node_h": node_h,
            "global_h": global_h,
        }

    def score_pair_relations(self, node_h: torch.Tensor, pairs: list[tuple[int, int]]) -> torch.Tensor:
        if not pairs:
            return node_h.new_zeros((0, len(RELATION_TYPES)))
        rows = [torch.cat((node_h[i], node_h[j], (node_h[i] - node_h[j]).abs()), dim=-1) for i, j in pairs]
        return self.relation_head(self.drop(torch.stack(rows, dim=0)))


class ResidualInductiveGraphEncoder(nn.Module):
    """Plan C (lightweight alternative): 64-128d, 3-4 layer residual inductive encoder + natural hyperedge nodes."""

    def __init__(self, config: ModelArchConfig = ModelArchConfig()):
        super().__init__()
        self.config = config
        self.arch = config.arch
        d = config.hidden_dim
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(config.seed)
            self.node_in = nn.Sequential(nn.Linear(NODE_FEATURE_DIM, d), nn.SiLU(), nn.LayerNorm(d))
            self.rel_in = nn.Sequential(nn.Linear(REL_FEATURE_DIM, d), nn.SiLU())
            self.cand_in = nn.Sequential(nn.Linear(CAND_FEATURE_DIM, d), nn.SiLU(), nn.LayerNorm(d))
            self.msg_blocks = nn.ModuleList(
                nn.Sequential(nn.Linear(3 * d, d), nn.SiLU(), nn.Linear(d, d))
                for _ in range(config.num_layers)
            )
            self.upd_norms = nn.ModuleList(nn.LayerNorm(d) for _ in range(config.num_layers))
            # Hyperedge attention / set aggregation from candidate members -> candidate virtual node
            self.member_to_cand = nn.Sequential(nn.Linear(2 * d, d), nn.SiLU())
            self.cand_to_member = nn.Sequential(nn.Linear(2 * d, d), nn.SiLU())
            self.drop = nn.Dropout(config.dropout)
            self.relation_head = nn.Sequential(
                nn.Linear(3 * d, d), nn.SiLU(), nn.Dropout(config.dropout), nn.Linear(d, len(RELATION_TYPES))
            )
            self.candidate_head = nn.Sequential(
                nn.Linear(3 * d, d), nn.SiLU(), nn.Dropout(config.dropout), nn.Linear(d, 1)
            )
            self.member_head = nn.Sequential(
                nn.Linear(2 * d, d // 2), nn.SiLU(), nn.Linear(d // 2, 1)
            )
            self.reject_head = nn.Sequential(
                nn.Linear(2 * d, d // 2), nn.SiLU(), nn.Linear(d // 2, 1)
            )

    def encode_graph(self, g: dict[str, Any]) -> dict[str, torch.Tensor]:
        h = self.node_in(g["node_x"])
        edge_index = g["edge_index"]
        r_emb = self.rel_in(g["edge_attr"]) if edge_index.numel() > 0 else None

        for msg_fn, norm in zip(self.msg_blocks, self.upd_norms):
            if edge_index.numel() > 0:
                src, dst = edge_index[0], edge_index[1]
                m = msg_fn(torch.cat((h[src], h[dst], r_emb), dim=-1))
                agg = torch.zeros_like(h)
                deg = h.new_zeros((h.size(0), 1))
                agg.index_add_(0, dst, m)
                deg.index_add_(0, dst, h.new_ones((src.size(0), 1)))
                h = norm(h + self.drop(agg / deg.clamp_min(1.0)))
            else:
                h = norm(h)
        global_h = h.mean(dim=0)
        return {"node_h": h, "global_h": global_h}

    def forward_sample(self, g: dict[str, Any]) -> dict[str, torch.Tensor]:
        enc = self.encode_graph(g)
        node_h, global_h = enc["node_h"], enc["global_h"]
        cand_x = g["cand_x"]
        if cand_x.size(0) == 0:
            empty = node_h.new_zeros((0,))
            return {"cand_logits": empty, "cand_reject_logits": empty, "node_h": node_h, "global_h": global_h}

        c_base = self.cand_in(cand_x)
        # Joint multi-member hyperedge aggregation over natural candidates (no gold nodes)
        m_aggs = []
        for i, idxs in enumerate(g["cand_member_indices"]):
            if idxs:
                m_t = node_h[idxs]
                m_pool = 0.5 * m_t.mean(dim=0) + 0.5 * m_t.max(dim=0).values
                m_aggs.append(self.member_to_cand(torch.cat((c_base[i], m_pool), dim=-1)))
            else:
                m_aggs.append(self.member_to_cand(torch.cat((c_base[i], global_h), dim=-1)))
        c_hyper = torch.stack(m_aggs, dim=0) + c_base

        g_rep = global_h.unsqueeze(0).expand(cand_x.size(0), -1)
        joint = torch.cat((c_hyper, c_base, g_rep), dim=-1)
        return {
            "cand_logits": self.candidate_head(joint).squeeze(-1),
            "cand_reject_logits": self.reject_head(torch.cat((c_hyper, g_rep), dim=-1)).squeeze(-1),
            "node_h": node_h,
            "global_h": global_h,
            "cand_hyper": c_hyper,
        }

    def score_pair_relations(self, node_h: torch.Tensor, pairs: list[tuple[int, int]]) -> torch.Tensor:
        if not pairs:
            return node_h.new_zeros((0, len(RELATION_TYPES)))
        rows = [torch.cat((node_h[i], node_h[j], (node_h[i] - node_h[j]).abs()), dim=-1) for i, j in pairs]
        return self.relation_head(torch.stack(rows, dim=0))
