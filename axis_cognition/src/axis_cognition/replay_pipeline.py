"""Replay extraction and Mode A heuristic event framing pipeline (Section 4.1 & 4.2)."""
from collections import Counter
from hashlib import sha256
import lzma
from pathlib import Path
from struct import Struct, unpack_from
from typing import Any, Optional

from .contracts import SCHEMA_VERSION

HEADER = Struct("<4s5I8s")
PARAMETERS = Struct("<3iI")
MAX_BODY = 0x80000
MAX_DECK_SECTION = 256
COMPRESSED = 1
TAG = 2
SINGLE = 8
UNIFORM = 16


class ReplayDataError(ValueError):
    """Raised when a .yrp/.yrp2 replay header, body, or deck section is malformed."""


def _decoded_body(body: bytes, size: int, properties: bytes) -> bytes:
    value = properties[0]
    lc = value % 9
    lp = value // 9 % 5
    pb = value // 45
    dictionary_size = int.from_bytes(properties[1:5], "little")
    if pb > 4 or lc + lp > 4 or not 0 < dictionary_size <= 64 * 1024 * 1024:
        raise ReplayDataError("unsupported LZMA properties")
    try:
        decoder = lzma.LZMADecompressor(
            format=lzma.FORMAT_RAW,
            filters=[dict(id=lzma.FILTER_LZMA1, dict_size=max(dictionary_size, 4096), lc=lc, lp=lp, pb=pb)],
        )
        decoded = decoder.decompress(body, max_length=size + 1)
    except lzma.LZMAError as error:
        raise ReplayDataError("compressed body cannot be decoded") from error
    if len(decoded) != size:
        raise ReplayDataError("decoded body size differs from header")
    return decoded


def read_replay(path: Path | str) -> dict[str, Any]:
    """Read the shipped client's YRP1/YRP2 layout, without executing a duel."""
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_BODY + 81)
    if not HEADER.size <= len(raw) <= MAX_BODY + 80:
        raise ReplayDataError("replay file size outside supported bounds")
    magic, version, flags, _, size, recorded_at, properties = HEADER.unpack_from(raw)
    if magic not in (b"yrp1", b"yrp2") or version < 0x12D0 or version >= 0x1353 and not flags & UNIFORM:
        raise ReplayDataError("unsupported YRP header or client version")
    offset = HEADER.size if magic == b"yrp1" else HEADER.size + 8 * 4 + 4 * 4
    if not 0 < size <= MAX_BODY or len(raw) < offset:
        raise ReplayDataError("invalid declared body size or extended header")
    body = raw[offset:]
    if flags & COMPRESSED:
        body = _decoded_body(body, size, properties)
    elif len(body) != size:
        raise ReplayDataError("plain body size differs from header")
    count = 4 if flags & TAG else 2
    names_end = count * 40
    position = names_end + PARAMETERS.size
    if len(body) < position:
        raise ReplayDataError("player records or duel parameters are incomplete")
    lp, hand, draw, duel_flags = PARAMETERS.unpack_from(body, names_end)
    decks = []
    if not flags & SINGLE:
        for _ in range(count):
            deck = {}
            for section in ("main", "extra"):
                if position + 4 > len(body):
                    raise ReplayDataError("deck count is truncated")
                (copies,) = unpack_from("<I", body, position)
                position += 4
                if copies > MAX_DECK_SECTION or position + copies * 4 > len(body):
                    raise ReplayDataError("deck section exceeds its bounds")
                codes = unpack_from(f"<{copies}I", body, position)
                position += copies * 4
                if any(code == 0 for code in codes):
                    raise ReplayDataError("recorded deck has a zero card code")
                deck[section] = sorted(Counter(codes).items())
            decks.append(deck)
    frame_lengths = Counter()
    response_bytes = None
    responses_complete = None
    if decks:
        response_bytes = len(body) - position
        responses_complete = True
        while position < len(body):
            length = body[position]
            position += length + 1
            if position > len(body):
                responses_complete = False
                break
            frame_lengths[length] += 1
    return dict(
        format=magic.decode("ascii"),
        version=version,
        flags=flags,
        recorded_at_unix=recorded_at,
        duel_parameters=dict(initial_lp=lp, initial_hand=hand, draw_count=draw, flags=duel_flags),
        replay_sha256=sha256(raw).hexdigest(),
        decks=decks,
        response_bytes=response_bytes,
        response_frame_count=sum(frame_lengths.values()) if decks else None,
        response_frame_lengths=dict(sorted(frame_lengths.items())),
        responses_complete=responses_complete,
        behavior_semantics_used=False,
    )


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
        "action_truth_eligible": False,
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


def aligned_seat_actions(episode, *, period_id, versions, resources):
    """Read verified actor actions and public events until the next legal prompt."""
    from ygo_kito.contracts import Versions
    from ygo_kito.coordinator_review import _native_trace, _played_windows, _replay_steps
    from ygo_kito.model_auxiliary import align_observations

    if not period_id or not versions or not resources:
        raise ReplayDataError('a period and its locked versions and resource receipt are required')
    def excluded(reason):
        return dict(status='excluded', reason=reason, windows=[], eligible_windows=0)
    if episode.get('source') != 'live-core-actor-seat':
        return excluded('missing_seat_native_episode')
    expected = Versions.from_dict(versions)
    try:
        played = _played_windows(episode)
        trace = _native_trace(episode)
        if trace is None or trace.get('resources') != resources:
            return excluded('unbound_native_resources')
        if any(req.context.versions != expected for req, _ in played.values()):
            return excluded('period_or_core_version_mismatch')
        seat = episode['summary']['actor_seat']
        frames = align_observations(trace, _replay_steps(played), seat)
        indices = {index: digest for index, _, digest in frames if digest is not None}
        events = trace['events']
        prompts = [i for i, event in enumerate(events) if 10 <= event['kind'] <= 26 and event['kind'] != 17]
        windows = []
        for start, stop, response in zip(prompts, prompts[1:] + [len(events)], trace['responses']):
            if start not in indices:
                continue
            identity = indices[start]
            request, selected = played[identity]
            if response['action_id'] != selected:
                return excluded('action_differs_from_native_response')
            observed = []
            for i in range(start + 1, stop):
                event = events[i]
                if event['kind'] in (5, 50, 60, 61, 62, 63, 64, 65, 70, 71, 72, 73, 74, 75, 76):
                    observed.append(dict(event_index=i, **{k: event[k] for k in
                        ('kind', 'player', 'link', 'public_card', 'public_summoning_card', 'to_zone')
                        if k in event}))
            dto = request.to_dict()
            windows.append(dict(request_sha256=identity, actor_seat=seat, input=dict(
                observation=dto['observation'], legal_actions=dto['actions'], prompt=dto['prompt']),
                supervision=dict(action_id=selected, event_index=start, observed_public_events=observed,
                    settlement_observed=any(e['kind'] in (50,61,63,65,73,75,76) for e in observed))))
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        return excluded(str(exc))
    return dict(status='aligned', period_id=period_id, versions=versions, eligible_windows=len(windows),
        windows=windows)


def read_aligned_seat_actions(index_root, artifact_id, trace_path, *, period_id, versions, resources):
    """Resolve an archived episode and its separately stored native trace without replaying it."""
    from ygo_kito.data_isolation import DataIndex
    from ygo_kito.validation import read_json

    artifact = DataIndex(index_root, read_only=True).artifact(artifact_id)
    if artifact['family'] != 'duel':
        raise ReplayDataError('a duel episode is required')
    return aligned_seat_actions(dict(artifact['payload'], _private_audit=read_json(Path(trace_path))),
        period_id=period_id, versions=versions, resources=resources)
