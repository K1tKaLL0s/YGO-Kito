#!/usr/bin/env python3
"""Full-scale formal training runner for free Colab or SSH cloud GPU scaling.

Schedules all 71 weighted IceYGO/windbot executors (modern 2207+ weighted 5x,
mid-era 2x, legacy 1x) with paired first/second seat rotation, BO3 self-play mix,
checkpoint chunking per invocation (--max-matches-per-run), and Drive/SSH sync.
"""

import argparse
from copy import deepcopy
import json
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


def build_full_training_plan(
    *,
    period="2022-07",
    stage="all",
    bo1_matches=600,
    bo3_matches=400,
    self_play_ratio=0.25,
    formal_config=DEFAULT_FORMAL_CONFIG,
    dist_config=DEFAULT_DISTRIBUTION_CONFIG,
    strict_2207_only=False,
):
    period = ensure_period_active(period)
    if not 0.0 <= float(self_play_ratio) <= 1.0:
        raise ValueError("self_play_ratio must be within [0.0, 1.0]")
    formal, dist = load_training_configs(formal_config, dist_config)

    stages = []
    if stage in ("bo1", "all"):
        stages.append(
            {
                "stage": "bots-bo1",
                "schedule": build_weighted_paired_schedule(
                    dist,
                    total_matches=int(bo1_matches),
                    strict_2207_only=strict_2207_only,
                ),
            }
        )
    if stage in ("bo3", "all"):
        self_play_target = int(round(int(bo3_matches) * float(self_play_ratio)))
        bot_target = int(bo3_matches) - self_play_target
        stages.append(
            {
                "stage": "common-decks-bo3",
                "self_play_mix_ratio": float(self_play_ratio),
                "self_play_target_matches": self_play_target,
                "windbot_target_matches": bot_target,
                "schedule": build_weighted_paired_schedule(
                    dist,
                    total_matches=bot_target,
                    strict_2207_only=strict_2207_only,
                ),
            }
        )

    return {
        "kind": "cloud-full-formal-training-plan-v1",
        "period_id": period,
        "stage_selection": stage,
        "cb_scoring_version": formal["cb_scoring_version"],
        "baseline_initialization": deepcopy(formal["baseline_initialization"]),
        "distribution_config_id": dist["config_id"],
        "stages": stages,
    }


def main():
    parser = argparse.ArgumentParser(description="Run or dry-run full 71-bot formal training on Colab / SSH GPU.")
    parser.add_argument("--config", default=str(DEFAULT_FORMAL_CONFIG))
    parser.add_argument("--distribution", default=str(DEFAULT_DISTRIBUTION_CONFIG))
    parser.add_argument("--host-spec", default=None, help="Concrete ScenarioCourseHost JSON for real Colab/SSH launch")
    parser.add_argument("--period", default="2022-07")
    parser.add_argument("--stage", choices=("bo1", "bo3", "all"), default="all")
    parser.add_argument("--bo1-matches", type=int, default=600)
    parser.add_argument("--bo3-matches", type=int, default=400)
    parser.add_argument("--self-play-ratio", type=float, default=0.25)
    parser.add_argument("--max-matches-per-run", type=int, default=20, help="Chunk matches per Colab/SSH session before Drive sync")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--state-root", default=None)
    parser.add_argument("--drive-sync-dir", default=None)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--resource-base", default=None)
    parser.add_argument("--strict-2207-only", action="store_true")
    parser.add_argument("--authorize-formal-training", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    plan = build_full_training_plan(
        period=args.period,
        stage=args.stage,
        bo1_matches=args.bo1_matches,
        bo3_matches=args.bo3_matches,
        self_play_ratio=args.self_play_ratio,
        formal_config=args.config,
        dist_config=args.distribution,
        strict_2207_only=args.strict_2207_only,
    )
    env_status = check_environment_readiness(require_cuda=not args.dry_run, resource_base=args.resource_base)

    if args.dry_run:
        payload = {"ok": True, "mode": "dry-run", "environment": env_status, "plan": plan}
        rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            write_json(args.output, payload)
        sys.stdout.write(rendered)
        return 0

    formal, _ = load_training_configs(args.config, args.distribution)
    auth = enforce_authorization_gate(
        authorize_flag=args.authorize_formal_training,
        formal_config=formal,
        resource_base=args.resource_base,
        frozen_only=False,
    )
    if not args.host_spec:
        raise RuntimeError("Real execution requires --host-spec pointing to a concrete ScenarioCourseHost manifest")

    host_spec = load_json(args.host_spec)
    host_spec["period_id"] = args.period
    host_spec["device"] = args.device
    host_spec["resume"] = bool(args.resume)
    if args.state_root:
        host_spec["state_root"] = args.state_root
    host_spec.setdefault("duel_terminal_outcomes", True)
    host_spec.setdefault("required_stages", ["bots-bo1"] if args.stage == "bo1" else ["bots-bo1", "common-decks-bo3"])
    execution = run_host_step(
        host_spec=host_spec,
        max_matches=int(args.max_matches_per_run),
        drive_sync_dir=args.drive_sync_dir,
    )
    payload = {"ok": True, "authorization": auth, "environment": env_status, "execution": execution}
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        write_json(args.output, payload)
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
