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
    parser.add_argument("--config", type=Path, required=True, help="explicit period, decks, C# audit and case budgets")
    parser.add_argument("--output", type=Path, required=True, help="new private evidence directory beside the bot workspace")
    parser.add_argument("--workers", type=int, default=1, help="number of independent case processes")
    parser.add_argument("--host-bo3", action="store_true", help="verify a host-managed Side exchange with the locked executor")
    args = parser.parse_args()
    config = read_json(args.config)
    if args.host_bo3:
        result = run_host_bo3(config, args.output)
        keys = ("verified", "game_count", "host_sideboard_verified", "client_active_sideboard_qualified")
    else:
        result = run_baseline(config, args.output, workers=args.workers)
        keys = ("verified", "game_count", "elapsed_seconds", "plan_sha256")
    print(canonical_json({k: result[k] for k in keys}))
    return 0 if result["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
