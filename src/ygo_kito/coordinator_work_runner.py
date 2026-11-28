"""Explicit host execution for coordinator work that may outlive an RPC call."""

import math
import time

from .build_contracts import BuildTask, DeckParts, digest
from .coordinator_work import WorkGoals
from .proof_visibility import without_private_selection_key
from .validation import ContractError, fields


def construct(host, execution_id, backend, binding, *, resume=False, work_seconds=None):
    if work_seconds is not None and (type(work_seconds) not in (int, float)
                                     or not math.isfinite(work_seconds) or work_seconds <= 0):
        raise ContractError("construction work seconds must be positive and finite")
    work = WorkGoals(host)
    receipt, _ = work.reserve_host(execution_id, "construction_build", binding)
    if receipt["status"] != "running":
        return receipt
    started = time.monotonic()
    pause_at = started + work_seconds if work_seconds is not None else None
    subject = receipt["task"]["subject"]
    progress = backend.start(subject, execution_id)
    session_id = progress["session_id"]
    revision = progress["revision"]
    if (resume and not progress["active"] and progress["status"] == "paused"):
        continuation_id = "continue-" + digest([execution_id, revision])[:40]
        progress = backend.continue_session({"session_id": session_id, "revision": revision}, continuation_id)
    while progress["active"]:
        if pause_at is not None and time.monotonic() >= pause_at:
            progress = backend.cancel({"session_id": session_id, "attempt": progress["attempt"]})
            pause_at = None
            continue
        time.sleep(.1)
        progress = backend.progress({"session_id": session_id})
    if progress["task_sha256"] != BuildTask.from_dict(subject["task"]).sha256:
        raise ContractError("construction checkpoint belongs to another task")
    if progress["status"] == "paused":
        return dict(receipt, construction_progress=progress)
    status = "waiting_evidence"
    if progress["status"] != "finished":
        status = "needs_inspection"
    elif progress.get("construction_passed") is True and progress.get("candidate") is not None:
        status = "completed"
    return work.finish_host(execution_id, status, dict(progress, observed_seconds=time.monotonic() - started))


def check_route(host, execution_id, source, assets_factory, *, resource_binding, run_native=False, cb_seconds=20.):
    released = source.get("schema") == "construction-handoff-v1"
    release = getattr(host, "release", None)
    if released:
        if release is None or not run_native:
            raise ContractError("published handoff requires its configured host and basic CB executor")
        task, deck = release.check_handoff(source)
    else:
        required = {"task", "deck", "construction_gate", "seconds"} if run_native else {"task", "deck", "inference"}
        fields(source, required)
        task, deck = BuildTask.from_dict(source["task"]), DeckParts.from_dict(source["deck"])
    subject = {"task_sha256": task.sha256, "deck_sha256": digest(deck.to_dict()), "input_sha256": digest(source)}
    if run_native:
        seconds = cb_seconds if released else source["seconds"]
        if host.source != "real_engine" or type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= 120:
            raise ContractError("native route checking requires real locked assets and an explicit bound of at most 120 seconds")
    work = WorkGoals(host)
    binding = {"subject": subject, "resources": resource_binding, "run_native": run_native}
    if released:
        binding.update(model_release=digest(release.manifest), seconds=seconds)
    receipt, started_new = work.reserve_host(execution_id, "route_check", binding)
    if not started_new:
        return receipt
    started = time.monotonic()
    from .basic_cb_inference import infer_basic_cb
    from .engine import EngineUnavailable
    from .native import NativeError
    from .training_admission import verified_conditional_basic_cb

    try:
        assets = assets_factory()
        assets.validate(task, deck)
        inference = (infer_basic_cb(task, deck, assets, seconds=seconds, construction_gate=source["construction_gate"],
                                    execution_authorized=True, **({"builder": release.standalone.trainer} if released else {})) if run_native else source["inference"])
        readiness = release.duel_review(source, inference) if released else None
        verified = readiness["status"] == "ready" if released else verified_conditional_basic_cb(task, deck, inference, assets=assets)
    except (ContractError, NativeError, EngineUnavailable, OSError) as error:
        return work.finish_host(execution_id, "needs_inspection", {
            "reason": type(error).__name__, "message": str(error), "elapsed_seconds": time.monotonic() - started})
    return work.finish_host(execution_id, "completed" if verified else "waiting_evidence", {
        **({"duel_readiness": readiness} if released else {}),
        "verified_route": verified, "inference": without_private_selection_key(inference),
        "inference_sha256": digest(inference), "elapsed_seconds": time.monotonic() - started})


def play_release_job(worker, job_id, release, source, checkpoint, binding, opponent_deck, *, policy_seed, device):
    """Consume the coordinator's BO1 lease with the exact reviewed deck and conditional plans."""
    from dataclasses import replace
    import json
    from .cpu_training import load_checkpoint, SampleBudgetExceeded
    from .duel_model import parameter_digest
    from .match_runner import GameSpec, MatchParticipant
    from .model_group import call
    from .validation import integer

    job = call(worker, "job.read", {"job_id": job_id, "with_result": True})
    readiness = job.get("duel_readiness") or {}
    if (readiness.get("handoff_sha256") != digest(source) or job["source"] != "real_engine"
            or job["scope"]["unit"] != "BO1" or job["scope"]["duel_lora"] is not None):
        raise ContractError("job must bind this released handoff and a frozen base BO1 policy")
    if job["state"] != "pending":
        if job.get("result") is not None:
            return {"job_id": job_id, "result": job["result"]}
        raise ContractError("job is already leased and requires inspection before retry")
    with worker._db() as db:
        row = db.execute("SELECT payload FROM work_executions WHERE execution_id=?", (job["duel_execution_id"],)).fetchone()
    execution = json.loads(row[0]) if row else {}
    proof = (execution.get("result") or {}).get("inference")
    if execution.get("status") != "completed" or digest(proof) != readiness["inference_sha256"]:
        raise ContractError("job readiness differs from the completed public CB proof")
    task, deck, plans = release.duel_plans(source, proof)
    assets = release.assets
    if (not plans or deck.to_dict() != job["deck"] or task.sha256 != job["task_sha256"]
            or binding.get("period") != assets.period_context):
        raise ContractError("released deck, duel checkpoint period or executable plans differ")
    seat = job["actor_seat"]
    participants = (MatchParticipant("actor", deck), MatchParticipant("opponent", opponent_deck))
    profile = assets.validate_profile(GameSpec(job_id, 1, participants, "actor" if seat == 0 else "opponent",
                                               assets.adapter_revision).profile())
    opponent = assets.bind_rule_opponent(profile, job["opponent"]["opponent_id"], seat=1-seat)
    if (opponent.binding["opponent_deck_sha256"] != job["opponent"]["deck_sha256"]
            or opponent.binding["driver_implementation_sha256"] != job["opponent"]["driver_sha256"]):
        raise ContractError("duel opponent differs from the forecast scope")
    actor = load_checkpoint(checkpoint, binding, device=device)
    try:
        if parameter_digest(actor.model) != job["scope"]["actor_policy_sha256"] or job["seed"] in actor.config.game_seeds:
            raise ContractError("duel job requires the forecast's frozen policy and a held-out seed")
        integer(policy_seed, "held-out policy seed", 0, 2**32 - 8)
        worker_id = "released-duel-evaluator"
        call(worker, "job.claim", {"job_id": job_id, "worker_id": worker_id})
        actor.config = replace(actor.config, actor_seat=seat)
        game_review = None
        try:
            episode = actor.sample_episode(assets.root, profile, purpose="validation", seed=job["seed"],
                policy_seed=policy_seed, opponent_adapter=opponent, engine_factory=assets.engine_factory,
                combo_plans=plans, cognition=release)
            from .coordinator_review import review_game
            summary = episode["summary"]
            game_review = review_game(episode, task=task, release=release)
            winner = summary["outcome"]["winner"]
            outcome = "win" if winner == seat else "loss" if winner in (0, 1) else "draw"
        except SampleBudgetExceeded as error:
            summary = {k: error.partial[k] for k in ("trajectory_sha256", "resource_boundary")}
            if not worker.policy.terminal_matches_only:
                return {"job_id": job_id, "status": "needs_inspection", "reason": "compute_truncated",
                        "duel": summary, "handoff_sha256": digest(source)}
            outcome = "compute_truncated"
        result = {"result_id": "release-" + digest(job_id)[:32], "job_id": job_id, "worker_id": worker_id,
                  "forecast_id": job["forecast_id"], "candidate_id": job["candidate_id"],
                  "scope_sha256": job["scope_sha256"], "source": "real_engine", "unit": "BO1",
                  "outcome": outcome, "audit_sha256": summary["trajectory_sha256"], "diagnosis": "none"}
        if worker.policy.terminal_matches_only:
            terminal = outcome != "compute_truncated"
            result.update(core_terminal_received=terminal, termination_kind="native_terminal" if terminal else "compute_budget",
                          sample_completed=terminal, model_update_started=False, model_update_completed=False)
        if game_review is not None:
            result["game_reviews"] = [{"game_number": 1, "review": game_review}]
        call(worker, "results.append", {"results": [result]})
        return {"job_id": job_id, "result": result, "duel": summary, "plan_ids": [p.plan_id for p in plans],
                "handoff_sha256": digest(source)}
    finally:
        actor.close_inference()
