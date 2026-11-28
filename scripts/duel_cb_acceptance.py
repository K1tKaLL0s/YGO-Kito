"""Rebind a verified construction route and an independently recorded interruption."""

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
import random
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ygo_kito.basic_cb_inference import inference_requirements
from ygo_kito.build_contracts import BuildTask, DeckParts, digest
from ygo_kito.build_semantics import route_task
from ygo_kito.contracts import ActionSelection
from ygo_kito.duel_baseline import _assets, _write
from ygo_kito.duel_planning import ComboPlan, DuelPlanner, plans_from_construction
from ygo_kito.extra_routes import engine_for_goal
from ygo_kito.normal_duel import request_digest
from ygo_kito.opponent_pool import replay_private
from ygo_kito.route_search import action_intent, conditional_cb_search, discover_goal
from ygo_kito.validation import ContractError, canonical_json, parse_json, read_json


SUPPORTED_STEPS = ("summon", "special_summon", "activate", "search")


def heldout_cb(assets, task, deck, output):
    goal_task = route_task(task)
    condition = goal_task.goal["starting_conditions"]
    required = tuple(condition["requires_opening_hand"])
    if len(required) > 5 or Counter(required)-Counter(deck.main):
        raise ContractError("held-out CB requires an eligible five-card opening")
    remaining = sorted((Counter(deck.main)-Counter(required)).elements())
    seeds = (834401, 834402, 834403, 834404)
    cases = [{"seed": seed, "opening": sorted((*required, *random.Random(seed).sample(remaining, 5-len(required))))}
             for seed in seeds]
    if len({tuple(case["opening"]) for case in cases}) != len(cases):
        raise ContractError("held-out CB plan requires distinct openings")
    budget = dict(seconds=20., attempts=1, decision_budget=100, branch_budget=12, total_decision_budget=192)
    _write(output/"holdout-plan.json", {"task_sha256": task.sha256, "deck_sha256": digest(deck.to_dict()),
           "opening_source": "declared controlled five-card holdout", "cases": cases, "per_mode_budget": budget,
           "first_route_width": 1, "bounded_search_width": 4})
    results = []
    for case in cases:
        seed, opening = case["seed"], case["opening"]
        goal = dict(goal_task.goal, starting_conditions=dict(condition, requires_opening_hand=opening))
        minima = inference_requirements(goal_task, deck, {"route_goal": goal})
        paired_task = replace(goal_task, goal=goal, requirements=tuple(minima))
        row = dict(case)
        for mode, width in (("first_route", 1), ("bounded_search", 4)):
            start = time.monotonic()
            with conditional_cb_search():
                proof = discover_goal(paired_task, deck, assets, width=width, probe_seed=seed,
                    selection_key=digest(["heldout-basic-cb", seed])[:32], **budget,
                    required_activations=tuple(goal_task.goal.get("required_activations", ())),
                    required_chain_resolutions=tuple(goal_task.goal.get("required_chain_resolutions", ())))
            success = proof["status"] == "verified_success"
            evidence = proof["route_evidence"] if success else proof
            exploration = evidence["exploration"]
            if not exploration["native_submissions"] or not proof["core_attempts"][0]["declared_opening_condition_met"]:
                raise ContractError("held-out CB did not reach a real decision from its declared opening")
            row[mode] = {"outcome": "reached" if success else "pending" if not proof["normal_completion"] else "bounded_no_route",
                         "stop_reason": proof.get("stop_reason", "goal_verified"),
                         "incomplete_reasons": proof.get("incomplete_reasons", []),
                         "resources": exploration["retained"],
                         "resource_boundary": "verified_goal" if success else "first_completed_branch",
                         "last_completed_branch_resources": exploration.get("last_completed_branch_resources"),
                         "native_submissions": exploration["native_submissions"], "exploration_seconds": proof["elapsed_seconds"],
                         "branches": exploration["branches_executed"], "wall_seconds": time.monotonic()-start}
        results.append(row)
    return {"cases": results, "size": len(results), **{
        mode: {"reached": sum(row[mode]["outcome"] == "reached" for row in results),
               "native_submissions": sum(row[mode]["native_submissions"] for row in results)}
        for mode in ("first_route", "bounded_search")}}


def verify_original(assets, task, deck, route, *, planner=None):
    evidence = route["route_evidence"]
    seed = route["core_attempts"][-1]["seed_audit_only"]
    opening = evidence["exploration"].get("controlled_opening_hand")
    opening = tuple(opening) if opening is not None else None
    projected = []
    with engine_for_goal(assets, deck, seed, selection_key=evidence.get("private_selection_key_audit_only"),
                         cb_opening_hand=opening) as engine:
        request = engine.next_decision()
        for row in route["responses"]:
            if request is None or request_digest(request) != row["request_sha256"]:
                raise ContractError("original construction route request differs from real locked replay")
            action = next(a for a in request.actions if a.action_id == row["action_id"])
            if request.observation.observer == 0:
                intent = action_intent(request, action, schema_version=2)
                if intent["operation"] in SUPPORTED_STEPS and intent["card_ids"]:
                    projected.append(intent)
                if planner is not None:
                    planner._observe(request)
            engine.submit(ActionSelection(request.context.run_id, request.duel_id, request.decision_id, action.action_id))
            if request.observation.observer == 0 and planner is not None:
                planner.accepted(request, action)
            request = engine.next_decision()
        actual = engine._observation(0)
        if (parse_json(canonical_json(asdict(actual))) != evidence["final_observation"]
                or engine.events != evidence["core_event_audit_not_policy_input"] or engine.callback_errors):
            raise ContractError("locked replay differs from the construction route's recorded settlement")
        if planner is not None:
            planner.live_cb.finish(actual)
    return projected


def construction_case(assets, task, recorded):
    deck = DeckParts.from_dict(recorded["deck"])
    native = recorded["proof"]["native_route"]
    derived = route_task(task)
    if (recorded["task_sha256"] != task.sha256 or native["task_sha256"] != derived.sha256 or
            native["deck_sha256"] != digest(deck.to_dict()) or native["status"] != "verified_success" or
            native["trajectory_sha256"] != digest(native["responses"]) or native["route_evidence"]["versions"] != assets.environment["versions"]):
        raise ContractError("verified construction handoff does not match the task, deck and period")
    intents = verify_original(assets, task, deck, native)
    projected = {"native_route": {"route_evidence": {"discovered_intents": intents}}}
    plans = plans_from_construction(task, projected, deck=deck)
    if not plans:
        raise ContractError("the recorded construction route yielded no duel segments")
    planner = DuelPlanner(own_deck=deck.main+deck.extra, plans=plans, live_cb=True)
    verify_original(assets, task, deck, native, planner=planner)
    out = planner.live_cb.result()
    if not out["status_counts"].get("reachable") or not any(row["steps"] for row in out["settled_at_boundary"]):
        raise ContractError("verified construction replay did not reach a live rebound segment")
    return dict(out, construction_task_sha256=task.sha256, deck_sha256=native["deck_sha256"],
                verified_target=derived.goal["card_id"], native_responses=len(native["responses"]),
                delivered_core_evidence_verified=True, projected_segment_count=len(intents))


def interruption_case(assets, trace, seat):
    links = {}
    interrupted = None
    for row in trace["events"]:
        if row["kind"] == 70:
            links[row["link"]] = row
        elif row["kind"] == 74:
            links.clear()
        elif row["kind"] in (75, 76):
            chain = links.get(row["link"])
            if chain and chain["player"] == seat:
                interrupted = chain
                break
    if interrupted is None:
        raise ContractError("normal replay has no own interrupted effect for this seat")
    code, desc = interrupted["public_card"], interrupted["description"]
    own = trace["profile"]["decks"][seat]+trace["profile"]["extras"][seat]
    if code not in own:
        raise ContractError("interrupted effect does not come from the actual own list")
    plan = ComboPlan("interrupted-effect-replay-witness", code, (), (("activate", (code,)),), (desc,))
    planner = DuelPlanner(own_deck=own, plans=(plan,), live_cb=True)

    @contextmanager
    def factory(root, **options):
        with assets.engine_factory(root, **options) as engine:
            submit = engine.submit

            def capture(selection):
                req = engine.pending
                if req.observation.observer == seat:
                    planner._observe(req)
                    n = len(planner.live_cb.receipts)
                    planner._observe(req)
                    if len(planner.live_cb.receipts) != n:
                        raise ContractError("an identical live window duplicated its CB receipt")
                action = next(a for a in req.actions if a.action_id == selection.action_id)
                submit(selection)
                if req.observation.observer == seat:
                    planner.accepted(req, action)

            engine.submit = capture
            yield engine
            planner.live_cb.finish(engine._observation(seat))

    proof = replay_private(assets.root, trace, engine_factory=factory)
    out = planner.live_cb.result()
    failures = [r for r in out["receipts"] if r["interruption"] is not None]
    compromises = [r["compromise"] for r in failures if r["status"] == "blocked_compromise"]
    if not proof["replay_verified"] or not compromises or not all(c["refs"] for c in compromises):
        raise ContractError("normal interrupted game did not verify a concrete compensation binding")
    return dict(out, native_replay_verified=True, interrupted_card=code, public_effect_description=desc,
                duplicate_receipts=0, interruption_windows=len({r["interruption"]["event"] for r in failures}))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline-config", type=Path, required=True)
    p.add_argument("--construction-task", type=Path, required=True)
    p.add_argument("--construction-proof", type=Path, required=True)
    p.add_argument("--interrupted-replay", type=Path, required=True)
    p.add_argument("--seat", type=int, choices=(0, 1), required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--holdout", action="store_true", help="compare first route and extra search on controlled openings")
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    assets = _assets(read_json(args.baseline_config))
    task, recorded = BuildTask.from_dict(read_json(args.construction_task)), read_json(args.construction_proof)
    construction = construction_case(assets, task, recorded)
    (args.output/"construction-route.json").write_text(canonical_json(construction)+"\n", encoding="utf-8")
    interruption = interruption_case(assets, read_json(args.interrupted_replay), args.seat)
    (args.output/"interruption-route.json").write_text(canonical_json(interruption)+"\n", encoding="utf-8")
    if args.holdout:
        comparison = heldout_cb(assets, task, DeckParts.from_dict(recorded["deck"]), args.output)
        _write(args.output/"holdout-results.json", comparison)
        print(canonical_json({k: v for k, v in comparison.items() if k != "cases"}), flush=True)
    print(canonical_json({"construction": construction["status_counts"], "interruption": interruption["status_counts"],
                          "paid": len(interruption["paid_commitments"]), "duplicate_receipts": interruption["duplicate_receipts"]}))


if __name__ == "__main__":
    main()
