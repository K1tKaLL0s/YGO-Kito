"""Run a host-authorized paired baseline with exact period and bot resources."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ygo_kito.duel_baseline import _worker, run_baseline, run_host_bo3
from ygo_kito.validation import canonical_json, read_json


def main():
    if len(sys.argv) == 7 and sys.argv[1] == "--worker":
        _, _, plan, index, seed, seat, case_dir = sys.argv
        _worker(Path(plan), int(index), int(seed), int(seat), Path(case_dir))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path, help="explicit period, decks, C# audit and case budgets")
    source.add_argument("--frozen-plan", type=Path, help="repeat the recorded cases, private RNG and resource bindings")
    parser.add_argument("--output", type=Path, required=True, help="new private evidence directory")
    parser.add_argument("--workers", type=int, default=1, help="number of independent case processes")
    parser.add_argument("--host-bo3", action="store_true", help="verify a host-managed Side exchange with the locked executor")
    args = parser.parse_args()
    plan = read_json(args.frozen_plan) if args.frozen_plan else None
    host_bo3 = args.host_bo3
    if args.frozen_plan:
        if not isinstance(plan, dict) or not isinstance(plan.get("config"), dict) or "case_randomness" not in plan["config"]:
            parser.error("this plan does not contain the original private random streams")
        kind = plan.get("kind")
        if kind not in ("locked-ice-windbot-host-bo3-v1", "locked-ice-windbot-baseline-v1"):
            parser.error("unknown frozen duel baseline format")
        if host_bo3 and kind != "locked-ice-windbot-host-bo3-v1":
            parser.error("the frozen plan contains paired games rather than a host BO3")
        host_bo3 = kind == "locked-ice-windbot-host-bo3-v1"
        config = plan["config"]
    else:
        config = read_json(args.config)
    if host_bo3:
        result = run_host_bo3(config, args.output, frozen_plan=plan)
        keys = ("verified", "game_count", "host_sideboard_verified", "client_active_sideboard_qualified")
    else:
        result = run_baseline(config, args.output, workers=args.workers, frozen_plan=plan)
        keys = ("verified", "game_count", "elapsed_seconds", "plan_sha256")
    print(canonical_json({k: result[k] for k in keys}))
    return 0 if result["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
