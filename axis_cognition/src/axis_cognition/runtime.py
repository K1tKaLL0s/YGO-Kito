"""Reusable calibrated Plan C inference runtime & Shadow Mode helpers (v1.3.2)."""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any, Optional

from .contracts import SCHEMA_VERSION, AxisContractError, QuantityState, TriStateEvidence, VersionManifest, canonical_digest
from .facts_and_index import (
    IGNORE_BANLIST,
    CardFactStore,
    CooccurrencePriorIndex,
    MechanismEvidenceLibrary,
    PredicateInvertedIndex,
    _normalize_banlist_section,
)
from .hard_rules import check_deck_compatibility, check_state_readiness, check_unit_completeness
from .mechanism_enrichment import build_cross_effect_links, extract_summon_procedures, stratify_mechanism_package
from .pool_screening import screen_candidates_for_pool as _screen_pool_fn
from .pool_screening import supplement_candidates_for_gaps as _supplement_pool_fn
from .proposals import ONLINE_REGULAR_BUDGET, NaturalCandidateProposer


def sha256_file(path: Path) -> str:
    """Return lowercase SHA-256 hex digest of a file using chunked streaming."""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _sigmoid(x: float) -> float:
    x_clamped = max(-30.0, min(30.0, float(x)))
    return 1.0 / (1.0 + math.exp(-x_clamped))


def suppress_redundant_subsets(emitted_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter out strict 2-card / near-duplicate subsets already covered by a larger emitted axis."""
    if len(emitted_items) <= 1:
        return list(emitted_items)
    kept: list[dict[str, Any]] = []
    mem_sets = [frozenset(ci.get("members") or ()) for ci in emitted_items]
    for i, ci in enumerate(emitted_items):
        mi = mem_sets[i]
        superseded = False
        for j, mj in enumerate(mem_sets):
            if i == j or len(mj) <= len(mi):
                continue
            if mi < mj and (len(mi) == 2 or (len(mi) / max(1, len(mj))) >= 0.78):
                superseded = True
                break
        if not superseded:
            kept.append(ci)
    return kept


def detect_banlist_section(
    deck_counts: dict[int, int],
    store: CardFactStore,
    sections: tuple[str, ...] = ("2026.10", "2026.7"),
) -> str:
    """Select the first banlist section satisfied by all cards in `deck_counts`, else fallback to `sections[0]`."""
    for sec in sections:
        alias_cnt: Counter[int] = Counter()
        ok = True
        for raw_cid, count in deck_counts.items():
            cid = int(raw_cid)
            n = int(count)
            if n <= 0:
                continue
            f = store.get(cid)
            if f is None or not (f.ot & 1) or (f.card_type & 0x4000):
                ok = False
                break
            alias_cnt[f.alias or cid] += n
        if ok and all(cnt <= store.limit_for(aid, sec) for aid, cnt in alias_cnt.items()):
            return sec
    return sections[0]


def resolve_banlist_context(
    deck_counts: dict[int, int],
    store: CardFactStore,
    *,
    banlist_section: Optional[str] = None,
    default_banlist_section: Optional[str] = None,
    banlist_limits: Optional[dict[int, int]] = None,
) -> tuple[str, str, Optional[str], Optional[dict[int, int]]]:
    """Resolve banlist enforcement: ignore by default unless downstream requests a section or custom limits.

    Returns `(banlist_mode, internal_section, public_section, normalized_limits)`.
    """
    if banlist_limits is not None:
        norm_limits = {int(k): int(v) for k, v in banlist_limits.items()}
        raw_sec = banlist_section if banlist_section is not None else default_banlist_section
        if raw_sec is not None and str(raw_sec).strip().lower() not in ("ignore", "none", "off"):
            eff_sec = _normalize_banlist_section(str(raw_sec))
        else:
            eff_sec = "custom"
        return "custom", eff_sec, eff_sec, norm_limits

    req = banlist_section if banlist_section is not None else default_banlist_section
    if req is None or str(req).strip().lower() in ("ignore", "none", "off"):
        return "ignored", IGNORE_BANLIST, None, None
    if str(req).strip().lower() == "auto":
        sec = detect_banlist_section(deck_counts, store)
        return "enforced", sec, sec, None
    sec = _normalize_banlist_section(str(req))
    return "enforced", sec, sec, None


def build_natural_inference_sample(
    *,
    deck_counts: dict[int, int],
    proposer_result: dict[str, Any],
    store: CardFactStore,
    scope: str = "deck_only",
    goal: Optional[str] = None,
    banlist_section: Optional[str] = None,
    banlist_limits: Optional[dict[int, int]] = None,
    quantities: Optional[QuantityState] = None,
    state_flags: Optional[dict[str, Any]] = None,
    sample_id: str = "runtime_query",
    as_of: str = "2026-11-01",
    scripts_sha256: str = "b83db1c",
) -> dict[str, Any]:
    """Construct a schema-compliant natural inference sample with zero supervision fields."""
    ban_mode, internal_sec, _, norm_limits = resolve_banlist_context(
        deck_counts,
        store,
        banlist_section=banlist_section,
        banlist_limits=banlist_limits,
    )
    mode = "goal_search" if goal else "open_discovery"
    q_base = quantities or QuantityState(deck_inventory={f"card:{int(k)}": int(v) for k, v in deck_counts.items()})
    q_dict = q_base.to_dict()
    # Input isolation (Section 3.1): open_discovery & goal_search never carry gold unit_required/unit_allocated.
    q_dict["unit_required"] = {}
    q_dict["unit_allocated"] = {}

    main_list: list[int] = []
    extra_list: list[int] = []
    for cid, count in sorted((int(k), int(v)) for k, v in deck_counts.items()):
        if count <= 0:
            continue
        fact = store.get(cid)
        target = extra_list if (fact is not None and fact.is_extra) else main_list
        target.extend([cid] * count)

    cands_dict = [c.to_dict() if hasattr(c, "to_dict") else dict(c) for c in (proposer_result.get("candidates") or ())]
    if ban_mode == "ignored":
        env_ref = "env:banlist_ignored"
    elif ban_mode == "custom":
        env_ref = "env:custom"
    elif internal_sec == "2026.7":
        env_ref = "env:26.07_OCG"
    elif internal_sec == "2026.10":
        env_ref = "env:26.10_OCG"
    else:
        env_ref = f"env:{internal_sec}_OCG"

    query_dict: dict[str, Any] = {
        "task_mode": mode,
        "scope": scope,
        "goal": None if mode == "open_discovery" else goal,
        "requested_unit_ref": None,
        "requested_unit": None,
        "deck_ref": f"deck:{canonical_digest(sorted((int(k), int(v)) for k, v in deck_counts.items()))[:16]}",
        "deck": {"main": main_list, "extra": extra_list},
        "card_pool_ref": None,
        "state_ref": None if state_flags is None else f"state:{canonical_digest(state_flags)[:12]}",
        "state": state_flags,
        "environment_ref": env_ref,
        "quantities": q_dict,
    }
    if norm_limits is not None:
        query_dict["environment"] = {
            "banlist_limits": {str(k): v for k, v in norm_limits.items()}
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "sample_id": sample_id,
        "source_group_id": f"runtime:{sample_id}",
        "split": "test",
        "source_type": "historical_mechanism",
        "as_of": as_of,
        "versions": {
            "format": "OCG",
            "rule": "MR2020",
            "card_db": f"sha256:{store.cards_sha256[:12]}",
            "scripts": scripts_sha256,
            "banlist": internal_sec,
        },
        "query": query_dict,
        "candidate_generation": {
            "natural_candidates_ref": f"cands:{sample_id}",
            "natural_candidates": cands_dict,
            "standalone_generics": list(proposer_result.get("standalone_generics") or ()),
            "generator_version": "axis-proposer-v1.3.2",
            "exploration_quota_filled": proposer_result.get("exploration_quota_filled", 0),
            "pruning_ledger": proposer_result.get("pruning_ledger", {}),
        },
    }


class CalibratedNeuralScorer:
    """Calibrated runtime scorer wrapping Plan C (ResidualInductiveGraphEncoder) or Plan B + Plan A rules."""

    def __init__(
        self,
        *,
        model: Any,
        arch: str,
        plan_a: Any,
        store: CardFactStore,
        pred: PredicateInvertedIndex,
        device: str = "cpu",
        calibration_params: Optional[dict[str, float]] = None,
    ):
        self.model = model
        self.arch = arch
        self.plan_a = plan_a
        self.store = store
        self.pred = pred
        self.device = device
        params = calibration_params or {
            "temperature": 1.0,
            "rule_blend": 0.30,
            "emit_threshold": 0.55,
            "top_margin": 0.0,
        }
        self.calibration_params = {
            "temperature": float(params["temperature"]),
            "rule_blend": float(params["rule_blend"]),
            "emit_threshold": float(params["emit_threshold"]),
            "top_margin": float(params["top_margin"]),
        }

    @classmethod
    def from_checkpoint(
        cls,
        checkpoint_path: Path,
        calibration_path: Path,
        store: CardFactStore,
        pred: PredicateInvertedIndex,
        *,
        device: str = "cpu",
        expected_ckpt_sha256: Optional[str] = None,
        expected_cal_sha256: Optional[str] = None,
    ) -> "CalibratedNeuralScorer":
        ckpt_p = Path(checkpoint_path)
        cal_p = Path(calibration_path)
        if not ckpt_p.exists():
            raise FileNotFoundError(f"Missing model checkpoint: {ckpt_p}")
        if not cal_p.exists():
            raise FileNotFoundError(f"Missing calibration json: {cal_p}")

        if expected_ckpt_sha256 is not None:
            actual_ckpt = sha256_file(ckpt_p)
            if actual_ckpt != expected_ckpt_sha256.lower():
                raise ValueError(
                    f"Checkpoint SHA-256 mismatch for {ckpt_p}: expected {expected_ckpt_sha256.lower()}, got {actual_ckpt}"
                )
        if expected_cal_sha256 is not None:
            actual_cal = sha256_file(cal_p)
            if actual_cal != expected_cal_sha256.lower():
                raise ValueError(
                    f"Calibration SHA-256 mismatch for {cal_p}: expected {expected_cal_sha256.lower()}, got {actual_cal}"
                )

        import torch
        from .models import (
            FixedTwoHopGNN,
            ModelArchConfig,
            ResidualInductiveGraphEncoder,
            RuleHeuristicScorer,
        )

        ckpt = torch.load(ckpt_p, map_location=device, weights_only=False)
        cal_payload = json.loads(cal_p.read_text("utf-8"))
        params = cal_payload.get("params") if isinstance(cal_payload, dict) and "params" in cal_payload else cal_payload
        arch = ckpt.get("arch", "plan_c_residual_inductive")
        if arch == "plan_b_fixed_2hop":
            model = FixedTwoHopGNN(hidden_dim=int(ckpt["hidden_dim"]), seed=int(ckpt["seed"]))
        else:
            model = ResidualInductiveGraphEncoder(
                ModelArchConfig(
                    arch=arch,
                    hidden_dim=int(ckpt["hidden_dim"]),
                    num_layers=int(ckpt["num_layers"]),
                    seed=int(ckpt["seed"]),
                )
            )
        model.load_state_dict(ckpt["model_state_dict"], strict=True)
        model.to(device)
        model.eval()
        plan_a = RuleHeuristicScorer(store, pred)
        return cls(
            model=model,
            arch=arch,
            plan_a=plan_a,
            store=store,
            pred=pred,
            device=device,
            calibration_params=params,
        )

    def score_sample(self, sample: dict[str, Any]) -> dict[str, Any]:
        """Score a natural sample, applying hard-rule gates, calibration blending, and subset suppression."""
        import torch
        from .models import build_v132_graph_tensors

        base = self.plan_a.score_sample(sample)
        if (sample.get("query") or {}).get("task_mode") == "unit_evaluation":
            return base

        temp = self.calibration_params["temperature"]
        alpha = self.calibration_params["rule_blend"]
        tau = self.calibration_params["emit_threshold"]
        delta = self.calibration_params["top_margin"]

        g = build_v132_graph_tensors(sample, self.store, self.pred, device=self.device)
        with torch.no_grad():
            out = self.model.forward_sample(g)
            cand_logits = out["cand_logits"]
            if cand_logits.numel() > 0:
                clamped = (cand_logits / float(temp)).clamp(-30.0, 30.0)
                batched_probs = torch.sigmoid(clamped)
                # Single batched sigmoid + single host transfer for logits & decoded probabilities (Order 10)
                decoded_rows = torch.stack((cand_logits, batched_probs), dim=-1).detach().cpu().tolist()
            else:
                decoded_rows = []
        by_id = {cid: (float(row[0]), float(row[1])) for cid, row in zip(g["cand_ids"], decoded_rows)}

        raw_scores: dict[str, float] = {}
        for c in base["candidates"]:
            rule_bad = (
                c["completeness"]["status"] == "infeasible"
                or c["compatibility"]["status"] == "infeasible"
                or c["state_readiness"]["status"] == "infeasible"
            )
            if rule_bad:
                raw_scores[c["candidate_id"]] = -10.0
                c["probability"] = 0.0
                c["score"] = -10.0
            elif c["candidate_id"] in by_id:
                lg, m_prob = by_id[c["candidate_id"]]
                s_val = (1.0 - alpha) * m_prob + alpha * float(c.get("probability", 0.0))
                raw_scores[c["candidate_id"]] = s_val
                c["model_logit"] = round(lg, 4)
                c["decoded_prob"] = round(m_prob, 6)
                c["raw_blended_score"] = round(s_val, 4)
            else:
                raw_scores[c["candidate_id"]] = float(c.get("probability", 0.0))

        base["candidates"].sort(
            key=lambda x: (-raw_scores.get(x["candidate_id"], x.get("score", -10.0)), x["candidate_id"])
        )
        valid_scores = [
            raw_scores[c["candidate_id"]]
            for c in base["candidates"]
            if raw_scores.get(c["candidate_id"], -10.0) >= 0.0
        ]
        max_s = max(valid_scores) if valid_scores else 0.0
        prov_emitted: list[dict[str, Any]] = []
        for c in base["candidates"]:
            s_val = raw_scores.get(c["candidate_id"], -10.0)
            if s_val < 0.0:
                continue
            if s_val >= tau and s_val >= max_s - delta:
                c["probability"] = round(0.55 + 0.44 * min(1.0, max(0.0, s_val)), 4)
                prov_emitted.append(c)
            else:
                ratio = min(1.0, max(0.0, s_val / max(tau, 1e-6)))
                c["probability"] = round(0.01 + 0.44 * ratio, 4)
            c["score"] = round(s_val, 4)

        kept_ids = {c["candidate_id"] for c in suppress_redundant_subsets(prov_emitted)}
        for c in prov_emitted:
            if c["candidate_id"] not in kept_ids:
                c["probability"] = 0.44
                c["suppressed_subset"] = True
        base["model"] = self.arch
        return base


class AxisCognitionRuntime:
    """High-level runtime for loading a verified release bundle and analyzing decks in Shadow Mode."""

    def __init__(
        self,
        *,
        store: CardFactStore,
        pred: PredicateInvertedIndex,
        manifest: VersionManifest,
        scorer: Optional[CalibratedNeuralScorer] = None,
        proposer: Optional[NaturalCandidateProposer] = None,
        cooccurrence: Optional[CooccurrencePriorIndex] = None,
        mechanism_lib: Optional[MechanismEvidenceLibrary] = None,
        release_metadata: Optional[dict[str, Any]] = None,
    ):
        self.store = store
        self.pred = pred
        self.manifest = manifest
        self.scorer = scorer
        self.proposer = proposer or NaturalCandidateProposer(store, pred, cooccurrence, mechanism_lib)
        self._plan_a = scorer.plan_a if scorer is not None else None
        self.release_metadata = release_metadata

    @property
    def plan_a(self) -> Any:
        if self._plan_a is None:
            from .models import RuleHeuristicScorer
            self._plan_a = RuleHeuristicScorer(self.store, self.pred)
        return self._plan_a

    @classmethod
    def from_release_dir(
        cls,
        release_dir: Path,
        db_dir: Path,
        *,
        device: str = "cpu",
        cooccurrence: Optional[CooccurrencePriorIndex] = None,
        mechanism_lib: Optional[MechanismEvidenceLibrary] = None,
        scripts_sha256: str = "b83db1c",
        index_sha256: Optional[str] = None,
        split_sha256: Optional[str] = None,
    ) -> "AxisCognitionRuntime":
        rel_dir = Path(release_dir)
        meta_path = rel_dir / "release_metadata.json"
        if not meta_path.exists():
            raise FileNotFoundError(f"Missing release_metadata.json in {rel_dir}")
        meta = json.loads(meta_path.read_text("utf-8"))

        db_p = Path(db_dir)
        store = CardFactStore(
            db_p / "cards.cdb",
            db_p / "effect-blocks-v1.sqlite3",
            db_p / "lflist.conf",
        )
        pred = PredicateInvertedIndex(store)

        ckpt_path = rel_dir / meta["checkpoint_file"]
        cal_path = rel_dir / meta["calibration_file"]
        scorer = CalibratedNeuralScorer.from_checkpoint(
            ckpt_path,
            cal_path,
            store,
            pred,
            device=device,
            expected_ckpt_sha256=meta.get("checkpoint_sha256"),
            expected_cal_sha256=meta.get("calibration_sha256"),
        )
        manifest = VersionManifest(
            manifest_id=meta["release_id"],
            code_version=meta.get("schema_version", SCHEMA_VERSION),
            base_model_sha256=meta.get("checkpoint_sha256"),
            env_head_sha256=None,
            card_db_sha256=store.cards_sha256,
            scripts_sha256=scripts_sha256,
            rule_version="MR2020",
            index_sha256=index_sha256,
            split_sha256=split_sha256,
            interface_version=SCHEMA_VERSION,
        )
        return cls(
            store=store,
            pred=pred,
            manifest=manifest,
            scorer=scorer,
            cooccurrence=cooccurrence,
            mechanism_lib=mechanism_lib,
            release_metadata=meta,
        )

    def _member_names(self, members: list[str] | tuple[str, ...]) -> list[str]:
        names: list[str] = []
        for m in members:
            raw = str(m).split(":")[-1]
            if raw.isdigit():
                f = self.store.get(int(raw))
                names.append(f.name if f is not None else str(m))
            else:
                names.append(str(m))
        return names

    def analyze_deck(
        self,
        deck_counts: dict[int, int],
        *,
        scope: str = "deck_only",
        goal: Optional[str] = None,
        banlist_section: Optional[str] = None,
        banlist_limits: Optional[dict[int, int]] = None,
        top_k: int = 10,
        quantities: Optional[QuantityState] = None,
        state_flags: Optional[dict[str, Any]] = None,
        use_cache: bool = False,
        catalog: Any = None,
        assets: Any = None,
        include_natural_candidates: bool = False,
    ) -> dict[str, Any]:
        """Run proposer + calibrated Plan C scorer (or Plan A fallback) on `deck_counts`.

        Banlists are ignored by default (`banlist_section=None, banlist_limits=None`) and applied on demand
        when the caller passes an explicit historical `banlist_section` (or `"auto"`) or custom `banlist_limits`.
        """
        t0 = time.perf_counter()
        ban_mode, internal_sec, public_sec, norm_limits = resolve_banlist_context(
            deck_counts,
            self.store,
            banlist_section=banlist_section,
            banlist_limits=banlist_limits,
        )
        prop = self.proposer.propose(
            deck_counts,
            scope=scope,
            top_k=top_k,
            budget=ONLINE_REGULAR_BUDGET,
            use_cache=use_cache,
            banlist_section=internal_sec,
            banlist_limits=norm_limits,
        )
        sample = build_natural_inference_sample(
            deck_counts=deck_counts,
            proposer_result=prop,
            store=self.store,
            scope=scope,
            goal=goal,
            banlist_section=internal_sec,
            banlist_limits=norm_limits,
            quantities=quantities,
            state_flags=state_flags,
            scripts_sha256=self.manifest.scripts_sha256 or "b83db1c",
        )
        scored = self.scorer.score_sample(sample) if self.scorer is not None else self.plan_a.score_sample(sample)
        summon_procs = extract_summon_procedures(self.store, deck_counts, catalog=catalog, assets=assets)
        cross_links = build_cross_effect_links(self.store, deck_counts, catalog=catalog, assets=assets)

        cand_map = {c.candidate_id: c for c in prop.get("candidates") or ()}
        topk_cands = []
        for c in (scored.get("candidates") or ())[:top_k]:
            item = dict(c)
            orig = cand_map.get(item["candidate_id"])
            if orig is not None:
                item.setdefault("evidence_refs", list(orig.evidence_refs))
                item.setdefault("unit_required", dict(orig.unit_required))
                item.setdefault("unit_allocated", dict(orig.unit_allocated))
            item["member_names"] = self._member_names(item.get("members") or ())
            if item.get("probability", 0.0) >= 0.55 and not item.get("suppressed_subset"):
                item["d1_stratification"] = stratify_mechanism_package(
                    self.store,
                    item.get("members") or (),
                    deck_counts,
                    summon_procs,
                    cross_links,
                    evidence_refs=item.get("evidence_refs") or (),
                )
            topk_cands.append(item)

        emitted_axes = [
            c for c in topk_cands
            if c.get("probability", 0.0) >= 0.55 and not c.get("suppressed_subset")
        ]
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "scorer_backend": self.scorer.arch if self.scorer is not None else "plan_a_rule_only",
            "banlist_mode": ban_mode,
            "banlist_section": public_sec,
            "emitted_axes": emitted_axes,
            "candidates": topk_cands,
            **({"natural_candidates": [
                {"candidate_id": c.candidate_id, "members": list(c.members)}
                for c in prop["candidates"]
            ]} if include_natural_candidates else {}),
            "standalone_generics": list(prop.get("standalone_generics") or ()),
            "summon_procedures": summon_procs,
            "cross_effect_links": cross_links,
            "elapsed_ms": elapsed_ms,
            "version_manifest": self.manifest.to_dict(),
        }

    def assess_unit(
        self,
        unit_members: dict[int, int] | list[Any] | tuple[Any, ...],
        requested_function: str,
        *,
        receiver_deck: Optional[dict[int, int]] = None,
        strict_self_contained: bool = False,
        banlist_section: Optional[str] = None,
        banlist_limits: Optional[dict[int, int]] = None,
        state_flags: Optional[dict[str, Any]] = None,
        catalog: Any = None,
        assets: Any = None,
    ) -> dict[str, Any]:
        """Evaluate completeness, receiver compatibility, D1 roles, costs, conditions, and readiness for a queried unit."""
        if not isinstance(requested_function, str) or not requested_function.strip():
            raise AxisContractError("requested_function must be a non-empty string")
        if isinstance(unit_members, dict):
            unit_counts = {int(k): int(v) for k, v in unit_members.items() if int(v) > 0}
        else:
            unit_counts = dict(Counter(
                int(str(m).split(":")[-1])
                for m in unit_members
                if str(m).split(":")[-1].isdigit()
            ))
        if not unit_counts:
            raise AxisContractError("unit_members must contain at least one valid card ID")

        combined = dict(unit_counts)
        if not strict_self_contained and receiver_deck:
            for cid, n in receiver_deck.items():
                if int(n) > 0:
                    combined[int(cid)] = combined.get(int(cid), 0) + int(n)

        ban_mode, internal_sec, public_sec, norm_limits = resolve_banlist_context(
            combined,
            self.store,
            banlist_section=banlist_section,
            banlist_limits=banlist_limits,
        )
        member_tags = tuple(f"card:{cid}" for cid in sorted(unit_counts))
        summon_procs = extract_summon_procedures(self.store, combined, catalog=catalog, assets=assets)
        cross_links = build_cross_effect_links(self.store, combined, catalog=catalog, assets=assets)
        d1_roles = stratify_mechanism_package(
            self.store,
            member_tags,
            unit_counts,
            summon_procs,
            cross_links,
            evidence_refs=(f"assess_unit:{requested_function}",),
        )

        # Evaluate unit completeness and compatibility against effective card supply
        scope_counts = unit_counts if strict_self_contained else combined
        qstate = QuantityState(
            unit_required={f"card:{c}": int(n) for c, n in unit_counts.items()},
            unit_allocated={f"card:{c}": min(int(n), int(scope_counts.get(c, 0))) for c, n in unit_counts.items()},
            deck_inventory={f"card:{c}": int(n) for c, n in scope_counts.items()},
            state_accessible=(
                {f"card:{c}": int(n) for c, n in scope_counts.items()}
                if state_flags is not None
                else None
            ),
            reserved_resources=None,
        )
        completeness = check_unit_completeness(qstate, member_tags)

        # Verify unit procedures & cross-links in the allowed scope
        missing_prereqs: list[str] = []
        costs: list[str] = []
        conditions: list[str] = []
        for cid in sorted(unit_counts):
            fact = self.store.get(cid)
            if fact is None:
                missing_prereqs.append(f"unknown_card:{cid}")
                continue
            for cst in fact.tags.get("cost", ()):
                costs.append(f"{fact.name}:{cst}")
            for cond in fact.tags.get("condition", ()):
                conditions.append(f"{fact.name}:{cond}")
            for rst in fact.tags.get("restriction", ()):
                conditions.append(f"{fact.name}:restriction:{rst}")
            for pr in summon_procs:
                if pr["card_id"] == cid and pr["status"] != "feasible":
                    missing_prereqs.append(f"{fact.name}:summon_{pr['summon_kind']}_{pr['status']}")

        compat = check_deck_compatibility(
            quantities=qstate,
            unit_members=member_tags,
            store=self.store,
            banlist_section=internal_sec,
            banlist_limits=norm_limits,
        )
        if not strict_self_contained and receiver_deck is not None and compat.status == "feasible" and missing_prereqs:
            receiver_compat = TriStateEvidence(
                status="infeasible",
                evidence_refs=("unit_assessment",),
                certificate_ref=f"UNIT_PREREQUISITES_MISSING:{len(missing_prereqs)}",
            )
        else:
            receiver_compat = compat

        readiness = (
            check_state_readiness(state_flags)
            if state_flags is not None
            else TriStateEvidence(
                status="unknown",
                unknown_reason="NO_VISIBLE_DUEL_STATE",
                verification_scope="deck_only",
            )
        )

        fn_links = [
            lk for lk in cross_links
            if lk["producer_card"] in unit_counts or lk["consumer_card"] in unit_counts
        ]
        minimal_branches = d1_roles["minimal_route"]["route_steps"] or [
            {"kind": pr["summon_kind"], "card_id": pr["card_id"], "status": pr["status"]}
            for pr in summon_procs if pr["card_id"] in unit_counts
        ]
        if completeness.status == "feasible" and receiver_compat.status == "feasible" and not missing_prereqs:
            unit_status = "feasible"
        elif missing_prereqs or receiver_compat.status == "infeasible":
            unit_status = "infeasible" if receiver_compat.status == "infeasible" else "partial"
        else:
            unit_status = "unknown"

        return {
            "schema_version": SCHEMA_VERSION,
            "requested_function": requested_function,
            "strict_self_contained": bool(strict_self_contained),
            "banlist_mode": ban_mode,
            "banlist_section": public_sec,
            "status": unit_status,
            "completeness": completeness.to_dict(),
            "receiver_compatibility": receiver_compat.to_dict(),
            "readiness": readiness.to_dict(),
            "d1_roles": d1_roles,
            "minimal_branches": minimal_branches,
            "cross_effect_links": fn_links,
            "costs": sorted(set(costs)),
            "conditions": sorted(set(conditions)),
            "missing_prerequisites": missing_prereqs,
            "evidence_refs": [f"scope:{'self_contained' if strict_self_contained else 'with_receiver'}", *(receiver_compat.evidence_refs)],
        }

    def compare_copy_change(
        self,
        base_deck: dict[int, int],
        *,
        add_cards: Optional[dict[int, int]] = None,
        remove_cards: Optional[dict[int, int]] = None,
        functions: tuple[str, ...] | list[str] = (),
        banlist_section: Optional[str] = None,
        banlist_limits: Optional[dict[int, int]] = None,
        catalog: Any = None,
        assets: Any = None,
    ) -> dict[str, Any]:
        """Re-analyze base vs edited deck independently (zero shared feature graph) and summarize differences."""
        add_map = {int(k): int(v) for k, v in (add_cards or {}).items() if int(v) > 0}
        rem_map = {int(k): int(v) for k, v in (remove_cards or {}).items() if int(v) > 0}
        if not add_map and not rem_map:
            raise AxisContractError("compare_copy_change requires at least one non-zero add_cards or remove_cards edit")

        after_deck = {int(k): int(v) for k, v in base_deck.items() if int(v) > 0}
        for cid, qty in rem_map.items():
            if after_deck.get(cid, 0) < qty:
                raise AxisContractError(f"copy removal exceeds actual inventory for card {cid}: {qty} > {after_deck.get(cid, 0)}")
            new_q = after_deck[cid] - qty
            if new_q <= 0:
                after_deck.pop(cid, None)
            else:
                after_deck[cid] = new_q
        for cid, qty in add_map.items():
            after_deck[cid] = after_deck.get(cid, 0) + qty

        # Fully independent before/after evaluations (no shared proposer or graph cache)
        before = self.analyze_deck(
            base_deck,
            banlist_section=banlist_section,
            banlist_limits=banlist_limits,
            use_cache=False,
            catalog=catalog,
            assets=assets,
        )
        after = self.analyze_deck(
            after_deck,
            banlist_section=banlist_section,
            banlist_limits=banlist_limits,
            use_cache=False,
            catalog=catalog,
            assets=assets,
        )

        before_fns = {lk["operation_kind"] for lk in before["cross_effect_links"]} | {
            fn for c in before["emitted_axes"] for fn in (c.get("functions") or [c.get("function", "")]) if fn
        }
        after_fns = {lk["operation_kind"] for lk in after["cross_effect_links"]} | {
            fn for c in after["emitted_axes"] for fn in (c.get("functions") or [c.get("function", "")]) if fn
        }
        if functions:
            scope_fns = set(functions)
            before_fns &= scope_fns
            after_fns &= scope_fns

        before_axes_sig = {tuple(sorted(c.get("members") or ())): c for c in before["emitted_axes"]}
        after_axes_sig = {tuple(sorted(c.get("members") or ())): c for c in after["emitted_axes"]}

        before_feasible_routes = {
            (pr["summon_kind"], pr["card_id"])
            for pr in before["summon_procedures"]
            if pr["status"] == "feasible"
        }
        after_feasible_routes = {
            (pr["summon_kind"], pr["card_id"])
            for pr in after["summon_procedures"]
            if pr["status"] == "feasible"
        }

        def starter_count(counts: dict[int, int]) -> int:
            return sum(
                qty for cid, qty in counts.items()
                if (f := self.store.get(cid)) is not None and ({"search", "send_grave", "special_summon"} & set(f.semantic_roles))
            )

        starter_delta = starter_count(after_deck) - starter_count(base_deck)
        ban_mode, internal_sec, public_sec, norm_limits = resolve_banlist_context(
            after_deck, self.store, banlist_section=banlist_section, banlist_limits=banlist_limits
        )
        after_qstate = QuantityState(
            deck_inventory={f"card:{c}": int(n) for c, n in after_deck.items()},
        )
        after_compat = check_deck_compatibility(
            quantities=after_qstate,
            unit_members=tuple(f"card:{c}" for c in sorted(after_deck)),
            store=self.store,
            banlist_section=internal_sec,
            banlist_limits=norm_limits,
        )
        new_conflicts = [] if after_compat.status == "feasible" else [after_compat.unknown_reason or after_compat.certificate_ref or "incompatible"]

        gained_r = sorted(after_feasible_routes - before_feasible_routes)
        lost_r = sorted(before_feasible_routes - after_feasible_routes)
        score_delta = (len(gained_r) - len(lost_r)) * 2 + (len(after_fns - before_fns) - len(before_fns - after_fns))
        if new_conflicts:
            preference = "before"
        elif score_delta > 0 or (score_delta == 0 and starter_delta > 0):
            preference = "after"
        elif score_delta < 0 or (score_delta == 0 and starter_delta < 0):
            preference = "before"
        else:
            preference = "neutral"

        return {
            "schema_version": SCHEMA_VERSION,
            "banlist_mode": ban_mode,
            "banlist_section": public_sec,
            "lost_functions": sorted(before_fns - after_fns),
            "gained_functions": sorted(after_fns - before_fns),
            "lost_axes": [list(k) for k in sorted(set(before_axes_sig) - set(after_axes_sig))],
            "gained_axes": [list(k) for k in sorted(set(after_axes_sig) - set(before_axes_sig))],
            "route_changes": {
                "gained": [{"summon_kind": k, "card_id": c} for k, c in gained_r],
                "lost": [{"summon_kind": k, "card_id": c} for k, c in lost_r],
            },
            "starter_delta": starter_delta,
            "new_conflicts": new_conflicts,
            "preference": preference,
            "before_summary": {
                "emitted_axes_count": len(before["emitted_axes"]),
                "cross_links_count": len(before["cross_effect_links"]),
                "feasible_routes_count": len(before_feasible_routes),
            },
            "after_summary": {
                "emitted_axes_count": len(after["emitted_axes"]),
                "cross_links_count": len(after["cross_effect_links"]),
                "feasible_routes_count": len(after_feasible_routes),
            },
        }

    def screen_candidates_for_pool(
        self,
        construction_pool: dict[str, Any],
        legal_pool: list[int] | tuple[int, ...] | set[int],
        *,
        banlist_section: Optional[str] = None,
        banlist_limits: Optional[dict[int, int]] = None,
        theme_predicates: tuple[dict[str, Any], ...] | list[dict[str, Any]] = (),
        current_deck: Optional[dict[int, int]] = None,
        limit: int = 128,
        catalog: Any = None,
        assets: Any = None,
    ) -> dict[str, Any]:
        """Screen candidate cards inside legal_pool for a card-ID-free ConstructionPool (D4 workflow)."""
        eff_limits = banlist_limits
        if eff_limits is None and banlist_section:
            sec = _normalize_banlist_section(banlist_section)
            eff_limits = self.store.get_banlist_limits(sec) if sec != IGNORE_BANLIST else None
        return _screen_pool_fn(
            self.store,
            self.pred,
            construction_pool,
            legal_pool,
            banlist_limits=eff_limits,
            banlist_section=banlist_section,
            theme_predicates=theme_predicates,
            current_deck=current_deck,
            limit=limit,
            catalog=catalog,
            assets=assets,
        )

    def supplement_candidates_for_gaps(
        self,
        construction_pool: dict[str, Any],
        legal_pool: list[int] | tuple[int, ...] | set[int],
        existing_candidate_pool: dict[str, Any],
        gaps: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        *,
        banlist_section: Optional[str] = None,
        banlist_limits: Optional[dict[int, int]] = None,
        current_deck: Optional[dict[int, int]] = None,
        limit: int = 48,
        catalog: Any = None,
        assets: Any = None,
    ) -> dict[str, Any]:
        """Targeted re-screening inside full legal_pool to address unfilled functions, missing queries, or dead slots."""
        eff_limits = banlist_limits
        if eff_limits is None and banlist_section:
            sec = _normalize_banlist_section(banlist_section)
            eff_limits = self.store.get_banlist_limits(sec) if sec != IGNORE_BANLIST else None
        return _supplement_pool_fn(
            self.store,
            self.pred,
            construction_pool,
            legal_pool,
            existing_candidate_pool,
            gaps,
            banlist_limits=eff_limits,
            banlist_section=banlist_section,
            current_deck=current_deck,
            limit=limit,
            catalog=catalog,
            assets=assets,
        )
