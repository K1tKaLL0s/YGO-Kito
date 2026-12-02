#!/usr/bin/env python3
"""10-match cloud trial script for free Google Colab (T4) or SSH cloud GPU.

Runs on a fresh 2207 baseline with terminal_outcomes=True and bounded search:
1. --dry-run: validate config, 5-bot x 2-seat (10 matches) schedule, write plan JSON.
2. --mode frozen-first-game: Gate 1 frozen-weight first match + inspectable trace.
3. --mode trial-10: Gate 1 + Gate 2 + all 10 paired BO1 matches with Drive/SSH checkpoint sync.
"""

import argparse
from copy import deepcopy
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from cloud_training.common import (
    DEFAULT_DISTRIBUTION_CONFIG,
    DEFAULT_FORMAL_CONFIG,
    build_weighted_paired_schedule,
    check_environment_readiness,
    enforce_authorization_gate,
    ensure_period_active,
    load_json,
    load_training_configs,
    run_host_step,
    write_json,
)


def build_trial_plan(*, formal_config=DEFAULT_FORMAL_CONFIG, dist_config=DEFAULT_DISTRIBUTION_CONFIG, strict_2207_only=False):
    formal, dist = load_training_configs(formal_config, dist_config)
    period = ensure_period_active("2022-07")
    roster = dist["trial_10_roster"]
    selected = roster["strict_2207_only_bots"] if strict_2207_only else roster["default_cross_era_bots"]
    schedule = build_weighted_paired_schedule(
        dist,
        total_matches=int(roster["total_matches"]),
        selected_executors=selected,
        strict_2207_only=strict_2207_only,
    )
    return {
        "kind": "cloud-trial-10-plan-v1",
        "period_id": period,
        "cb_scoring_version": formal["cb_scoring_version"],
        "baseline_initialization": deepcopy(formal["baseline_initialization"]),
        "compute_target": formal["compute_targets"]["primary"],
        "schedule": schedule,
        "required_stages": ["bots-bo1"],
        "acceptance_gates": formal["trial_plan"]["first_run_acceptance_gates"],
    }


def main():
    parser = argparse.ArgumentParser(description="Run or dry-run the 10-match 2207 cloud trial.")
    parser.add_argument("--config", default=str(DEFAULT_FORMAL_CONFIG))
    parser.add_argument("--distribution", default=str(DEFAULT_DISTRIBUTION_CONFIG))
    parser.add_argument("--host-spec", default=None, help="Concrete ScenarioCourseHost JSON for real Colab/SSH launch")
    parser.add_argument("--mode", choices=("frozen-first-game", "trial-10"), default="trial-10")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--drive-sync-dir", default=None, help="Optional Google Drive or SSH sync target for state_root")
    parser.add_argument("--resource-base", default=None)
    parser.add_argument("--strict-2207-only", action="store_true")
    parser.add_argument("--authorize-trial", action="store_true", help="Explicit sign-off to lift hold for the 10-match trial")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    plan = build_trial_plan(
        formal_config=args.config,
        dist_config=args.distribution,
        strict_2207_only=args.strict_2207_only,
    )
    env_status = check_environment_readiness(require_cuda=not args.dry_run, resource_base=args.resource_base)

    if args.dry_run:
        payload = {"ok": True, "mode": "dry-run", "target_mode": args.mode, "environment": env_status, "plan": plan}
        rendered = __import__("json").dumps(payload, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            write_json(args.output, payload)
        sys.stdout.write(rendered)
        return 0

    formal, _ = load_training_configs(args.config, args.distribution)
    auth = enforce_authorization_gate(
        authorize_flag=args.authorize_trial,
        formal_config=formal,
        resource_base=args.resource_base,
        frozen_only=(args.mode == "frozen-first-game"),
    )
    if not args.host_spec:
        raise RuntimeError("Real execution requires --host-spec pointing to a concrete ScenarioCourseHost manifest")

    host_spec = load_json(args.host_spec)
    host_spec.setdefault("duel_terminal_outcomes", True)
    host_spec.setdefault("required_stages", ["bots-bo1"])
    host_spec["device"] = args.device
    max_matches = 1 if args.mode == "frozen-first-game" else 10
    execution = run_host_step(host_spec=host_spec, max_matches=max_matches, drive_sync_dir=args.drive_sync_dir)
    payload = {"ok": True, "mode": args.mode, "authorization": auth, "environment": env_status, "execution": execution}
    rendered = __import__("json").dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        write_json(args.output, payload)
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
