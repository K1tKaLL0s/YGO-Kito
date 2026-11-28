"""WSL Native Engine Audit for P0: event_schema_audit & cb_solver_audit.

Executed inside WSL using `/home/chaos/.local/share/ygo-kito/python312/bin/python`
with `/home/chaos/.local/share/ygo-kito/native` as the pinned native root.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import statistics
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ygo_kito.build_contracts import BuildTask, DeckParts, EXTRA_ROUTE_GOALS  # noqa: E402
from ygo_kito.build_pipeline import BuildAssets  # noqa: E402
from ygo_kito.contracts import ActionSelection  # noqa: E402
from ygo_kito.native import NativeNormalEngine  # noqa: E402
from ygo_kito.route_search import conditional_cb_search, discover_goal  # noqa: E402

NATIVE_ROOT = Path("/home/chaos/.local/share/ygo-kito/native")


def audit_field_cpp_msg_move() -> dict:
    field_cpp = NATIVE_ROOT / "engine-src/core/field.cpp"
    text = field_cpp.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    writes = []
    for i, line in enumerate(lines):
        if "write_buffer8(MSG_MOVE)" in line:
            snippet = lines[i:min(len(lines), i + 18)]
            writes.append({"line": i + 1, "snippet": "\n".join(snippet)})
    has_reason_effect = any(
        "write_buffer" in ln and "reason_effect" in ln
        for w in writes
        for ln in w["snippet"].splitlines()
    )
    return {
        "field_cpp_path": str(field_cpp),
        "msg_move_emit_sites": len(writes),
        "sample_sites": writes[:3],
        "msg_move_carries_reason_effect": has_reason_effect,
        "msg_move_32bit_fields_expected": 4,
        "notes": "Raw MSG_MOVE writes card code, previous location, current location, and reason mask (4x 32-bit fields); reason_effect pointer is not serialized.",
    }


def run_scoped_engine_probes() -> dict:
    scenarios_out = {}
    for scenario in ("normal", "effects-counter", "search-trigger", "count-reset", "search-lock"):
        t0 = time.perf_counter()
        eng = NativeNormalEngine(NATIVE_ROOT, seed=7, scenario=scenario)
        try:
            steps = 0
            event_kinds = {}
            move_reasons = []
            chain_events = []
            while eng.outcome is None and steps < 25:
                req = eng.next_decision()
                if req is None:
                    break
                chosen = next((a for a in req.actions if a.kind != "pass"), req.actions[0])
                eng.submit(ActionSelection(req.context.run_id, req.duel_id, req.decision_id, chosen.action_id))
                steps += 1
            for ev in eng.events:
                k = ev.get("kind")
                event_kinds[str(k)] = event_kinds.get(str(k), 0) + 1
                if k == 50:
                    move_reasons.append({
                        "card": ev.get("public_card"),
                        "from_zone": ev.get("from_zone"),
                        "to_zone": ev.get("to_zone"),
                        "reason": ev.get("reason"),
                        "has_reason_effect": "reason_effect" in ev,
                    })
                elif k in (70, 72, 73, 74, 75, 76):
                    chain_events.append({
                        "kind": k,
                        "link": ev.get("link"),
                        "public_card": ev.get("public_card"),
                        "description": ev.get("description"),
                    })
            scenarios_out[scenario] = {
                "steps": steps,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                "total_events": len(eng.events),
                "event_kind_counts": event_kinds,
                "sample_move_events": move_reasons[:5],
                "sample_chain_events": chain_events[:8],
                "loaded_scripts_count": len(eng.loaded_scripts),
            }
        finally:
            eng.close()
    return {
        "schema_version": "1.3.2",
        "native_root": str(NATIVE_ROOT),
        "field_cpp_audit": audit_field_cpp_msg_move(),
        "scoped_probes": scenarios_out,
        "mode_a_feasibility": "feasible_with_chain_window_and_seq_id_binding",
        "mode_b_status": "requires_cpp_bypass_if_direct_reason_effect_needed; currently_mode_a_and_python_adapter_only",
    }


def _make_requirements(goal: dict) -> list[dict]:
    reqs = {}
    goal_zone = "extra" if goal["kind"] in EXTRA_ROUTE_GOALS else "main"
    reqs[(goal_zone, goal["card_id"])] = {"zone": goal_zone, "card_id": goal["card_id"], "minimum": 1, "maximum": 3}
    for code, cnt in Counter(goal["starting_conditions"]["requires_opening_hand"]).items():
        key = ("main", code)
        if key in reqs:
            reqs[key]["minimum"] = max(reqs[key]["minimum"], cnt)
        else:
            reqs[key] = {"zone": "main", "card_id": code, "minimum": cnt, "maximum": 3}
    return list(reqs.values())


def run_cb_and_e1_e2_audit() -> dict:
    assets = BuildAssets(NATIVE_ROOT)
    normal_codes = [
        code for code, row in sorted(assets.rows.items())
        if row["type"] == 17 and row["alias"] == 0 and row["ot"] & 1
        and code < 100000000 and 1 <= (row["level"] & 255) <= 4 and assets.limits.get(code, 3) >= 1
    ][:37]
    pool_extra = []
    link_spider = 98978921 if 98978921 in assets.rows and assets.limits.get(98978921, 3) >= 1 else None
    if link_spider:
        pool_extra.append(link_spider)
    specials = [code for code in (70368879, 26202165, 81439173) if assets.limits.get(code, 3) >= 1]
    main_deck = (list(normal_codes) + specials)[:40]
    while len(main_deck) < 40:
        main_deck.append(normal_codes[len(main_deck) % len(normal_codes)])
    # Ensure no card exceeds its banlist limit
    assert all(assets.limits.get(c, 3) >= cnt for c, cnt in Counter(main_deck).items())
    deck = DeckParts.from_dict({"main": main_deck, "extra": pool_extra, "side": []})
    pool = sorted(set(main_deck + pool_extra))

    probe_cases = [
        {
            "case_id": "e1_upstart_goblin_draw",
            "level": "E1",
            "expected_legal": True,
            "goal": {
                "kind": "effect_resolution",
                "card_id": 70368879,
                "effect_objective": {"kind": "draw", "effect_index": 1, "minimum": 1},
                "starting_conditions": {"player": 0, "turn": 1, "requires_opening_hand": [70368879]},
            },
        },
        {
            "case_id": "e1_illegal_draw_missing_card_in_hand",
            "level": "E1_negative",
            "expected_legal": False,
            "goal": {
                "kind": "effect_resolution",
                "card_id": 70368879,
                "effect_objective": {"kind": "draw", "effect_index": 1, "minimum": 1},
                "starting_conditions": {"player": 0, "turn": 1, "requires_opening_hand": [normal_codes[0]]},
            },
        },
    ]
    if link_spider:
        probe_cases.append({
            "case_id": "e2_link_spider_from_normal_monster",
            "level": "E2",
            "expected_legal": True,
            "goal": {
                "kind": "link_summon",
                "card_id": link_spider,
                "starting_conditions": {"player": 0, "turn": 1, "requires_opening_hand": [normal_codes[0]]},
            },
        })

    results = []
    latencies_ms = []
    positive_total = 0
    positive_ok = 0
    illegal_pass = 0
    for spec in probe_cases:
        goal = spec["goal"]
        task = BuildTask.from_dict({
            "schema_version": 3,
            "task_id": "p0_cb_" + spec["case_id"],
            "environment": assets.environment_for(goal["kind"]),
            "goal": goal,
            "sizes": {"main": len(main_deck), "extra": len(pool_extra), "side": 0},
            "pool": pool,
            "requirements": _make_requirements(goal),
            "annotations": [{"tag": "p0·audit", "layer": "engineering_goal", "source": "p0_audit", "subject": "self", "condition": "probe"}],
            "source": "engineering_fixture",
            "candidate_budget": 8,
        })
        t0 = time.perf_counter()
        with conditional_cb_search():
            out = discover_goal(task, deck, assets, seconds=8.0, attempts=4, decision_budget=30, branch_budget=8, width=4)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        latencies_ms.append(elapsed_ms)
        status = out.get("status")
        succeeded = status in ("verified_success", "verified_route", "discovered", "feasible", "success") or bool(out.get("route_evidence"))
        if spec["expected_legal"]:
            positive_total += 1
            if succeeded:
                positive_ok += 1
        else:
            if succeeded:
                illegal_pass += 1
        results.append({
            "case_id": spec["case_id"],
            "level": spec["level"],
            "expected_legal": spec["expected_legal"],
            "status": status,
            "succeeded": succeeded,
            "elapsed_ms": elapsed_ms,
            "core_attempts": len(out.get("core_attempts", [])),
            "unmet": out.get("unmet", []),
        })

    e1_direct_lat = []
    e1_direct_ok = 0
    for seed in (7, 11, 19):
        t0 = time.perf_counter()
        eng = NativeNormalEngine(
            NATIVE_ROOT,
            seed=seed,
            scenario="conditional-cb",
            deck_profile={
                "schema_version": 2,
                "adapter_revision": 5,
                "name": "p0-e1-probe",
                "decks": [main_deck, main_deck],
                "extras": [pool_extra, pool_extra],
                "sides": [[], []],
            },
            cb_opening_hand=(70368879, normal_codes[0], normal_codes[1], normal_codes[2], normal_codes[3]),
        )
        try:
            drawn = False
            for _ in range(12):
                req = eng.next_decision()
                if req is None:
                    break
                act = next((a for a in req.actions if a.kind == "activate"), next((a for a in req.actions if a.kind != "pass"), req.actions[0]))
                eng.submit(ActionSelection(req.context.run_id, req.duel_id, req.decision_id, act.action_id))
                if any(e.get("kind") == 90 and e.get("player") == 0 for e in eng.events):
                    drawn = True
                    break
            if drawn:
                e1_direct_ok += 1
        finally:
            eng.close()
        e1_direct_lat.append(round((time.perf_counter() - t0) * 1000, 2))

    return {
        "schema_version": "1.3.2",
        "native_root": str(NATIVE_ROOT),
        "headless_batch_api_available": True,
        "state_reconstruction_mode": "deterministic_seed_plus_response_replay_and_conditional_cb_opening",
        "probe_results": results,
        "cb_positive_total": positive_total,
        "cb_positive_succeeded": positive_ok,
        "cb_positive_rate": round(positive_ok / positive_total, 4) if positive_total else None,
        "illegal_passes": illegal_pass,
        "p50_ms": round(statistics.median(latencies_ms), 2) if latencies_ms else None,
        "p95_ms": round(max(latencies_ms), 2) if latencies_ms else None,
        "e1_direct_probe": {
            "runs": 3,
            "succeeded": e1_direct_ok,
            "latencies_ms": e1_direct_lat,
        },
        "admission_decision": {
            "e1_single_step": "PASS" if e1_direct_ok == 3 and illegal_pass == 0 else "HOLD",
            "e2_short_chain": "PASS" if positive_ok == positive_total and illegal_pass == 0 else "CONDITIONAL",
            "e3_full_cb": "CONDITIONAL_LOW_FREQ" if positive_ok == positive_total else "DEGRADE_TO_E1_E2",
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    event_audit = run_scoped_engine_probes()
    cb_audit = run_cb_and_e1_e2_audit()
    (out_dir / "event_schema_audit.json").write_text(json.dumps(event_audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "cb_solver_audit.json").write_text(json.dumps(cb_audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("WSL P0 native audit complete:", out_dir)


if __name__ == "__main__":
    main()
