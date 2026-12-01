#!/usr/bin/env python3
"""Read-only preflight check for formal 2207/2210 training on Colab or SSH GPU."""

import argparse
import importlib
import json
from pathlib import Path
import subprocess
import sys


REQUIRED_SCORING_VERSION = "common_fork_own_resources_v2"
REQUIRED_ACTIVE_PERIODS = ("2022-07", "2022-10")


def _load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _validate_config(config):
    errors = []
    if not isinstance(config, dict):
        return ["config must be a JSON object"]
    if config.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if not isinstance(config.get("config_id"), str) or not config["config_id"].strip():
        errors.append("config_id must be a non-empty string")
    if config.get("formal_training_authorized_now") is not False:
        errors.append("formal_training_authorized_now must remain false until explicit sign-off")
    if config.get("cb_scoring_version") != REQUIRED_SCORING_VERSION:
        errors.append(f"cb_scoring_version must equal {REQUIRED_SCORING_VERSION}")

    active = config.get("active_periods")
    if not isinstance(active, dict) or any(p not in active for p in REQUIRED_ACTIVE_PERIODS):
        errors.append("active_periods must define both 2022-07 and 2022-10")
    else:
        for period_id in REQUIRED_ACTIVE_PERIODS:
            entry = active.get(period_id) or {}
            bo1 = entry.get("bo1_opponents") or {}
            bo3 = entry.get("bo3_opponents") or {}
            if bo1.get("source") != "ygopro_existing_bots":
                errors.append(f"{period_id}.bo1_opponents.source must be ygopro_existing_bots")
            if bo3.get("source") != "ygopro_existing_bots" or bo3.get("self_play_mix_allowed") is not True:
                errors.append(f"{period_id}.bo3_opponents must allow ygopro_existing_bots + self_play_mix_allowed")

    deferred = config.get("deferred_periods") or {}
    p2610 = deferred.get("2026-10") or {}
    if p2610.get("status") != "deferred_until_local_catalog_update":
        errors.append("2026-10 must be deferred_until_local_catalog_update")
    if p2610.get("theme_selection") != "model_autonomous":
        errors.append("2026-10.theme_selection must be model_autonomous")
    if p2610.get("main_03_reference_status") != "deprecated":
        errors.append("2026-10.main_03_reference_status must be deprecated")

    targets = config.get("compute_targets") or {}
    if (targets.get("primary") or {}).get("platform") != "google_colab":
        errors.append("compute_targets.primary.platform must be google_colab")
    if (targets.get("overflow") or {}).get("platform") != "ssh_cloud_gpu":
        errors.append("compute_targets.overflow.platform must be ssh_cloud_gpu")
    return errors


def _inspect_torch():
    try:
        torch = importlib.import_module("torch")
    except Exception as exc:
        return {"torch_available": False, "cuda_available": False, "error": str(exc)}
    cuda_ok = bool(torch.cuda.is_available())
    info = {
        "torch_available": True,
        "torch_version": getattr(torch, "__version__", None),
        "cuda_available": cuda_ok,
        "device_count": int(torch.cuda.device_count()) if cuda_ok else 0,
        "devices": [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())] if cuda_ok else [],
    }
    return info


def _inspect_git(repo_root):
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--short"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.splitlines()
        return {"available": True, "head": head, "clean": len(status) == 0, "dirty_entries": len(status)}
    except Exception as exc:
        return {"available": False, "error": str(exc)}


def _inspect_resource_base(resource_base):
    if resource_base is None:
        return {"provided": False}
    base = Path(resource_base).resolve()
    hold_path = base / "reports" / "training.hold.json"
    cont_path = base / "reports" / "course-continuation.json"
    result = {
        "provided": True,
        "path": str(base),
        "exists": base.is_dir(),
        "training_hold_present": hold_path.is_file(),
        "training_hold": _load_json(hold_path) if hold_path.is_file() else None,
        "continuation_present": cont_path.is_file(),
        "continuation": _load_json(cont_path) if cont_path.is_file() else None,
    }
    return result


def run_preflight(*, config_path, repo_root, resource_base=None, require_cuda=False):
    repo = Path(repo_root).resolve()
    src_dir = repo / "src"
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))

    errors = []
    config_file = Path(config_path)
    if not config_file.is_absolute():
        config_file = (repo / config_file).resolve()
    config = _load_json(config_file)
    errors.extend(_validate_config(config))

    cb_module = importlib.import_module("ygo_kito.cb_effect_points")
    actual_cb_version = getattr(cb_module, "RESOURCE_SCORE", None)
    if actual_cb_version != config.get("cb_scoring_version"):
        errors.append(
            f"cb_effect_points.RESOURCE_SCORE ({actual_cb_version}) != config ({config.get('cb_scoring_version')})"
        )

    for rel in ("configs/bot-sources-v1.json", "configs/user-deck-intake-received-v1.json"):
        p = repo / rel
        if not p.is_file():
            errors.append(f"missing required config asset: {rel}")

    torch_info = _inspect_torch()
    if require_cuda and not torch_info.get("cuda_available"):
        errors.append("CUDA is required (--require-cuda) but unavailable in current runtime")

    resource_info = _inspect_resource_base(resource_base)
    if resource_info.get("provided") and not resource_info.get("exists"):
        errors.append(f"resource base does not exist: {resource_info['path']}")

    return {
        "ok": len(errors) == 0,
        "config_path": str(config_file),
        "config_id": config.get("config_id"),
        "formal_training_authorized_now": config.get("formal_training_authorized_now"),
        "cb_scoring_version": actual_cb_version,
        "active_periods": list((config.get("active_periods") or {}).keys()),
        "deferred_periods": {
            k: (v or {}).get("status") for k, v in (config.get("deferred_periods") or {}).items()
        },
        "compute_targets": config.get("compute_targets"),
        "runtime": {
            "python": sys.version.split()[0],
            **torch_info,
        },
        "git": _inspect_git(repo),
        "resource_base": resource_info,
        "pending_user_decisions": config.get("pending_user_decisions", []),
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description="Read-only preflight for formal 2207/2210 training.")
    parser.add_argument("--config", default="configs/formal-training-2207-2210-v1.json")
    parser.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--resource-base", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--require-cuda", action="store_true")
    args = parser.parse_args()

    report = run_preflight(
        config_path=args.config,
        repo_root=args.repo_root,
        resource_base=args.resource_base,
        require_cuda=args.require_cuda,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    sys.stdout.write(rendered)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
