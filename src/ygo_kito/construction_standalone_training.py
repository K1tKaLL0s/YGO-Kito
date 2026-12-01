"""Standalone dual-model construction training (Orders 06/07/12 + v11p + D4 Dual-Pool).

Trains independent build_goal and build_optimizer Transformer rankers strictly
on same-task static quality preferences without invoking CB, Duel, or Coordinator
training loops.
"""
from copy import deepcopy
from dataclasses import asdict
import os
from pathlib import Path
import time

import torch
from torch.nn import functional as F

from .build_contracts import BuildTask, DeckParts, ZONES, digest
from .build_model import BuildModelConfig
from .build_semantics import proof
from .build_training import (
    BuildTrainer,
    BuildTrainingConfig,
    ROLES,
    binding_for,
    load_checkpoint,
    save_checkpoint,
)
from .card_identity import rule_name_id
from .construction_binding import CatalogBindingAdapter, PublicFactTag
from .construction_checkpoint import ConstructionReferenceCache
from .construction_effect_blocks import logic_vocabulary, requested_logic_tags
from .construction_fill import construction_cycle, existing_goal_verifier, fill_with_existing
from .construction_layer_flow import ConstructionLayerAdapter
from .construction_learning import candidate_pairs, validate_pair
from .construction_logic import ConstructionSession, LogicTag, ThemeScope, declared_theme_scopes
from .construction_model import LogicCodec
from .construction_progress import (
    construction_gate,
    host_construction_quality,
    record_reference_attempt,
)
from .construction_quality import EvaluationComparisons
from .duel_model import parameter_digest
from .effect_mechanisms import MechanismCatalog
from .semantic_training import SOURCE as SEMANTIC_SOURCE, supervision_projection, validate as validate_semantic
from .validation import ContractError, canonical_json, read_json

# Larger BuildModelConfig within existing contract bounds for standalone GPU base training.
GPU_BUILD_MODEL_CONFIG = BuildModelConfig(
    width=128,
    card_width=64,
    heads=8,
    layers=2,
    feedforward=512,
    max_tokens=256,
)
CPU_BUILD_MODEL_CONFIG = BuildModelConfig()


def _best_candidate_from_fill(fill_result):
    learning = fill_result.get("learning_candidates") or ()
    attempts = fill_result.get("attempts") or ()
    idx = fill_result.get("selected_attempt_index")
    best_raw = fill_result.get("best_deck")
    if best_raw:
        deck = best_raw if isinstance(best_raw, DeckParts) else DeckParts.from_dict(best_raw)
        qual = fill_result.get("quality_evaluation")
        if qual is None:
            for row in learning:
                if DeckParts.from_dict(row["deck"]) == deck:
                    qual = row.get("quality_evaluation")
                    break
        return deck, qual
    if isinstance(idx, int) and 0 <= idx < len(attempts):
        deck = DeckParts.from_dict(attempts[idx]["best_deck"])
        for row in learning:
            if DeckParts.from_dict(row["deck"]) == deck:
                return deck, row.get("quality_evaluation")
        return deck, fill_result.get("quality_evaluation")
    return None, None


def _eval_score_and_dead(quality_eval):
    if not isinstance(quality_eval, dict):
        return None, None
    score = (quality_eval.get("score") or {}).get("value")
    if score is None:
        score = (quality_eval.get("total") or {}).get("value")
    ledger = quality_eval.get("slot_ledger") or {}
    dead = ledger.get("main_no_contribution")
    return score, dead


def _pair_dedup_key(pair):
    return f"{digest(pair['better'])}>{digest(pair['worse'])}"


def build_period_theme_task(assets, *, setcode=0x181, sizes=None, candidate_budget=5, construction_request=None):
    """Build a canonical schema-v4 deck_constraints BuildTask from PeriodBuildAssets."""
    allowed = getattr(assets, "allowed_card_ids", None) or tuple(sorted(assets.rows))
    pool = sorted(
        code
        for code in allowed
        if (row := assets.rows.get(code)) is not None
        and (row["ot"] & 1)
        and not (row["type"] & 0x4000)
        and assets.limits.get(rule_name_id(assets.rows, code), 3) > 0
    )
    deck_sizes = dict(sizes or {"main": 40, "extra": 15, "side": 15})
    goal = {
        "kind": "deck_constraints",
        "constraints": [
            {
                "id": "autonomous-axis",
                "zones": ["main", "extra"],
                "predicate": {"field": "setcode", "value": int(setcode)},
                "minimum": 1,
                "maximum": 75,
            }
        ],
        "preferences": [],
    }
    env = assets.environment_for("construction")
    if construction_request is not None:
        from .course_construction_request import REQUEST_THEMES, validate_construction_request
        from .construction_play_constraints import apply_play_constraints
        validate_construction_request(construction_request, expected_period=getattr(assets, "period_id", None))
        theme_id = REQUEST_THEMES.get(construction_request["theme"], f"setcode-{int(setcode):x}")
        field, value = theme_id.split("-")
        axis = goal["constraints"].pop()
        axis["predicate"] = dict(field=field, value=int(value, 16))
        apply_play_constraints(goal, construction_request, pool, assets.rows)
        goal["constraints"].append(axis)
        task_id = "formal-" + digest({
            "theme": theme_id,
            "pool": pool,
            "goal": goal,
            "construction_request": construction_request,
        })[:24]
        eff_budget = min(5, int(candidate_budget))
    else:
        task_id = "formal-standalone-" + digest({"setcode": int(setcode), "period": env.get("environment_id"), "pool_sha": digest(pool)})[:16]
        eff_budget = int(candidate_budget)
    raw = {
        "schema_version": 4,
        "task_id": task_id,
        "source": "user_provided",
        "environment": env,
        "goal": goal,
        "sizes": deck_sizes,
        "pool": pool,
        "requirements": [],
        "annotations": [],
        "candidate_budget": eff_budget,
    }
    return BuildTask.from_dict(raw)


class StandaloneConstructionTrainer:
    """Coordinate Construction-only data collection, preference updates, and checkpoint resume."""

    def __init__(
        self,
        task,
        assets,
        *,
        config=None,
        device="cpu",
        scoring_profile="v11p",
        batches=100000,
        learning_rate=1e-3,
        model_seeds=(321, 654),
        batch_seed=987,
        recognition_provider=None,
        recognition_mode="off",
        quality_evidence=None,
        quality_evidence_factory=None,
        construction_request=None,
        reference_cache_dir=None,
        _trainer=None,
    ):
        if scoring_profile not in ("legacy", "v11p"):
            raise ContractError("unsupported construction scoring profile")
        if recognition_mode not in ("off", "observe", "assist"):
            raise ContractError("recognition mode must be off/observe/assist")
        self.task = task
        self.assets = assets
        self.scoring_profile = scoring_profile
        self.recognition_provider = recognition_provider
        self.recognition_mode = recognition_mode
        self.quality_evidence = quality_evidence
        self.quality_evidence_factory = quality_evidence_factory
        self.construction_request = deepcopy(construction_request) if construction_request is not None else None
        self._reference_cache_dir = Path(reference_cache_dir) if reference_cache_dir is not None else None
        self._reference_cache = (
            ConstructionReferenceCache(self._reference_cache_dir)
            if self._reference_cache_dir is not None
            else None
        )
        if _trainer is not None:
            self.trainer = _trainer
            self.config = _trainer.config
        else:
            model_cfg = config or GPU_BUILD_MODEL_CONFIG
            self.config = BuildTrainingConfig(
                model=model_cfg,
                learning_rate=learning_rate,
                model_seeds=tuple(model_seeds),
                batch_seed=batch_seed,
                batches=batches,
            )
            self.trainer = BuildTrainer(task, assets, self.config, device=device)
        self.catalog = MechanismCatalog(assets, task.pool)
        self.round_cursor = 0
        self.seen_pair_keys = set()
        self.history = []
        self.incumbent_deck = None
        self.incumbent_quality = None
        self.best_admitted_deck = None
        self.best_admitted_quality = None
        self.best_handoff = None
        self.last_binding = None
        self.candidate_archive = {}
        self.exhausted_base_shas = set()
        self._reference_evaluation = None
        self._reference_binding = None
        self._reference_meta = None
        self._reference_comparisons = EvaluationComparisons()
        self._gate_state = None
        self.last_reference_hint = None
        self.last_gate = None
        self.first_gate_passed_round = None
        self._cycle_session = None
        self._cycle_adapter = None
        self._cycle_binding = None
        self._cycle_layer_adapter = None
        self._cycle_bind_fn = None
        self._cycle_scopes = None
        self._cycle_policy = None
        self._cycle_reference = None
        self._cycle_qe = None
        self._cycle_comparisons = EvaluationComparisons()
        self._cycle_index = 0
        self._cycle_passed = False

    def reset_cycle(self):
        """Reset persistent production construction_cycle state for a fresh exploration cycle."""
        self._cycle_session = None
        self._cycle_adapter = None
        self._cycle_binding = None
        self._cycle_layer_adapter = None
        self._cycle_bind_fn = None
        self._cycle_scopes = None
        self._cycle_policy = None
        self._cycle_reference = None
        self._cycle_qe = None
        self._cycle_comparisons = EvaluationComparisons()
        self._cycle_passed = False
        self._cycle_index += 1

    def select_next_base(self):
        """Return non-exhausted incumbent or best non-exhausted archived candidate."""
        if self.incumbent_deck is not None:
            inc_sha = digest(self.incumbent_deck.to_dict())
            if inc_sha not in self.exhausted_base_shas:
                return self.incumbent_deck
        candidates = [
            (entry["score"] is not None, entry["score"] if entry["score"] is not None else -1e9, sha, entry["deck"])
            for sha, entry in self.candidate_archive.items()
            if sha not in self.exhausted_base_shas
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return candidates[0][3]

    def _theme_id(self, scopes):
        for s in scopes:
            if s.field in ("setcode", "race_any"):
                return f"{s.field}-{s.value:x}"
        return None

    def _ensure_reference_evaluation(
        self,
        task,
        layer_adapter,
        graph,
        policy,
        reference,
        *,
        quality_evidence=None,
    ):
        """Evaluate the host-specified reference deck independently once under identical scoring policy."""
        pass_cfg = policy.get("pass") or {}
        if pass_cfg.get("mode") != "reference_ratio" or reference is None:
            return None
        descriptor = pass_cfg["reference"]
        completed = self._reference_binding if self._reference_evaluation is not None else None
        ref_deck, ref_binding, ref_inputs = layer_adapter.reference_inputs(
            task,
            graph,
            reference,
            descriptor,
            policy=policy,
            quality_evidence=quality_evidence,
            completed_binding=completed,
        )
        if self._reference_evaluation is not None and self._reference_binding == ref_binding:
            return self._reference_evaluation
        if ref_inputs is None:
            return self._reference_evaluation
        ref_eval, work, stop = layer_adapter.evaluate_inventory(task, ref_deck, **ref_inputs)
        if work is not None or ref_eval is None:
            raise ContractError(f"reference evaluation incomplete: {stop or 'pending'}")
        self._reference_evaluation = ref_eval
        self._reference_binding = ref_binding
        ref_score, ref_dead = _eval_score_and_dead(ref_eval)
        min_ratio = float(pass_cfg["minimum_reference_ratio"])
        self._reference_meta = {
            "reference_id": reference["reference_id"],
            "source": reference["source"],
            "deck_sha256": descriptor["deck_sha256"],
            "score": ref_score,
            "dead_slots": ref_dead,
            "minimum_reference_ratio": min_ratio,
            "threshold_score": (round(min_ratio * float(ref_score), 6) if ref_score is not None else None),
            "complete": bool(ref_eval.get("complete")),
            "evaluation_id": ref_eval.get("evaluation_id"),
        }
        return ref_eval

    def _format_s5_gate_summary(
        self,
        gate,
        best_quality,
        ref_eval,
        reference,
        policy,
        hint,
        reference_feedback,
    ):
        """Format canonical S5 construction_gate summary without altering admission math."""
        pass_cfg = (policy or {}).get("pass") or {}
        mode = pass_cfg.get("mode")
        if ref_eval is not None and reference is not None and self._reference_meta is None:
            ref_score_meta, ref_dead_meta = _eval_score_and_dead(ref_eval)
            min_ratio_meta = float(pass_cfg["minimum_reference_ratio"])
            descriptor = pass_cfg["reference"]
            self._reference_meta = {
                "reference_id": reference["reference_id"],
                "source": reference["source"],
                "deck_sha256": descriptor["deck_sha256"],
                "score": ref_score_meta,
                "dead_slots": ref_dead_meta,
                "minimum_reference_ratio": min_ratio_meta,
                "threshold_score": (round(min_ratio_meta * float(ref_score_meta), 6) if ref_score_meta is not None else None),
                "complete": bool(ref_eval.get("complete")),
                "evaluation_id": ref_eval.get("evaluation_id"),
            }
        cand_score, cand_dead = _eval_score_and_dead(best_quality)
        ref_score, _ = _eval_score_and_dead(ref_eval)
        min_ratio = pass_cfg.get("minimum_reference_ratio")
        threshold_score = (
            round(float(min_ratio) * float(ref_score), 6)
            if (min_ratio is not None and ref_score is not None)
            else None
        )
        ratio_to_ref = (
            round(float(cand_score) / float(ref_score), 6)
            if (ref_score is not None and float(ref_score) > 0 and cand_score is not None)
            else None
        )
        ref_line = next(
            (m for m in gate.get("metrics", ()) if m.get("kind") == "reference_ratio_pass_line"),
            None,
        )
        consec = (reference_feedback or {}).get("consecutive_below_reference", 0)
        return {
            "mode": mode,
            "reference_id": reference["reference_id"] if reference else None,
            "reference_score": ref_score,
            "minimum_reference_ratio": min_ratio,
            "threshold_score": threshold_score,
            "candidate_score": cand_score,
            "candidate_dead_slots": cand_dead,
            "ratio_to_reference": ratio_to_ref,
            "reference_delta": ref_line.get("delta") if ref_line else None,
            "gate_status": gate.get("status"),
            "gate_outcome": gate.get("outcome"),
            "gate_reasons": list(gate.get("reasons") or ()),
            "evaluation_complete": gate.get("evaluation_complete"),
            "reference_hint": hint,
            "consecutive_below_reference": consec,
        }

    def _build_cycle_components(self, task, assets, *, scopes=None, models=None, encoder=None):
        """Construct production-equivalent ConstructionSession, adapters, policy, and reference."""
        from types import SimpleNamespace
        from .autonomous_construction import _SharedLogicAdapter
        from .build_intent import IntentClassification

        eff_scopes = declared_theme_scopes(task) if scopes is None else tuple(scopes)
        catalog = self.catalog if assets is self.assets else MechanismCatalog(assets, task.pool)
        policy, reference = host_construction_quality(
            task,
            period_id=getattr(assets, "period_id", None),
            theme_id=self._theme_id(eff_scopes),
            catalog=catalog,
            scoring_profile=self.scoring_profile,
        )
        tags = logic_vocabulary()
        facts = tuple(
            PublicFactTag(
                LogicTag("field" if s.field == "setcode" else "race", s.term),
                s.field,
                s.value,
                s.source,
            )
            for s in eff_scopes
        )
        req = self.construction_request if task is self.task else None
        session = ConstructionSession(
            req["text"] if req else f"Standalone construction training {task.task_id}",
            task,
            construction_request=req,
        )
        reason = (
            ("theme explicitly requested by the user",)
            if (req and req.get("theme"))
            else ("standalone_construction_training",)
        )
        session.classification = IntentClassification(
            "narrow" if eff_scopes else "broad",
            1.0,
            tuple(s.term for s in eff_scopes),
            reasons=reason,
        )
        required_tags = requested_logic_tags(task, tuple(f.tag for f in facts))
        codec = LogicCodec((*required_tags, *tags), ("ns", "ss", "送墓时发动"))
        active_models = self.trainer.models if models is None else models
        active_encoder = self.trainer.encoder if encoder is None else encoder
        adapter = _SharedLogicAdapter(
            task,
            SimpleNamespace(models=active_models, encoder=active_encoder),
            codec,
            {r: 0 for r in ROLES},
            required_tags=required_tags,
        )
        binding = CatalogBindingAdapter(assets, fact_tags=facts)
        binding.semantic_catalog = catalog
        layer_adapter = ConstructionLayerAdapter(binding)

        def bind_fn(graph, task_, deck, *, partial=False):
            if not set(adapter.required_connector_kinds) <= {e.kind for e in graph.connectors}:
                raise ContractError("requested coarse connection is absent")
            result = binding.bind(graph, task_, deck, required_tags=adapter.required_tags, partial=partial)
            if result.proposal is None:
                raise ContractError("requested logic features cannot be bound: " + "; ".join(result.reasons))
            return result.proposal

        eff_qe = (
            self.quality_evidence_factory(binding.semantic_catalog, policy)
            if self.quality_evidence_factory is not None
            else self.quality_evidence
        )
        return {
            "session": session,
            "adapter": adapter,
            "binding": binding,
            "layer_adapter": layer_adapter,
            "bind_fn": bind_fn,
            "scopes": eff_scopes,
            "policy": policy,
            "reference": reference,
            "eff_qe": eff_qe,
        }

    def _run_cycle_iteration(
        self,
        components,
        assets,
        *,
        models,
        encoder,
        retrieval_limit=128,
        comparisons=None,
        max_slices=16,
    ):
        """Advance construction_cycle by one optimizer iteration and capture uncompressed Stage 3 outputs."""
        session = components["session"]
        adapter = components["adapter"]
        binding = components["binding"]
        layer_adapter = components["layer_adapter"]
        bind_fn = components["bind_fn"]
        eff_scopes = components["scopes"]
        policy = components["policy"]
        reference = components["reference"]
        eff_qe = components["eff_qe"]

        if models is not None:
            adapter.models = models
        if encoder is not None:
            adapter.deck_encoder = encoder
        adapter.last_selection.clear()

        opt_graph_binding = (
            session.task.goal["kind"] == "deck_constraints"
            and "route_goal" not in session.task.goal
            and getattr(assets, "rule_authority", None) != "locked_period_core"
        )
        eff_binding = binding if opt_graph_binding else bind_fn
        captured = []

        def on_stage3(payload):
            captured.append(payload)

        cycle_res = None
        for _ in range(max_slices):
            cycle_res = construction_cycle(
                session,
                assets,
                adapter.providers(),
                scopes=eff_scopes,
                models=models,
                encoder=encoder,
                binding_provider=eff_binding,
                text_reviewer=binding.reviewer,
                verifier=None,
                layer_adapter=layer_adapter,
                quality_criteria=policy,
                quality_reference=reference,
                quality_evidence=eff_qe,
                _reference_cache=self._reference_cache,
                recognition_provider=self.recognition_provider,
                recognition_mode=self.recognition_mode,
                retrieval_limit=retrieval_limit,
                _comparisons=comparisons,
                run_mode="slice",
                slice_seconds=3600.0,
                max_iterations=1,
                cb_authorized=False,
                basic_cb_provider=None,
                optional_graph_binding=opt_graph_binding,
                _on_stage3_complete=on_stage3,
            )
            if captured:
                break
            state = session.construction_progress or {}
            pending = bool(state.get("pending_quality") or state.get("pending_reference"))
            if not pending:
                break
        return (captured[-1] if captured else None), cycle_res

    def _evaluate_s5_gate(
        self,
        task,
        assets,
        fill_res,
        policy,
        reference,
        layer_adapter,
        graph,
        eff_qe,
        *,
        record_attempt=True,
    ):
        """Run S5 construction_gate against independent reference evaluation and record 3-stage hint."""
        pass_cfg = policy.get("pass") or {}
        mode = pass_cfg.get("mode")
        best_deck, best_quality = _best_candidate_from_fill(fill_res)
        best_layer = fill_res.get("layer_evaluation")
        if best_layer is None and best_deck is not None:
            for row in fill_res.get("learning_candidates") or ():
                if DeckParts.from_dict(row["deck"]) == best_deck:
                    best_layer = row.get("layer_evaluation")
                    break
        if best_deck is None or best_quality is None:
            return {
                "mode": mode,
                "reference_id": reference["reference_id"] if reference else None,
                "gate_status": "no_candidate",
                "gate_outcome": "not_evaluated",
                "gate_reasons": ["no_candidate"],
                "reference_hint": None,
            }

        ref_eval = self._ensure_reference_evaluation(
            task,
            layer_adapter,
            graph,
            policy,
            reference,
            quality_evidence=eff_qe,
        )
        if (
            self._gate_state is None
            or self._gate_state.get("quality_policy") != policy
            or self._gate_state.get("task_sha256") != task.sha256
        ):
            self._gate_state = {
                "schema_version": 3,
                "task_sha256": task.sha256,
                "logic_sha256": digest(graph.to_dict()),
                "quality_policy": deepcopy(policy),
                "iteration": 0,
                "candidate_version": 0,
                "reference_feedback": None,
            }
        if record_attempt:
            self._gate_state["iteration"] += 1
            self._gate_state["candidate_version"] += 1
            cand_ver = int(self._gate_state["candidate_version"])
        else:
            cand_ver = int(self._gate_state["candidate_version"]) + 1

        gate = construction_gate(
            task,
            best_deck,
            assets,
            best_layer,
            policy=policy,
            candidate_version=cand_ver,
            quality=best_quality,
            reference_quality=ref_eval,
            _comparisons=self._reference_comparisons,
            _reference_validated=(ref_eval is not None),
        )
        if ref_eval is not None:
            self._reference_comparisons.release_candidates(best_quality, ref_eval)

        hint = None
        consec = None
        if record_attempt:
            hint = record_reference_attempt(self._gate_state, gate)
            self.last_reference_hint = hint
            self.last_gate = gate
            consec = (self._gate_state.get("reference_feedback") or {}).get("consecutive_below_reference", 0)

        return self._format_s5_gate_summary(
            gate,
            best_quality,
            ref_eval,
            reference,
            policy,
            hint,
            self._gate_state.get("reference_feedback"),
        )

    def _fill_once(
        self,
        task,
        assets,
        *,
        scopes=None,
        role="build_goal",
        base=None,
        models=None,
        encoder=None,
        candidate_budget=5,
        retrieval_limit=128,
        review_slots=(),
        recognition_provider=None,
        recognition_mode="off",
        max_pending_steps=16,
    ):
        comp = self._build_cycle_components(task, assets, scopes=scopes, models=models, encoder=encoder)
        session = comp["session"]
        adapter = comp["adapter"]
        binding = comp["binding"]
        layer_adapter = comp["layer_adapter"]
        eff_scopes = comp["scopes"]
        policy = comp["policy"]
        reference = comp["reference"]
        eff_qe = comp["eff_qe"]

        if self.last_reference_hint is not None:
            session.record_feedback("coordinator", self.last_reference_hint["message"][:1024])
        provider_dict = adapter.providers()
        session.propose_logic("build_goal", provider_dict.get("build_goal"))
        if role == "build_optimizer":
            session.propose_logic("build_optimizer", provider_dict.get("build_optimizer"))

        pending = None
        fill_res = None
        for _ in range(max_pending_steps):
            fill_res = fill_with_existing(
                session,
                assets,
                role=role,
                base=base,
                models=models,
                encoder=encoder,
                binding_provider=binding,
                text_reviewer=binding.reviewer,
                scopes=eff_scopes,
                verifier=existing_goal_verifier,
                defer_engine=True,
                layer_adapter=layer_adapter,
                quality_policy=policy,
                quality_evidence=eff_qe,
                pending_quality=pending,
                recognition_provider=recognition_provider,
                recognition_mode=recognition_mode,
                retrieval_limit=retrieval_limit,
                initial_draft=(base is None),
                optional_graph_binding=(task.goal["kind"] == "deck_constraints" and "route_goal" not in task.goal),
                review_slots=review_slots,
            )
            if fill_res.get("selection_complete") is True or fill_res.get("pending_quality") is None:
                break
            pending = fill_res.get("pending_quality")
        return fill_res, policy, reference, layer_adapter, session.logic, eff_qe

    def collect_round_supervision(
        self,
        *,
        scopes=None,
        role=None,
        base=None,
        retrieval_limit=128,
        deduplicate=True,
        max_pairs=8,
        max_cycle_iterations=6,
        force_new_cycle=False,
    ):
        """Advance production construction_cycle by one iteration, check S5 gate, and extract pairs."""
        t0 = time.perf_counter()
        use_cycle = base is None and role is None
        cap = None
        cycle_res = None

        if use_cycle:
            need_fresh = force_new_cycle or self._cycle_session is None
            if not need_fresh and self._cycle_passed:
                cur_state = dict(self._cycle_session.construction_progress or {})
                if int(cur_state.get("iteration") or 0) < int(max_cycle_iterations):
                    cur_state["status"] = "optimizing"
                    cur_state["gate"] = None
                    cur_state.pop("initial_admission", None)
                    cur_state.pop("admission_mode", None)
                    self._cycle_session.construction_progress = cur_state
                    self._cycle_passed = False
                else:
                    need_fresh = True
            if need_fresh:
                if self._cycle_session is not None:
                    self.reset_cycle()
                comp = self._build_cycle_components(
                    self.task,
                    self.assets,
                    scopes=scopes,
                    models=self.trainer.models,
                    encoder=self.trainer.encoder,
                )
                self._cycle_session = comp["session"]
                self._cycle_adapter = comp["adapter"]
                self._cycle_binding = comp["binding"]
                self._cycle_layer_adapter = comp["layer_adapter"]
                self._cycle_bind_fn = comp["bind_fn"]
                self._cycle_scopes = comp["scopes"]
                self._cycle_policy = comp["policy"]
                self._cycle_reference = comp["reference"]
                self._cycle_qe = comp["eff_qe"]
            else:
                comp = {
                    "session": self._cycle_session,
                    "adapter": self._cycle_adapter,
                    "binding": self._cycle_binding,
                    "layer_adapter": self._cycle_layer_adapter,
                    "bind_fn": self._cycle_bind_fn,
                    "scopes": self._cycle_scopes,
                    "policy": self._cycle_policy,
                    "reference": self._cycle_reference,
                    "eff_qe": self._cycle_qe,
                }
            cap, cycle_res = self._run_cycle_iteration(
                comp,
                self.assets,
                models=self.trainer.models,
                encoder=self.trainer.encoder,
                retrieval_limit=retrieval_limit,
                comparisons=self._cycle_comparisons,
            )
            policy = comp["policy"]
            if cap is not None:
                stage_3 = cap["stage_3"]
                best_row = cap["best_row"]
                gate = cap["gate"]
                ref_eval = cap["reference"]
                ref_hint = cap["reference_hint"]
                ref_feedback = cap["reference_feedback"]
                cycle_state = cap["state"]
                self.last_reference_hint = ref_hint
                self.last_gate = gate
                s5_gate = self._format_s5_gate_summary(
                    gate,
                    best_row.get("quality_evaluation"),
                    ref_eval,
                    comp["reference"],
                    policy,
                    ref_hint,
                    ref_feedback,
                )
                best_deck = DeckParts.from_dict(best_row["deck"])
                best_quality = best_row.get("quality_evaluation")
                learning_candidates = list(stage_3.get("learning_candidates") or ())
                gen_trace = (stage_3.get("candidate_trace") or {}).get("generation") or {}
                eff_role = "build_optimizer"
                cycle_iter = cap["iteration"]
                initial_draft = cap["initial_draft"]
                generator_name = gen_trace.get("generator")
                cand_cursor = cycle_state.get("candidate_cursor")
                q_cursor = cycle_state.get("query_cursor")
                rev_slots_count = len(cycle_state.get("review_slots") or ())
                self._cycle_passed = bool((cycle_res or {}).get("construction_passed"))
                if gate.get("status") == "passed":
                    best_s, _ = _eval_score_and_dead(best_quality)
                    adm_s, _ = _eval_score_and_dead(self.best_admitted_quality)
                    if self.best_admitted_deck is None or (best_s is not None and (adm_s is None or best_s >= adm_s)):
                        self.best_admitted_deck = best_deck
                        self.best_admitted_quality = best_quality
                        self.best_handoff = self.candidate_handoff(best_deck, self.last_gate)
            else:
                learning_candidates = []
                best_deck = None
                best_quality = None
                gen_trace = {}
                eff_role = "build_optimizer"
                cycle_iter = None
                initial_draft = None
                generator_name = None
                cand_cursor = None
                q_cursor = None
                rev_slots_count = 0
                s5_gate = {
                    "mode": (policy.get("pass") or {}).get("mode"),
                    "reference_id": (comp["reference"] or {}).get("reference_id"),
                    "gate_status": "no_candidate",
                    "gate_outcome": "not_evaluated",
                    "gate_reasons": [str((cycle_res or {}).get("stop_reason") or "no_candidate")],
                    "reference_hint": None,
                }
        else:
            eff_base = base if base is not None else self.incumbent_deck
            eff_role = role or ("build_goal" if eff_base is None else "build_optimizer")
            fill_res, policy, reference, layer_adapter, graph, eff_qe = self._fill_once(
                self.task,
                self.assets,
                scopes=scopes,
                role=eff_role,
                base=eff_base,
                models=self.trainer.models,
                encoder=self.trainer.encoder,
                retrieval_limit=retrieval_limit,
                recognition_provider=self.recognition_provider,
                recognition_mode=self.recognition_mode,
            )
            s5_gate = self._evaluate_s5_gate(
                self.task,
                self.assets,
                fill_res,
                policy,
                reference,
                layer_adapter,
                graph,
                eff_qe,
                record_attempt=True,
            )
            learning_candidates = list(fill_res.get("learning_candidates") or ())
            best_deck, best_quality = _best_candidate_from_fill(fill_res)
            gen_trace = (fill_res.get("candidate_trace") or {}).get("generation") or {}
            cycle_iter = None
            initial_draft = eff_base is None
            generator_name = gen_trace.get("generator")
            cand_cursor = None
            q_cursor = None
            rev_slots_count = 0
            if s5_gate.get("gate_status") == "passed" and best_deck is not None:
                best_s, _ = _eval_score_and_dead(best_quality)
                adm_s, _ = _eval_score_and_dead(self.best_admitted_quality)
                if self.best_admitted_deck is None or (best_s is not None and (adm_s is None or best_s >= adm_s)):
                    self.best_admitted_deck = best_deck
                    self.best_admitted_quality = best_quality
                    self.best_handoff = self.candidate_handoff(best_deck, self.last_gate)

        for row in learning_candidates:
            cand_deck = DeckParts.from_dict(row["deck"])
            cand_sha = digest(cand_deck.to_dict())
            cand_qual = row.get("quality_evaluation")
            cand_score, _ = _eval_score_and_dead(cand_qual)
            self.candidate_archive[cand_sha] = {
                "deck": cand_deck,
                "quality": cand_qual,
                "score": float(cand_score) if cand_score is not None else None,
            }

        all_pairs = candidate_pairs(self.task, learning_candidates) if learning_candidates else []
        fresh_pairs = []
        fresh_keys = []
        pair_cap = max(1, int(max_pairs))
        for pair in all_pairs:
            validate_pair(self.task, pair)
            key = _pair_dedup_key(pair)
            if deduplicate and key in self.seen_pair_keys:
                continue
            fresh_pairs.append(pair)
            fresh_keys.append(key)
            if len(fresh_pairs) >= pair_cap:
                break

        if deduplicate and not use_cycle and (base is not None or self.incumbent_deck is not None) and not fresh_pairs:
            ref_base = base if base is not None else self.incumbent_deck
            self.exhausted_base_shas.add(digest(ref_base.to_dict()))

        goals = []
        seen_goal_decks = set()
        for row in learning_candidates:
            deck = DeckParts.from_dict(row["deck"])
            d_sha = digest(deck.to_dict())
            if d_sha in seen_goal_decks:
                continue
            seen_goal_decks.add(d_sha)
            ev = proof(self.task, deck, self.assets)
            goals.append({
                "deck": deck.to_dict(),
                "label": 1.0,
                "source": "pinned_catalog_constraint_check",
                "evidence": ev,
            })
            bad = DeckParts(deck.main[:-1], deck.extra, deck.side)
            try:
                self.assets.validate(self.task, bad)
            except ContractError:
                goals.append({
                    "deck": bad.to_dict(),
                    "label": 0.0,
                    "source": "explicit_hard_constraint_failure",
                    "evidence": {"status": "hard_constraint_failure", "reason": "main size differs from task"},
                })
            if len(goals) >= 14:
                break

        fallback_base = base if base is not None else self.incumbent_deck
        if not goals and fallback_base is not None:
            ev = proof(self.task, fallback_base, self.assets)
            goals.append({"deck": fallback_base.to_dict(), "label": 1.0, "source": "pinned_catalog_constraint_check", "evidence": ev})
            bad = DeckParts(fallback_base.main[:-1], fallback_base.extra, fallback_base.side)
            try:
                self.assets.validate(self.task, bad)
            except ContractError:
                goals.append({
                    "deck": bad.to_dict(),
                    "label": 0.0,
                    "source": "explicit_hard_constraint_failure",
                    "evidence": {"status": "hard_constraint_failure", "reason": "main size differs from task"},
                })

        best_score, best_dead = _eval_score_and_dead(best_quality)
        if best_deck is not None:
            inc_score, _ = _eval_score_and_dead(self.incumbent_quality)
            if self.incumbent_deck is None or (best_score is not None and (inc_score is None or best_score >= inc_score)):
                self.incumbent_deck = best_deck
                self.incumbent_quality = best_quality

        data = None
        if goals:
            data = {
                "source": SEMANTIC_SOURCE,
                "purpose": "train",
                "task_sha256": self.task.sha256,
                "goals": goals[:16],
                "pairs": fresh_pairs[:8],
                "unknown_routes_used_as_negative": False,
                "competitive_quality_labels": False,
                "public_effect_receipts": self.assets.effect_receipts(self.task),
            }
            data["supervision_sha256"] = digest(supervision_projection(data))
            validate_semantic(self.task, self.assets, data, for_training=False)

        elapsed = time.perf_counter() - t0
        info = {
            "role": eff_role,
            "cycle_index": self._cycle_index,
            "cycle_iteration": cycle_iter,
            "initial_draft": initial_draft,
            "generator": generator_name,
            "candidate_cursor": cand_cursor,
            "query_cursor": q_cursor,
            "review_slots_count": rev_slots_count,
            "scoring_profile": self.scoring_profile,
            "policy_source": policy.get("source"),
            "learning_candidates_count": len(learning_candidates),
            "strict_pair_count": len(all_pairs),
            "new_pair_count": len(fresh_pairs),
            "pair_keys": fresh_keys,
            "extra_pairs": fresh_pairs[8:],
            "goals_count": len(goals[:16]),
            "best_score": best_score,
            "best_dead_slots": best_dead,
            "s5_gate": s5_gate,
            "generation_candidate_pool": gen_trace.get("candidate_pool"),
            "generation_supplement": gen_trace.get("axis_cognition_supplement"),
            "recognition_stats": dict(self.recognition_provider.stats) if self.recognition_provider is not None else None,
            "collect_seconds": round(elapsed, 4),
        }
        return data, info

    def update_from_round(
        self,
        data,
        *,
        pair_keys=(),
        data_index,
        dataset_id="standalone-construction-train",
        artifact_id=None,
        extra_pairs=(),
    ):
        """Admit supervision into DataIndex and apply paired AdamW updates to both Construction models."""
        all_pairs = list((data or {}).get("pairs") or ()) + list(extra_pairs or ())
        if data is None or not all_pairs:
            return {
                "status": "no_new_strict_quality_pairs",
                "updated": False,
                "updates": dict(self.trainer.updates),
                "step_receipts": [],
            }
        try:
            data_index.dataset(dataset_id)
        except ContractError:
            data_index.freeze({
                "dataset_id": dataset_id,
                "experiment_id": "standalone-construction-order06",
                "purpose": "train",
                "family": "construction",
                "versions": self.task.environment["versions"],
                "opponents": [],
                "task_sha256": self.task.sha256,
            })

        chunks = [all_pairs[i : i + 8] for i in range(0, len(all_pairs), 8)]
        base_art_id = artifact_id or ("standalone-round-" + str(self.round_cursor) + "-" + digest(data)[:16])
        step_receipts = []
        artifact_ids = []
        for idx, chunk in enumerate(chunks):
            if len(chunks) == 1 and not extra_pairs:
                chunk_data = data
                art_id = base_art_id
            else:
                chunk_data = deepcopy(data)
                chunk_data["pairs"] = chunk
                chunk_data["supervision_sha256"] = digest(supervision_projection(chunk_data))
                validate_semantic(self.task, self.assets, chunk_data, for_training=False)
                art_id = f"{base_art_id}-c{idx}"
            data_index.ingest_construction(dataset_id, art_id, self.task, self.assets, chunk_data, seeds=())
            admission = data_index.admit_construction(art_id, self.task, chunk_data)
            step_receipts.extend(self.trainer.step(chunk_data, data_admission=admission))
            self.round_cursor += 1
            self.last_binding = binding_for(self.task, self.assets, chunk_data)
            artifact_ids.append(art_id)

        self.seen_pair_keys.update(pair_keys or [_pair_dedup_key(p) for p in all_pairs])
        record = {
            "status": "updated",
            "updated": True,
            "round": self.round_cursor,
            "artifact_id": artifact_ids[0] if len(artifact_ids) == 1 else artifact_ids,
            "chunks_applied": len(chunks),
            "updates": dict(self.trainer.updates),
            "step_receipts": step_receipts,
        }
        self.history.append(record)
        return record

    def candidate_handoff(self, deck, gate):
        """Freeze the producer's exact Gate, candidate and evaluating model identities."""
        if (gate.get("task_sha256") != self.task.sha256
                or gate.get("deck_sha256") != digest(deck.to_dict())
                or type(gate.get("candidate_version")) is not int or gate["candidate_version"] < 1):
            raise ContractError("construction Gate belongs to a different candidate")
        return {"schema": "construction-handoff-v1", "task": self.task.to_dict(),
                "deck": deck.to_dict(), "construction_gate": deepcopy(gate),
                "build_models": {r: parameter_digest(self.trainer.models[r]) for r in ROLES},
                "scoring_profile": self.scoring_profile, "recognition_mode": self.recognition_mode,
                "recognition_release": getattr(self.recognition_provider, "release_id", None)}

    def reassess_published_deck(self, deck, *, reference_id, candidate_version):
        """Issue a fresh S5 receipt for a frozen inventory with the current period rules."""
        from .construction_layer_flow import normalize_function_uses
        from .construction_quality import evaluate_functional_quality

        policy, reference = host_construction_quality(
            self.task, period_id=self.assets.period_id, reference_id=reference_id,
            catalog=self.catalog, scoring_profile=self.scoring_profile)
        if reference is None:
            raise ContractError("published deck reassessment requires its independent reference")

        def evaluate(inventory):
            layer = {"axis": {"task": self.task.to_dict(), "inventory": inventory.to_dict(), "logic": None}}
            facts = normalize_function_uses(self.task, inventory, self.catalog, policy=policy)
            return layer, evaluate_functional_quality(layer, policy=policy, facts=facts)

        layer, quality = evaluate(deck)
        _, ref_quality = evaluate(DeckParts.from_dict(reference["deck"]))
        gate = construction_gate(self.task, deck, self.assets, layer, policy=policy,
                                 candidate_version=candidate_version, quality=quality,
                                 reference_quality=ref_quality)
        return self.candidate_handoff(deck, gate)

    def save_standalone_checkpoint(self, directory, checkpoint_id):
        """Save paired weights, optimizers, schedulers, RNGs, and standalone deduplication state."""
        if self.last_binding is None:
            raise ContractError("standalone checkpoint requires at least one completed update binding")
        directory = Path(directory)
        weights_path = save_checkpoint(self.trainer, directory, checkpoint_id, self.last_binding, allow_initial=False)
        sidecar = {
            "schema_version": 1,
            "checkpoint_id": checkpoint_id,
            "binding": self.last_binding,
            "scoring_profile": self.scoring_profile,
            "recognition_mode": self.recognition_mode,
            "round_cursor": self.round_cursor,
            "cycle_index": self._cycle_index,
            "seen_pair_keys": sorted(self.seen_pair_keys),
            "exhausted_base_shas": sorted(self.exhausted_base_shas),
            "last_reference_hint": self.last_reference_hint,
            "reference_feedback": (self._gate_state or {}).get("reference_feedback"),
            "reference_meta": self._reference_meta,
            "construction_request": self.construction_request,
            "incumbent_deck": self.incumbent_deck.to_dict() if self.incumbent_deck is not None else None,
            "best_handoff": self.best_handoff,
            "best_admitted_score": _eval_score_and_dead(self.best_admitted_quality)[0],
            "best_admitted_deck": self.best_admitted_deck.to_dict() if self.best_admitted_deck is not None else None,
            "history": self.history,
            "model_hashes": {r: parameter_digest(self.trainer.models[r]) for r in ROLES},
        }
        state_path = directory / f"{checkpoint_id}.state.json"
        state_path.write_text(canonical_json(sidecar) + "\n", encoding="utf-8")
        return weights_path, state_path

    @classmethod
    def load_standalone_checkpoint(
        cls,
        directory,
        checkpoint_id,
        assets,
        *,
        device=None,
        recognition_provider=None,
        reference_cache_dir=None,
    ):
        directory = Path(directory)
        sidecar = read_json(directory / f"{checkpoint_id}.state.json")
        trainer = load_checkpoint(
            directory / f"{checkpoint_id}.weights",
            assets,
            sidecar["binding"],
            allow_initial=False,
            device=device,
        )
        obj = cls(
            trainer.task,
            assets,
            scoring_profile=sidecar["scoring_profile"],
            recognition_provider=recognition_provider,
            recognition_mode=sidecar["recognition_mode"],
            construction_request=sidecar.get("construction_request"),
            reference_cache_dir=reference_cache_dir,
            _trainer=trainer,
        )
        obj.last_binding = sidecar["binding"]
        obj.round_cursor = int(sidecar["round_cursor"])
        obj._cycle_index = int(sidecar.get("cycle_index") or 0)
        obj.seen_pair_keys = set(sidecar["seen_pair_keys"])
        obj.exhausted_base_shas = set(sidecar.get("exhausted_base_shas") or ())
        obj.last_reference_hint = sidecar.get("last_reference_hint")
        obj._reference_meta = sidecar.get("reference_meta")
        obj.incumbent_deck = DeckParts.from_dict(sidecar["incumbent_deck"]) if sidecar.get("incumbent_deck") else None
        obj.best_admitted_deck = (
            DeckParts.from_dict(sidecar["best_admitted_deck"]) if sidecar.get("best_admitted_deck") else None
        )
        obj.best_handoff = sidecar.get("best_handoff")
        if obj.best_handoff is not None and (obj.best_admitted_deck is None or
                obj.best_handoff["deck"] != obj.best_admitted_deck.to_dict() or
                digest(obj.best_handoff["task"]) != obj.task.sha256):
            raise ContractError("checkpoint handoff differs from the selected candidate")
        if sidecar.get("best_admitted_score") is not None:
            obj.best_admitted_quality = {"score": {"value": sidecar["best_admitted_score"]}}
        obj.history = list(sidecar.get("history") or ())
        return obj

    def export_portable_weights(self, path, *, metadata=None):
        """Export cross-host weights bound to catalog/banlist/scripts hashes (safe across WSL/Colab)."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        resources = self.assets.receipt["resources"]
        payload = {
            "schema_version": 1,
            "kind": "construction-standalone-portable",
            "model_config": asdict(self.config.model),
            "task": self.task.to_dict(),
            "vocabulary_sha256": self.trainer.encoder.vocabulary_sha256,
            "updates": dict(self.trainer.updates),
            "round_cursor": int(self.round_cursor),
            "scoring_profile": self.scoring_profile,
            "recognition_mode": self.recognition_mode,
            "source_commits": dict(self.assets.receipt.get("source_commits") or {}),
            "catalog_sha256": resources.get("cards"),
            "banlist_sha256": resources.get("banlist"),
            "scripts_sha256": resources.get("scripts"),
            "models": {
                r: {k: v.detach().cpu() for k, v in self.trainer.models[r].state_dict().items()}
                for r in ROLES
            },
            "model_hashes": {r: parameter_digest(self.trainer.models[r]) for r in ROLES},
            "construction_request": self.construction_request,
            "incumbent_deck": self.incumbent_deck.to_dict() if self.incumbent_deck is not None else None,
            "metadata": dict(metadata or {}),
        }
        tmp_path = target.with_name(target.name + ".tmp")
        with tmp_path.open("wb") as handle:
            torch.save(payload, handle)
        os.replace(tmp_path, target)
        return target

    @classmethod
    def load_portable_weights(
        cls,
        path,
        assets,
        *,
        device="cpu",
        recognition_provider=None,
        recognition_mode=None,
    ):
        """Load cross-host weights after verifying asset receipts, vocabulary, and model digests."""
        payload = torch.load(Path(path), map_location="cpu", weights_only=True)
        if not isinstance(payload, dict) or payload.get("kind") != "construction-standalone-portable":
            raise ContractError("invalid portable standalone construction weights file")
        resources = assets.receipt["resources"]
        if (
            payload.get("source_commits") != (assets.receipt.get("source_commits") or {})
            or payload.get("catalog_sha256") != resources.get("cards")
            or payload.get("banlist_sha256") != resources.get("banlist")
            or payload.get("scripts_sha256") != resources.get("scripts")
        ):
            raise ContractError("portable weights asset receipt mismatch")
        model_cfg = BuildModelConfig(**payload["model_config"])
        task = BuildTask.from_dict(payload["task"])
        eff_mode = recognition_mode or payload.get("recognition_mode") or "off"
        obj = cls(
            task,
            assets,
            config=model_cfg,
            device=device,
            scoring_profile=payload.get("scoring_profile") or "v11p",
            recognition_provider=recognition_provider,
            recognition_mode=eff_mode,
            construction_request=payload.get("construction_request"),
        )
        if obj.trainer.encoder.vocabulary_sha256 != payload.get("vocabulary_sha256"):
            raise ContractError("portable weights vocabulary checksum differs")
        for role in ROLES:
            obj.trainer.models[role].load_state_dict(payload["models"][role], strict=True)
            if parameter_digest(obj.trainer.models[role]) != payload["model_hashes"][role]:
                raise ContractError("portable weights model checksum differs")
        obj.trainer.updates = {r: int(payload["updates"][r]) for r in ROLES}
        obj.trainer.batch_cursor = min(obj.trainer.updates.values()) if obj.trainer.updates else 0
        obj.round_cursor = int(payload.get("round_cursor") or 0)
        obj.incumbent_deck = DeckParts.from_dict(payload["incumbent_deck"]) if payload.get("incumbent_deck") else None
        return obj

    def evaluate_pairwise_accuracy(self, pairs, *, task=None, models=None):
        """Measure build_optimizer ranking accuracy, margin, and softplus loss on strict pairs."""
        pair_list = list(pairs or ())
        if not pair_list:
            return {
                "pair_count": 0,
                "correct": 0,
                "accuracy": None,
                "mean_margin": None,
                "mean_softplus_loss": None,
            }
        target_task = task or self.task
        target_models = models or self.trainer.models
        opt_model = target_models["build_optimizer"]
        was_training = opt_model.training
        opt_model.eval()
        correct = 0
        margins = []
        losses = []
        try:
            with torch.no_grad():
                for i in range(0, len(pair_list), 16):
                    chunk = pair_list[i : i + 16]
                    decks = [
                        DeckParts.from_dict(pair[part])
                        for pair in chunk
                        for part in ("better", "worse")
                    ]
                    batch = self.trainer.encoder.batch(target_task, decks, device=self.trainer.device)
                    scores = opt_model(batch).reshape(-1, 2)
                    diff = scores[:, 0] - scores[:, 1]
                    loss_vec = F.softplus(scores[:, 1] - scores[:, 0])
                    correct += int((diff > 0).sum().item())
                    margins.extend(float(x) for x in diff.detach().cpu().tolist())
                    losses.extend(float(x) for x in loss_vec.detach().cpu().tolist())
        finally:
            opt_model.train(was_training)
        n = len(pair_list)
        return {
            "pair_count": n,
            "correct": correct,
            "accuracy": round(correct / n, 6),
            "mean_margin": round(sum(margins) / n, 6),
            "mean_softplus_loss": round(sum(losses) / n, 6),
        }

    def evaluate_held_out(
        self,
        eval_task=None,
        eval_assets=None,
        *,
        scopes=None,
        base=None,
        retrieval_limit=128,
    ):
        """Compare trained Construction rankers vs unranked deterministic proposals on frozen inputs."""
        target_task = eval_task or self.task
        target_assets = eval_assets or self.assets

        if base is None:
            t0 = time.perf_counter()
            m_comp = self._build_cycle_components(
                target_task,
                target_assets,
                scopes=scopes,
                models=self.trainer.models,
                encoder=self.trainer.encoder,
            )
            m_cap, _ = self._run_cycle_iteration(
                m_comp,
                target_assets,
                models=self.trainer.models,
                encoder=self.trainer.encoder,
                retrieval_limit=retrieval_limit,
                comparisons=EvaluationComparisons(),
            )
            model_seconds = round(time.perf_counter() - t0, 4)

            t1 = time.perf_counter()
            b_comp = self._build_cycle_components(
                target_task,
                target_assets,
                scopes=scopes,
                models=None,
                encoder=None,
            )
            b_cap, _ = self._run_cycle_iteration(
                b_comp,
                target_assets,
                models=None,
                encoder=None,
                retrieval_limit=retrieval_limit,
                comparisons=EvaluationComparisons(),
            )
            base_seconds = round(time.perf_counter() - t1, 4)

            m_qual = ((m_cap or {}).get("best_row") or {}).get("quality_evaluation")
            b_qual = ((b_cap or {}).get("best_row") or {}).get("quality_evaluation")
            m_score, m_dead = _eval_score_and_dead(m_qual)
            b_score, b_dead = _eval_score_and_dead(b_qual)
            m_gate = (
                self._format_s5_gate_summary(
                    m_cap["gate"],
                    m_qual,
                    m_cap["reference"],
                    m_comp["reference"],
                    m_comp["policy"],
                    m_cap["reference_hint"],
                    m_cap["reference_feedback"],
                )
                if m_cap is not None
                else None
            )
            b_gate = (
                self._format_s5_gate_summary(
                    b_cap["gate"],
                    b_qual,
                    b_cap["reference"],
                    b_comp["reference"],
                    b_comp["policy"],
                    b_cap["reference_hint"],
                    b_cap["reference_feedback"],
                )
                if b_cap is not None
                else None
            )
            m_cands = len(((m_cap or {}).get("stage_3") or {}).get("learning_candidates") or ())
            b_cands = len(((b_cap or {}).get("stage_3") or {}).get("learning_candidates") or ())
        else:
            t0 = time.perf_counter()
            model_res, m_policy, m_ref, m_la, m_graph, m_qe = self._fill_once(
                target_task,
                target_assets,
                scopes=scopes,
                role="build_optimizer",
                base=base,
                models=self.trainer.models,
                encoder=self.trainer.encoder,
                retrieval_limit=retrieval_limit,
                recognition_provider=self.recognition_provider,
                recognition_mode=self.recognition_mode,
            )
            model_seconds = round(time.perf_counter() - t0, 4)

            t1 = time.perf_counter()
            base_res, b_policy, b_ref, b_la, b_graph, b_qe = self._fill_once(
                target_task,
                target_assets,
                scopes=scopes,
                role="build_optimizer",
                base=base,
                models=None,
                encoder=None,
                retrieval_limit=retrieval_limit,
                recognition_provider=self.recognition_provider,
                recognition_mode=self.recognition_mode,
            )
            base_seconds = round(time.perf_counter() - t1, 4)

            _, m_qual = _best_candidate_from_fill(model_res)
            _, b_qual = _best_candidate_from_fill(base_res)
            m_score, m_dead = _eval_score_and_dead(m_qual)
            b_score, b_dead = _eval_score_and_dead(b_qual)
            m_gate = self._evaluate_s5_gate(
                target_task, target_assets, model_res, m_policy, m_ref, m_la, m_graph, m_qe, record_attempt=False
            )
            b_gate = self._evaluate_s5_gate(
                target_task, target_assets, base_res, b_policy, b_ref, b_la, b_graph, b_qe, record_attempt=False
            )
            m_cands = len(model_res.get("learning_candidates") or ())
            b_cands = len(base_res.get("learning_candidates") or ())

        score_delta = (
            round(float(m_score) - float(b_score), 6)
            if (m_score is not None and b_score is not None)
            else None
        )
        return {
            "task_sha256": target_task.sha256,
            "scoring_profile": self.scoring_profile,
            "model_best_score": m_score,
            "baseline_best_score": b_score,
            "score_delta": score_delta,
            "model_dead_slots": m_dead,
            "baseline_dead_slots": b_dead,
            "model_s5_gate": m_gate,
            "baseline_s5_gate": b_gate,
            "model_elapsed_seconds": model_seconds,
            "baseline_elapsed_seconds": base_seconds,
            "model_candidates": m_cands,
            "baseline_candidates": b_cands,
        }
