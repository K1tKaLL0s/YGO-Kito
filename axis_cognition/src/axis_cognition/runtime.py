"""Reusable calibrated Plan C inference runtime & Shadow Mode helpers (v1.3.2)."""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any, Optional

from .contracts import SCHEMA_VERSION, QuantityState, VersionManifest, canonical_digest
from .facts_and_index import (
    IGNORE_BANLIST,
    CardFactStore,
    CooccurrencePriorIndex,
    MechanismEvidenceLibrary,
    PredicateInvertedIndex,
    _normalize_banlist_section,
)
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

        g = build_v132_graph_tensors(sample, self.store, self.pred, device=self.device)
        with torch.no_grad():
            out = self.model.forward_sample(g)
            logits = out["cand_logits"].detach().cpu().tolist()
        by_id = dict(zip(g["cand_ids"], logits))

        temp = self.calibration_params["temperature"]
        alpha = self.calibration_params["rule_blend"]
        tau = self.calibration_params["emit_threshold"]
        delta = self.calibration_params["top_margin"]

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
                lg = float(by_id[c["candidate_id"]])
                m_prob = _sigmoid(lg / temp)
                s_val = (1.0 - alpha) * m_prob + alpha * float(c.get("probability", 0.0))
                raw_scores[c["candidate_id"]] = s_val
                c["model_logit"] = round(lg, 4)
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
            "standalone_generics": list(prop.get("standalone_generics") or ()),
            "elapsed_ms": elapsed_ms,
            "version_manifest": self.manifest.to_dict(),
        }
