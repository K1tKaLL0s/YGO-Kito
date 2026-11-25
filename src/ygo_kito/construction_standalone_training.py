"""Standalone dual-model construction training (Orders 06/07/12 + v11p + D4 Dual-Pool).

Trains independent build_goal and build_optimizer Transformer rankers strictly
on same-task static quality preferences without invoking CB, Duel, or Coordinator
training loops.
"""
from copy import deepcopy
from pathlib import Path
import time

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
from .construction_effect_blocks import logic_vocabulary, requested_logic_tags
from .construction_fill import _review_slots, existing_goal_verifier, fill_with_existing
from .construction_layer_flow import ConstructionLayerAdapter
from .construction_learning import candidate_pairs, validate_pair
from .construction_logic import ConstructionSession, LogicTag, ThemeScope, declared_theme_scopes
from .construction_model import LogicCodec
from .construction_progress import host_construction_quality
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
    if isinstance(idx, int) and 0 <= idx < len(learning):
        row = learning[idx]
        return DeckParts.from_dict(row["deck"]), row.get("quality_evaluation")
    if isinstance(idx, int) and 0 <= idx < len(attempts):
        deck = DeckParts.from_dict(attempts[idx]["best_deck"])
        for row in learning:
            if DeckParts.from_dict(row["deck"]) == deck:
                return deck, row.get("quality_evaluation")
        return deck, fill_result.get("quality_evaluation")
    best_raw = fill_result.get("best_deck")
    if best_raw:
        return (best_raw if isinstance(best_raw, DeckParts) else DeckParts.from_dict(best_raw)), fill_result.get("quality_evaluation")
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
    evals = (pair.get("evidence") or {}).get("evaluations") or {}
    eval_ids = sorted(str(v.get("evaluation_id") or "") for v in evals.values() if isinstance(v, dict))
    if len(eval_ids) == 2 and all(eval_ids):
        return "|".join(eval_ids)
    return "|".join(sorted((digest(pair["better"]), digest(pair["worse"]))))


def build_period_theme_task(assets, *, setcode=0x181, sizes=None, candidate_budget=5):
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
    raw = {
        "schema_version": 4,
        "task_id": "formal-standalone-" + digest({"setcode": int(setcode), "period": env.get("environment_id"), "pool_sha": digest(pool)})[:16],
        "source": "user_provided",
        "environment": env,
        "goal": goal,
        "sizes": deck_sizes,
        "pool": pool,
        "requirements": [],
        "annotations": [],
        "candidate_budget": int(candidate_budget),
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
        self.last_binding = None

    def _theme_id(self, scopes):
        for s in scopes:
            if s.field == "setcode":
                return f"setcode-{format(s.value, 'x')}"
        return None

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
        from .autonomous_construction import _SharedLogicAdapter
        from .build_intent import IntentClassification

        eff_scopes = declared_theme_scopes(task) if scopes is None else tuple(scopes)
        catalog = self.catalog if assets is self.assets else MechanismCatalog(assets, task.pool)
        policy, _ = host_construction_quality(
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
        session = ConstructionSession(f"Standalone construction training {task.task_id}", task)
        session.classification = IntentClassification(
            "narrow" if eff_scopes else "broad",
            1.0,
            tuple(s.term for s in eff_scopes),
            reasons=("standalone_construction_training",),
        )
        codec = LogicCodec((*tags, *(f.tag for f in facts)), ("ns", "ss", "送墓时发动"))
        active_models = self.trainer.models if models is None else models
        active_encoder = self.trainer.encoder if encoder is None else encoder
        from types import SimpleNamespace

        adapter = _SharedLogicAdapter(
            task,
            SimpleNamespace(models=active_models, encoder=active_encoder),
            codec,
            {r: 0 for r in ROLES},
            required_tags=requested_logic_tags(task, tuple(f.tag for f in facts)),
        )
        binding = CatalogBindingAdapter(assets, fact_tags=facts)
        layer_adapter = ConstructionLayerAdapter(binding)
        provider_dict = adapter.providers()
        session.propose_logic("build_goal", provider_dict.get("build_goal"))
        if role == "build_optimizer":
            session.propose_logic("build_optimizer", provider_dict.get("build_optimizer"))
        eff_qe = (
            self.quality_evidence_factory(binding.semantic_catalog, policy)
            if self.quality_evidence_factory is not None
            else self.quality_evidence
        )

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
        return fill_res, policy

    def collect_round_supervision(
        self,
        *,
        scopes=None,
        role=None,
        base=None,
        retrieval_limit=128,
        deduplicate=True,
    ):
        """Generate legal candidates, evaluate under v11p + D4, and extract validated pairs."""
        t0 = time.perf_counter()
        eff_base = base if base is not None else self.incumbent_deck
        eff_role = role or ("build_goal" if eff_base is None else "build_optimizer")
        rev_slots = ()
        if eff_base is not None and self.incumbent_quality is not None:
            rev_slots = tuple(_review_slots(eff_base, self.incumbent_quality))

        fill_res, policy = self._fill_once(
            self.task,
            self.assets,
            scopes=scopes,
            role=eff_role,
            base=eff_base,
            models=self.trainer.models,
            encoder=self.trainer.encoder,
            retrieval_limit=retrieval_limit,
            review_slots=rev_slots,
            recognition_provider=self.recognition_provider,
            recognition_mode=self.recognition_mode,
        )
        learning_candidates = list(fill_res.get("learning_candidates") or ())
        all_pairs = candidate_pairs(self.task, learning_candidates) if learning_candidates else []
        fresh_pairs = []
        fresh_keys = []
        for pair in all_pairs:
            validate_pair(self.task, pair)
            key = _pair_dedup_key(pair)
            if deduplicate and key in self.seen_pair_keys:
                continue
            fresh_pairs.append(pair)
            fresh_keys.append(key)
            if len(fresh_pairs) >= 8:
                break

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

        if not goals and eff_base is not None:
            ev = proof(self.task, eff_base, self.assets)
            goals.append({"deck": eff_base.to_dict(), "label": 1.0, "source": "pinned_catalog_constraint_check", "evidence": ev})
            bad = DeckParts(eff_base.main[:-1], eff_base.extra, eff_base.side)
            try:
                self.assets.validate(self.task, bad)
            except ContractError:
                goals.append({
                    "deck": bad.to_dict(),
                    "label": 0.0,
                    "source": "explicit_hard_constraint_failure",
                    "evidence": {"status": "hard_constraint_failure", "reason": "main size differs from task"},
                })

        best_deck, best_quality = _best_candidate_from_fill(fill_res)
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
        gen_trace = (fill_res.get("candidate_trace") or {}).get("generation") or {}
        info = {
            "role": eff_role,
            "scoring_profile": self.scoring_profile,
            "policy_source": policy.get("source"),
            "learning_candidates_count": len(learning_candidates),
            "strict_pair_count": len(all_pairs),
            "new_pair_count": len(fresh_pairs),
            "pair_keys": fresh_keys,
            "goals_count": len(goals[:16]),
            "best_score": best_score,
            "best_dead_slots": best_dead,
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
    ):
        """Admit supervision into DataIndex and apply paired AdamW updates to both Construction models."""
        if data is None or not data.get("pairs"):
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

        art_id = artifact_id or ("standalone-round-" + str(self.round_cursor) + "-" + digest(data)[:16])
        data_index.ingest_construction(dataset_id, art_id, self.task, self.assets, data, seeds=())
        admission = data_index.admit_construction(art_id, self.task, data)
        step_receipts = self.trainer.step(data, data_admission=admission)
        self.seen_pair_keys.update(pair_keys or [_pair_dedup_key(p) for p in data["pairs"]])
        self.round_cursor += 1
        self.last_binding = binding_for(self.task, self.assets, data)
        record = {
            "status": "updated",
            "updated": True,
            "round": self.round_cursor,
            "artifact_id": art_id,
            "updates": dict(self.trainer.updates),
            "step_receipts": step_receipts,
        }
        self.history.append(record)
        return record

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
            "seen_pair_keys": sorted(self.seen_pair_keys),
            "incumbent_deck": self.incumbent_deck.to_dict() if self.incumbent_deck is not None else None,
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
            _trainer=trainer,
        )
        obj.last_binding = sidecar["binding"]
        obj.round_cursor = int(sidecar["round_cursor"])
        obj.seen_pair_keys = set(sidecar["seen_pair_keys"])
        obj.incumbent_deck = DeckParts.from_dict(sidecar["incumbent_deck"]) if sidecar.get("incumbent_deck") else None
        obj.history = list(sidecar.get("history") or ())
        return obj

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
        role = "build_goal" if base is None else "build_optimizer"

        t0 = time.perf_counter()
        model_res, _ = self._fill_once(
            target_task,
            target_assets,
            scopes=scopes,
            role=role,
            base=base,
            models=self.trainer.models,
            encoder=self.trainer.encoder,
            retrieval_limit=retrieval_limit,
            recognition_provider=self.recognition_provider,
            recognition_mode=self.recognition_mode,
        )
        model_seconds = round(time.perf_counter() - t0, 4)

        t1 = time.perf_counter()
        base_res, _ = self._fill_once(
            target_task,
            target_assets,
            scopes=scopes,
            role=role,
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
            "model_elapsed_seconds": model_seconds,
            "baseline_elapsed_seconds": base_seconds,
            "model_candidates": len(model_res.get("learning_candidates") or ()),
            "baseline_candidates": len(base_res.get("learning_candidates") or ()),
        }
