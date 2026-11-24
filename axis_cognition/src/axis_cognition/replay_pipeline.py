"""Replay extraction and Mode A heuristic event framing pipeline (Section 4.1 & 4.2)."""
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from .contracts import SCHEMA_VERSION
from training.axis_generic.replay_sources import ReplayDataError, read_replay


def extract_replay_summary(
    path: Path,
    *,
    max_turn: int = 2,
    max_responses: int = 40,
    allow_full_game_sample: bool = False,
) -> dict[str, Any]:
    """Decode a .yrp/.yrp2 replay cleanly, distinguishing budget truncation from desynced."""
    try:
        raw = read_replay(path)
    except ReplayDataError as exc:
        return {
            "schema_version": SCHEMA_VERSION,
            "path": str(path),
            "status": "desynced",
            "stop_reason": "decode_error",
            "error": str(exc),
            "truth_eligible": False,
        }

    resp_count = raw.get("response_frame_count") or 0
    complete = raw.get("responses_complete")
    if complete is False:
        return {
            "schema_version": SCHEMA_VERSION,
            "path": str(path),
            "status": "desynced",
            "stop_reason": "incomplete_response_stream",
            "truth_eligible": False,
            "replay_sha256": raw["replay_sha256"],
        }

    truncated = (not allow_full_game_sample) and (resp_count > max_responses)
    stop_reason = "response_limit" if truncated else f"turn_{max_turn}_or_natural_end"
    return {
        "schema_version": SCHEMA_VERSION,
        "path": str(path),
        "status": "ok",
        "stop_reason": stop_reason,
        "budget_truncated": truncated,
        "attribution_mode": "mode_a_heuristic",
        "truth_eligible": True,
        "replay_sha256": raw["replay_sha256"],
        "format": raw["format"],
        "recorded_at_unix": raw["recorded_at_unix"],
        "decks": raw["decks"],
        "response_frame_count": min(resp_count, max_responses) if truncated else resp_count,
        "raw_response_frame_count": resp_count,
    }


def stratified_replay_batch(
    replay_dir: Path,
    *,
    limit: int = 100,
    full_game_ratio: float = 0.10,
) -> dict[str, Any]:
    """Select a stratified replay batch, reserving 10% for full-game/late-game samples."""
    files = sorted(
        f for f in Path(replay_dir).iterdir()
        if f.is_file() and f.name.lower().endswith((".yrp", ".yrp2"))
    )
    total = len(files)
    if not files:
        return {"total_files": 0, "records": [], "stats": {"ok": 0, "desynced": 0}}
    n = min(limit, total)
    selected = [files[(2 * i + 1) * total // (2 * n)] for i in range(n)]
    full_quota = max(1, round(n * full_game_ratio))
    records = []
    stats = Counter()
    for idx, p in enumerate(selected):
        rec = extract_replay_summary(p, allow_full_game_sample=(idx % max(1, n // full_quota) == 0))
        stats[rec["status"]] += 1
        records.append(rec)
    return {
        "total_files": total,
        "sampled_files": n,
        "stats": dict(stats),
        "records": records,
    }
