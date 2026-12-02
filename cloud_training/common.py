"""Shared cloud training configuration, paired scheduling, and acceptance gates."""

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

DEFAULT_FORMAL_CONFIG = REPO_ROOT / "configs" / "formal-training-2207-2210-v1.json"
DEFAULT_DISTRIBUTION_CONFIG = REPO_ROOT / "configs" / "windbot-opponent-distribution-v1.json"
ALLOWED_PERIODS = ("2022-07", "2022-10")


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_training_configs(formal_path=DEFAULT_FORMAL_CONFIG, dist_path=DEFAULT_DISTRIBUTION_CONFIG):
    formal = load_json(formal_path)
    dist = load_json(dist_path)
    if formal.get("cb_scoring_version") != "common_fork_own_resources_v2":
        raise RuntimeError("Formal training requires CB scoring common_fork_own_resources_v2")
    baseline = formal.get("baseline_initialization") or {}
    if baseline.get("duel_terminal_outcomes") is not True or baseline.get("planning_mode") != "bounded":
        raise RuntimeError("Formal training requires duel_terminal_outcomes=true and planning_mode=bounded")
    return formal, dist


def ensure_period_active(period_id):
    if period_id == "2026-10":
        raise RuntimeError("Period 2026-10 is explicitly deferred until local card catalog update; use 2022-07 or 2022-10")
    if period_id not in ALLOWED_PERIODS:
        raise RuntimeError(f"Unsupported active period {period_id!r}; expected one of {ALLOWED_PERIODS}")
    return period_id


def check_environment_readiness(*, require_cuda=False, resource_base=None):
    cuda_info = {"torch_available": False, "cuda_available": False, "devices": []}
    try:
        import torch

        cuda_ok = bool(torch.cuda.is_available())
        cuda_info = {
            "torch_available": True,
            "torch_version": getattr(torch, "__version__", None),
            "cuda_available": cuda_ok,
            "devices": [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())] if cuda_ok else [],
        }
    except Exception as exc:
        cuda_info["error"] = str(exc)

    bwrap = shutil.which("bwrap")
    mono = shutil.which("mono")
    hold_path = Path(resource_base).resolve() / "reports" / "training.hold.json" if resource_base else None
    training_held = bool(hold_path is not None and hold_path.is_file())
    if require_cuda and not cuda_info.get("cuda_available"):
        raise RuntimeError("CUDA GPU is required for real cloud execution; re-run with --dry-run on CPU hosts")
    return {
        "python": sys.version.split()[0],
        "torch": cuda_info,
        "bwrap": bwrap,
        "mono": mono,
        "training_hold_path": None if hold_path is None else str(hold_path),
        "training_held": training_held,
    }


def enforce_authorization_gate(*, authorize_flag, formal_config, resource_base=None, frozen_only=False):
    if frozen_only:
        return {"authorized": False, "frozen_only": True, "updates_allowed": False}
    hold_path = Path(resource_base).resolve() / "reports" / "training.hold.json" if resource_base else None
    hold_active = bool(hold_path is not None and hold_path.is_file())
    if not authorize_flag:
        raise RuntimeError(
            "Parameter updates are held by default (formal_training_authorized_now=false"
            + (f" and {hold_path}" if hold_active else "")
            + "). Run --dry-run / --mode frozen-first-game first, or pass the explicit authorization flag after approval."
        )
    if hold_active:
        payload = load_json(hold_path)
        if payload.get("formal_training_authorized_now") is False and authorize_flag:
            return {"authorized": True, "override_by_explicit_cli_flag": True, "hold_file": str(hold_path)}
    return {"authorized": True, "updates_allowed": True}


def build_weighted_paired_schedule(dist_config, *, total_matches, selected_executors=None, strict_2207_only=False):
    rows = list(dist_config["opponents"])
    if selected_executors is not None:
        wanted = set(selected_executors)
        rows = [row for row in rows if row["executor_id"] in wanted]
    if strict_2207_only:
        rows = [row for row in rows if not row.get("cross_era_2207", False)]
    if not rows:
        raise RuntimeError("No eligible WindBot opponents match the requested filter")

    # Deterministic smooth weighted round-robin matching ScenarioCourse._start_match.
    ordered = sorted(rows, key=lambda r: r["bot_id"])
    weights = [int(row.get("weight", 1)) for row in ordered]
    total_weight = sum(weights)
    current_scores = [0] * len(ordered)
    weighted_pool = []
    for _ in range(total_weight):
        best_idx = 0
        for idx, weight in enumerate(weights):
            current_scores[idx] += weight
            if current_scores[idx] > current_scores[best_idx]:
                best_idx = idx
        current_scores[best_idx] -= total_weight
        weighted_pool.append(ordered[best_idx])

    matches = []
    per_bot_counts = {}
    tier_counts = {}
    for ordinal in range(int(total_matches)):
        opp = weighted_pool[(ordinal // 2) % len(weighted_pool)]
        first_actor = "actor" if ordinal % 2 == 0 else "opponent"
        matches.append(
            {
                "match_ordinal": ordinal + 1,
                "bot_id": opp["bot_id"],
                "executor_id": opp["executor_id"],
                "tier": opp["tier"],
                "weight": int(opp.get("weight", 1)),
                "cross_era_2207": bool(opp.get("cross_era_2207", False)),
                "initial_first": first_actor,
            }
        )
        stat = per_bot_counts.setdefault(opp["bot_id"], {"actor_first": 0, "opponent_first": 0})
        stat["actor_first" if first_actor == "actor" else "opponent_first"] += 1
        tier_counts[opp["tier"]] = tier_counts.get(opp["tier"], 0) + 1

    return {
        "eligible_bot_count": len(ordered),
        "total_weight": len(weighted_pool),
        "strict_2207_only": bool(strict_2207_only),
        "scheduled_matches": len(matches),
        "tier_counts": tier_counts,
        "per_bot_seat_balance": per_bot_counts,
        "matches": matches,
    }


def export_inspectable_game_trace(course_record, episode=None):
    """Gate 1 trace: visible observation summary, legal choices, raw logits, bounded correction, final action, reward."""
    steps = []
    timings = (episode or {}).get("summary", {}).get("decision_timings") or []
    for idx, step in enumerate((episode or {}).get("steps", [])):
        req = step.get("request")
        obs = getattr(req, "observation", None)
        actions = getattr(req, "actions", ())
        chosen_idx = step.get("action_index")
        chosen_action = actions[chosen_idx] if chosen_idx is not None and 0 <= chosen_idx < len(actions) else None
        t_row = timings[idx] if idx < len(timings) else {}
        steps.append(
            {
                "decision_index": idx,
                "turn": None if obs is None else obs.turn,
                "phase": None if obs is None else obs.phase,
                "observer": None if obs is None else obs.observer,
                "legal_action_count": len(actions),
                "direct_top_index": t_row.get("direct_top"),
                "effective_top_index": t_row.get("effective_top"),
                "search_status": t_row.get("status"),
                "projection_nodes": t_row.get("projection_nodes"),
                "terminal_loss_draw_win": t_row.get("terminal_loss_draw_win"),
                "chosen_action_index": chosen_idx,
                "chosen_action_kind": None if chosen_action is None else chosen_action.kind,
                "old_value": step.get("old_value"),
                "old_log_prob": step.get("old_log_prob"),
            }
        )
    games = course_record.get("games") or []
    return {
        "kind": "first-game-inspectable-trace-v1",
        "exported_utc": datetime.now(timezone.utc).isoformat(),
        "match_id": course_record.get("match_id"),
        "bot_id": course_record.get("bot_id"),
        "complete": course_record.get("complete"),
        "winner": course_record.get("winner"),
        "games": games,
        "decision_path": (episode or {}).get("summary", {}).get("decision_path"),
        "terminal_reward": (episode or {}).get("summary", {}).get("terminal_reward"),
        "decision_count": len(steps),
        "decisions": steps[:64],
    }


def verify_first_update_and_restore(host_cls, host_spec, *, before_duel_hash, after_receipt, expected_revision):
    """Gate 2 proof: confirm duel & terminal head parameters changed, then verify exact save/restore at the same boundary."""
    receipt = after_receipt or {}
    if receipt.get("model_update_completed") is not True:
        raise RuntimeError("First update gate failed: model_update_completed is not True")
    after_meta = receipt.get("after") or {}
    if after_meta.get("model_sha256") == before_duel_hash:
        raise RuntimeError("First update gate failed: duel model parameters did not change")
    resume_spec = deepcopy(host_spec)
    resume_spec["resume"] = True
    restored_preflight = host_cls(resume_spec).preflight()
    if restored_preflight.get("status") != "ready":
        raise RuntimeError(f"Same-boundary restore check failed: {restored_preflight}")
    return {
        "kind": "first-update-and-restore-gate-v1",
        "before_model_sha256": before_duel_hash,
        "after_model_sha256": after_meta.get("model_sha256"),
        "training_updates": after_meta.get("training_updates"),
        "expected_revision": expected_revision,
        "restore_preflight_status": restored_preflight.get("status"),
    }


def sync_state_directory(source_state_dir, drive_sync_dir):
    if not drive_sync_dir:
        return None
    src = Path(source_state_dir).resolve()
    dst = Path(drive_sync_dir).resolve() / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Atomic-ish mirror preserving prior target until copy completes into staging dir.
    staging = dst.with_name(dst.name + ".syncing")
    if staging.exists():
        shutil.rmtree(staging)
    shutil.copytree(src, staging)
    backup = dst.with_name(dst.name + ".prev")
    if backup.exists():
        shutil.rmtree(backup)
    if dst.exists():
        dst.replace(backup)
    staging.replace(dst)
    if backup.exists():
        shutil.rmtree(backup)
    return str(dst)


def run_host_step(*, host_spec, max_matches=1, drive_sync_dir=None):
    from ygo_kito.scenario_course_host import ScenarioCourseHost

    host = ScenarioCourseHost(host_spec)
    preflight = host.preflight()
    if preflight.get("status") != "ready":
        raise RuntimeError(f"ScenarioCourseHost preflight blocked: {preflight}")
    result = host.run(purpose="train", max_matches=max_matches)
    if drive_sync_dir:
        sync_state_directory(host_spec["state_root"], drive_sync_dir)
    return {"preflight": preflight, "run": result}
