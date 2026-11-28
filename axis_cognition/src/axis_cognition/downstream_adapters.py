"""Thin shadow adapters for Construction, Duel/CB, and Coordinator + atomic publish/rollback (Section 8.1)."""
import json
from pathlib import Path
import time
from typing import Any, Optional

from .contracts import (
    DownstreamOutput,
    QuantityState,
    TriStateEvidence,
    VersionManifest,
)
from .facts_and_index import CardFactStore, CooccurrencePriorIndex, MechanismEvidenceLibrary, PredicateInvertedIndex
from .hard_rules import check_deck_compatibility, check_state_readiness, check_unit_completeness
from .proposals import ONLINE_REGULAR_BUDGET, NaturalCandidateProposer
from .runtime import AxisCognitionRuntime, build_natural_inference_sample, resolve_banlist_context


def _build_downstream_output(
    *,
    task_mode: str,
    query_scope: str,
    goal: Optional[str],
    top_candidate: Optional[dict[str, Any]],
    quantities: QuantityState,
    store: CardFactStore,
    state_flags: dict[str, Any],
    manifest: VersionManifest,
    budget_used: dict[str, Any],
    banlist_section: Optional[str] = None,
    banlist_limits: Optional[dict[int, int]] = None,
) -> DownstreamOutput:
    if top_candidate is None:
        unk = TriStateEvidence(status="unknown", unknown_reason="no_candidate_proposed", verification_scope=query_scope)
        return DownstreamOutput(
            task_mode=task_mode,
            query_scope=query_scope,
            goal=goal,
            unit_members=(),
            required_constraints={},
            verified_route_members=(),
            necessity_status="unknown",
            alternatives=(),
            functional_roles={},
            completeness=unk,
            compatibility=check_deck_compatibility(
                quantities=quantities,
                unit_members=(),
                store=store,
                scope=query_scope,
                banlist_section=banlist_section,
                banlist_limits=banlist_limits,
            ),
            state_readiness=check_state_readiness(quantities=quantities, state_flags=state_flags),
            environment_value={"status": "unverified", "score": None, "uncertainty": None},
            evidence_refs=(),
            unknown_reason="no_candidate_proposed",
            budget_used=budget_used,
            version_manifest=manifest.to_dict(),
        )

    members = tuple(top_candidate.get("members") or ())
    cq = QuantityState(
        unit_required=dict(top_candidate.get("unit_required") or quantities.unit_required),
        unit_allocated=dict(top_candidate.get("unit_allocated") or quantities.unit_allocated),
        deck_inventory=quantities.deck_inventory,
        state_accessible=quantities.state_accessible,
        reserved_resources=quantities.reserved_resources,
    )
    comp = check_unit_completeness(cq, members)
    compat = check_deck_compatibility(
        quantities=cq,
        unit_members=members,
        store=store,
        scope=query_scope,
        banlist_section=banlist_section,
        banlist_limits=banlist_limits,
    )
    ready = check_state_readiness(quantities=cq, state_flags=state_flags)
    unknown_reasons = [
        v.unknown_reason for v in (comp, compat, ready) if v.status == "unknown" and v.unknown_reason
    ]
    return DownstreamOutput(
        task_mode=task_mode,
        query_scope=query_scope,
        goal=goal or top_candidate.get("derived_function"),
        unit_members=members,
        required_constraints={"unit_required": cq.unit_required},
        verified_route_members=members if top_candidate.get("evidence_refs") else (),
        necessity_status="unknown",  # M1 keeps necessity_status=unknown unless proven otherwise
        alternatives=(),
        functional_roles={m: top_candidate.get("derived_function", "unknown") for m in members},
        completeness=comp,
        compatibility=compat,
        state_readiness=ready,
        environment_value={"status": "unverified", "score": None, "uncertainty": None},
        evidence_refs=tuple(top_candidate.get("evidence_refs") or ()),
        unknown_reason=";".join(unknown_reasons) if unknown_reasons else None,
        budget_used=budget_used,
        version_manifest=manifest.to_dict(),
    )


def _member_names_for(store: CardFactStore, members: list[str] | tuple[str, ...]) -> list[str]:
    names: list[str] = []
    for m in members:
        raw = str(m).split(":")[-1]
        if raw.isdigit():
            f = store.get(int(raw))
            names.append(f.name if f is not None else str(m))
        else:
            names.append(str(m))
    return names


def _score_and_build_shadow_outputs(
    *,
    deck_counts: dict[int, int],
    proposer: NaturalCandidateProposer,
    scorer: Any,
    store: CardFactStore,
    manifest: VersionManifest,
    quantities: QuantityState,
    state_flags: dict[str, Any],
    scope: str,
    goal: Optional[str],
    banlist_mode: str,
    banlist_section: str,
    public_banlist_section: Optional[str],
    banlist_limits: Optional[dict[int, int]],
    sample_id: str,
    t0: float,
) -> dict[str, Any]:
    mode = "goal_search" if goal else "open_discovery"
    prop = proposer.propose(
        deck_counts,
        scope=scope,
        budget=ONLINE_REGULAR_BUDGET,
        banlist_section=banlist_section,
        banlist_limits=banlist_limits,
    )
    cand_map = {c.candidate_id: c.to_dict() for c in prop["candidates"]}
    sample = build_natural_inference_sample(
        deck_counts=deck_counts,
        proposer_result=prop,
        store=store,
        scope=scope,
        goal=goal,
        banlist_section=banlist_section,
        banlist_limits=banlist_limits,
        quantities=quantities,
        state_flags=state_flags,
        sample_id=sample_id,
        scripts_sha256=manifest.scripts_sha256 or "b83db1c",
    )
    scored = scorer.score_sample(sample)
    raw_cands = scored.get("candidates") or []
    emitted_axes: list[dict[str, Any]] = []
    emitted_outputs: list[dict[str, Any]] = []

    budget_used = {"elapsed_ms": round((time.perf_counter() - t0) * 1000, 2), "engine_calls": 0}
    for c in raw_cands[:10]:
        if c.get("probability", 0.0) < 0.55 or c.get("suppressed_subset"):
            continue
        merged = dict(cand_map.get(c["candidate_id"], {}))
        merged.update(c)
        merged["member_names"] = _member_names_for(store, merged.get("members") or ())
        emitted_axes.append(merged)
        emitted_outputs.append(
            _build_downstream_output(
                task_mode=mode,
                query_scope=scope,
                goal=goal,
                top_candidate=merged,
                quantities=quantities,
                store=store,
                state_flags=state_flags,
                manifest=manifest,
                budget_used=budget_used,
                banlist_section=banlist_section,
                banlist_limits=banlist_limits,
            ).to_dict()
        )

    top = emitted_axes[0] if emitted_axes else None
    out = _build_downstream_output(
        task_mode=mode,
        query_scope=scope,
        goal=goal,
        top_candidate=top,
        quantities=quantities,
        store=store,
        state_flags=state_flags,
        manifest=manifest,
        budget_used=budget_used,
        banlist_section=banlist_section,
        banlist_limits=banlist_limits,
    )
    return {
        "shadow_only": True,
        "scorer_backend": getattr(scorer, "arch", getattr(scorer, "model_name", "calibrated_neural")),
        "banlist_mode": banlist_mode,
        "banlist_section": public_banlist_section,
        "output": out.to_dict(),
        "emitted_axes": emitted_axes,
        "emitted_outputs": emitted_outputs,
        "standalone_generics": list(prop.get("standalone_generics") or ()),
        "candidate_count": len(raw_cands),
    }


class ConstructionShadowAdapter:
    """Shadow adapter for construction: filters clearly invalid candidates & scores multi-card axes."""

    def __init__(
        self,
        store: CardFactStore,
        predicate_index: PredicateInvertedIndex,
        manifest: VersionManifest,
        cooccurrence: Optional[CooccurrencePriorIndex] = None,
        mechanism_lib: Optional[MechanismEvidenceLibrary] = None,
        scorer: Optional[Any] = None,
        default_banlist_section: Optional[str] = None,
    ):
        self.store = store
        self.proposer = NaturalCandidateProposer(store, predicate_index, cooccurrence, mechanism_lib)
        self.manifest = manifest
        self.scorer = scorer
        self.default_banlist_section = default_banlist_section

    @classmethod
    def from_runtime(cls, runtime: AxisCognitionRuntime) -> "ConstructionShadowAdapter":
        adp = cls(
            store=runtime.store,
            predicate_index=runtime.pred,
            manifest=runtime.manifest,
            scorer=runtime.scorer,
        )
        adp.proposer = runtime.proposer
        return adp

    def analyze_shadow(
        self,
        deck_counts: dict[int, int],
        *,
        scope: str = "deck_only",
        goal: Optional[str] = None,
        banlist_section: Optional[str] = None,
        banlist_limits: Optional[dict[int, int]] = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        ban_mode, internal_sec, public_sec, norm_limits = resolve_banlist_context(
            deck_counts,
            self.store,
            banlist_section=banlist_section,
            default_banlist_section=self.default_banlist_section,
            banlist_limits=banlist_limits,
        )
        q = QuantityState(deck_inventory={f"card:{int(k)}": int(v) for k, v in deck_counts.items()})
        if self.scorer is not None:
            return _score_and_build_shadow_outputs(
                deck_counts=deck_counts,
                proposer=self.proposer,
                scorer=self.scorer,
                store=self.store,
                manifest=self.manifest,
                quantities=q,
                state_flags={},
                scope=scope,
                goal=goal,
                banlist_mode=ban_mode,
                banlist_section=internal_sec,
                public_banlist_section=public_sec,
                banlist_limits=norm_limits,
                sample_id="construction_shadow",
                t0=t0,
            )

        mode = "goal_search" if goal else "open_discovery"
        prop = self.proposer.propose(
            deck_counts,
            scope=scope,
            budget=ONLINE_REGULAR_BUDGET,
            banlist_section=internal_sec,
            banlist_limits=norm_limits,
        )
        top = prop["candidates"][0].to_dict() if prop["candidates"] else None
        out = _build_downstream_output(
            task_mode=mode,
            query_scope=scope,
            goal=goal,
            top_candidate=top,
            quantities=q,
            store=self.store,
            state_flags={},
            manifest=self.manifest,
            budget_used={"elapsed_ms": round((time.perf_counter() - t0) * 1000, 2), "engine_calls": 0},
            banlist_section=internal_sec,
            banlist_limits=norm_limits,
        )
        return {
            "shadow_only": True,
            "banlist_mode": ban_mode,
            "banlist_section": public_sec,
            "output": out.to_dict(),
            "standalone_generics": list(prop.get("standalone_generics") or ()),
            "candidate_count": len(prop["candidates"]),
        }


class DuelCBShadowAdapter:
    """Shadow adapter for duel/CB: strictly observable-only state; never reads hidden deck order or opp hand."""

    FORBIDDEN_DUEL_KEYS = frozenset({"opponent_hidden_hand", "deck_order", "unrevealed_set_cards", "future_draws"})

    def __init__(
        self,
        store: CardFactStore,
        predicate_index: PredicateInvertedIndex,
        manifest: VersionManifest,
        scorer: Optional[Any] = None,
        default_banlist_section: Optional[str] = None,
    ):
        self.store = store
        self.proposer = NaturalCandidateProposer(store, predicate_index)
        self.manifest = manifest
        self.scorer = scorer
        self.default_banlist_section = default_banlist_section

    @classmethod
    def from_runtime(cls, runtime: AxisCognitionRuntime) -> "DuelCBShadowAdapter":
        adp = cls(
            store=runtime.store,
            predicate_index=runtime.pred,
            manifest=runtime.manifest,
            scorer=runtime.scorer,
        )
        adp.proposer = runtime.proposer
        return adp

    def analyze_shadow(
        self,
        observable_state: dict[str, Any],
        *,
        goal: Optional[str] = None,
        banlist_section: Optional[str] = None,
        banlist_limits: Optional[dict[int, int]] = None,
    ) -> dict[str, Any]:
        leaked = self.FORBIDDEN_DUEL_KEYS & set(observable_state.keys())
        if leaked:
            raise ValueError(f"Duel shadow adapter forbids hidden information: {sorted(leaked)}")
        t0 = time.perf_counter()
        visible_counts = {int(k): int(v) for k, v in (observable_state.get("accessible_cards") or {}).items()}
        req_sec = banlist_section if banlist_section is not None else observable_state.get("banlist_section")
        req_limits = banlist_limits if banlist_limits is not None else observable_state.get("banlist_limits")
        ban_mode, internal_sec, public_sec, norm_limits = resolve_banlist_context(
            visible_counts,
            self.store,
            banlist_section=req_sec,
            default_banlist_section=self.default_banlist_section,
            banlist_limits=req_limits,
        )
        q = QuantityState(
            deck_inventory=observable_state.get("public_deck_inventory"),
            state_accessible={f"card:{k}": v for k, v in visible_counts.items()},
            reserved_resources=observable_state.get("reserved_resources"),
        )
        state_flags = observable_state.get("state_flags") or {}
        if self.scorer is not None:
            return _score_and_build_shadow_outputs(
                deck_counts=visible_counts,
                proposer=self.proposer,
                scorer=self.scorer,
                store=self.store,
                manifest=self.manifest,
                quantities=q,
                state_flags=state_flags,
                scope="deck_only",
                goal=goal,
                banlist_mode=ban_mode,
                banlist_section=internal_sec,
                public_banlist_section=public_sec,
                banlist_limits=norm_limits,
                sample_id="duel_cb_shadow",
                t0=t0,
            )

        prop = self.proposer.propose(
            visible_counts,
            scope="deck_only",
            budget=ONLINE_REGULAR_BUDGET,
            banlist_section=internal_sec,
            banlist_limits=norm_limits,
        )
        top = prop["candidates"][0].to_dict() if prop["candidates"] else None
        out = _build_downstream_output(
            task_mode="goal_search" if goal else "open_discovery",
            query_scope="deck_only",
            goal=goal,
            top_candidate=top,
            quantities=q,
            store=self.store,
            state_flags=state_flags,
            manifest=self.manifest,
            budget_used={"elapsed_ms": round((time.perf_counter() - t0) * 1000, 2), "engine_calls": 0},
            banlist_section=internal_sec,
            banlist_limits=norm_limits,
        )
        return {
            "shadow_only": True,
            "banlist_mode": ban_mode,
            "banlist_section": public_sec,
            "output": out.to_dict(),
            "standalone_generics": list(prop.get("standalone_generics") or ()),
        }


class CoordinatorShadowAdapter:
    """Atomic manifest switching and rollback manager for coordinator release."""

    def __init__(self, registry_dir: Path):
        self.registry_dir = Path(registry_dir)
        self.registry_dir.mkdir(parents=True, exist_ok=True)
        self.active_file = self.registry_dir / "active_manifest.json"
        self.history_file = self.registry_dir / "manifest_history.json"

    def publish(self, manifest: VersionManifest) -> dict[str, Any]:
        history = json.loads(self.history_file.read_text("utf-8")) if self.history_file.exists() else []
        if self.active_file.exists():
            prev = json.loads(self.active_file.read_text("utf-8"))
            history.append(prev)
        payload = manifest.to_dict()
        self.history_file.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.active_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"status": "published", "manifest_id": manifest.manifest_id}

    def rollback(self) -> dict[str, Any]:
        if not self.history_file.exists():
            raise RuntimeError("No previous manifest available for rollback")
        history = json.loads(self.history_file.read_text("utf-8"))
        if not history:
            raise RuntimeError("Manifest history is empty; cannot rollback")
        prev = history.pop()
        self.active_file.write_text(json.dumps(prev, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.history_file.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"status": "rolled_back", "active_manifest_id": prev["manifest_id"]}

    def current(self) -> Optional[dict[str, Any]]:
        if not self.active_file.exists():
            return None
        return json.loads(self.active_file.read_text("utf-8"))
