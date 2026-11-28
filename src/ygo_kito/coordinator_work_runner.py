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


def check_route(host, execution_id, source, assets_factory, *, resource_binding, run_native=False):
    required = {"task", "deck", "construction_gate", "seconds"} if run_native else {"task", "deck", "inference"}
    fields(source, required)
    task, deck = BuildTask.from_dict(source["task"]), DeckParts.from_dict(source["deck"])
    subject = {"task_sha256": task.sha256, "deck_sha256": digest(deck.to_dict()), "input_sha256": digest(source)}
    if run_native:
        seconds = source["seconds"]
        if host.source != "real_engine" or type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= 120:
            raise ContractError("native route checking requires real locked assets and an explicit bound of at most 120 seconds")
    work = WorkGoals(host)
    binding = {"subject": subject, "resources": resource_binding, "run_native": run_native}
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
                                    execution_authorized=True) if run_native else source["inference"])
        verified = verified_conditional_basic_cb(task, deck, inference, assets=assets)
    except (ContractError, NativeError, EngineUnavailable, OSError) as error:
        return work.finish_host(execution_id, "needs_inspection", {
            "reason": type(error).__name__, "elapsed_seconds": time.monotonic() - started})
    return work.finish_host(execution_id, "completed" if verified else "waiting_evidence", {
        "verified_route": verified, "inference": without_private_selection_key(inference),
        "inference_sha256": digest(inference), "elapsed_seconds": time.monotonic() - started})
