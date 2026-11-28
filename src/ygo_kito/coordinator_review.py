"""Scoped observations and follow-up evidence for the coordinator."""

import json

from .build_contracts import digest
from .contracts import DecisionRequest, Versions
from .duel_usage import construction_card_use
from .model_auxiliary import align_observations, evaluate_game, negation_evidence
from .normal_duel import request_digest
from .validation import ContractError, canonical_json, integer


def review_card_use(task, deck, candidate_id, games, roles):
    """Route low use using the reviewed job of each card in this construction."""
    deck_sha = digest(deck.to_dict())
    canonical_deck_sha = digest({zone: sorted(cards) for zone, cards in deck.to_dict().items()})
    usage = construction_card_use(games, deck_sha, task_sha256=task.sha256)
    scoped_roles = {r["card_id"]: r for r in roles if r["candidate_id"] == candidate_id
                    and r["task_sha256"] == task.sha256 and r["deck_sha256"] == canonical_deck_sha}
    required = {r["card_id"] for r in task.requirements if r["minimum"] > 0}
    dispositions, feedback = [], []
    for row in usage["severely_low_cards"]:
        code = row["card_id"]
        role = scoped_roles.get(code)
        decision = ("keep_task_requirement" if code in required else
                    role["disposition"] if role is not None else "role_evidence_needed")
        item = {"card_id": code, "disposition": decision, "observation": row,
                "role_review_id": role["review_id"] if role is not None else None}
        dispositions.append(item)
        if decision == "optimizer_review":
            issue = (f"Review slot {code}. It was used in {row['used_games']} of {row['listed_games']} listed games "
                     f"with {row['known_opportunity_games']} observed opportunity games. "
                     f"Evaluate alternatives for this function under the original task: {role['function']}")
            feedback.append({"feedback_id": "card-use-" + digest([task.sha256, deck_sha, item])[:32],
                             "source": "coordinator", "task_sha256": task.sha256,
                             "candidate_sha256": deck_sha, "issue": issue})
    return {"candidate_id": candidate_id, "task_sha256": task.sha256, "usage": usage,
            "dispositions": dispositions, "optimization_feedback": feedback}


def _played_windows(episode):
    summary = episode["summary"]
    seat = integer(summary["actor_seat"], "review actor seat", 0, 1)
    if episode["source"] != "live-core-actor-seat" or not episode["steps"] or episode.get("truncated", False):
        raise ContractError("review requires a completed seat-bound episode")
    windows = {}
    for step in episode["steps"]:
        request = step["request"]
        if not isinstance(request, DecisionRequest):
            request = DecisionRequest.from_dict(request)
        if request.observation.observer != seat or request.context.seed is not None:
            raise ContractError("review requires the sampled seat's seed-free windows")
        index = integer(step["action_index"], "played action", 0, len(request.actions) - 1)
        identity = request_digest(request)
        if identity in windows:
            raise ContractError("duplicate played decision fingerprint")
        windows[identity] = (request, request.actions[index].action_id)
    return windows


def _native_trace(episode):
    trace = episode.get("_private_audit")
    if trace is None:
        return None
    if (not isinstance(trace, dict) or not isinstance(trace.get("responses"), list)
            or not isinstance(trace.get("events"), list) or not 0 < len(trace["events"]) <= 100000
            or not 0 < len(trace["responses"]) <= 10000 or not isinstance(trace["events"][-1], dict)):
        raise ContractError("bounded native replay events and responses required")
    if (digest(trace) != episode["summary"].get("native_trace_sha256")
            or digest(trace["responses"]) != episode["summary"]["trajectory_sha256"]
            or trace.get("outcome") != episode["summary"]["outcome"]
            or trace["events"][-1].get("kind") != 5):
        raise ContractError("native replay differs from the recorded terminal episode")
    return trace


def _replay_steps(windows):
    return {"steps": [{"request": json.loads(canonical_json(request.to_dict()))} for request, _ in windows.values()]}


def review_game(episode, *, task=None, decision_id=None, release=None):
    """Summarize a closed game using only its actual recorded seat and native evidence."""
    windows = _played_windows(episode)
    summary = episode["summary"]
    seat = summary["actor_seat"]
    trace = _native_trace(episode)
    report = {"kind": "seat-game-review-v1", "trajectory_sha256": summary["trajectory_sha256"],
              "policy_sha256": episode["policy_sha256"], "actor_seat": seat,
              "outcome": summary["outcome"], "task_sha256": task.sha256 if task is not None else None,
              "decision_count": len(windows), "original_reachability": "unknown" if task is not None else "unspecified",
              "recommendation": None}
    if decision_id is not None and not any(request.decision_id == decision_id for request, _ in windows.values()):
        raise ContractError("reviewed decision is absent from the recorded seat")
    report["decisions_for_review"] = [
        {"decision_id": request.decision_id, "observation_sha256": identity, "actual_action_id": action,
         "turn": request.observation.turn, "alternative_action_ids": [a.action_id for a in request.actions if a.action_id != action][:12]}
        for identity, (request, action) in windows.items()
        if (request.decision_id == decision_id if decision_id is not None else len(request.actions) > 1)][:12]
    if release is not None:
        request = next((req for req, _ in windows.values() if req.decision_id == decision_id), None)
        if request is None:
            request = list(windows.values())[-1][0]
        report["cognition"] = release.analyze_observation(request.observation)
    if trace is not None:
        report["opponent_negations"] = negation_evidence(trace["events"], seat)[:16]
        if task is not None:
            try:
                measured = evaluate_game(task.to_dict(), trace, _replay_steps(windows), seat)
            except ValueError:
                report["declared_outcome"] = {"status": "unmatched_observation"}
            else:
                report["declared_outcome"] = {"status": measured["status"], "metrics": measured["metrics"],
                                              "resource_cost_events": measured.get("resource_cost_events_to_goal", [])[:16]}
    return report


def compare_replay_branches(task, played, alternative, *, compromise_task=None, budget_stop=None):
    """Compare an executed alternative from the first identical actor-visible fork."""
    left, right = _native_trace(played), _native_trace(alternative)
    seat = played["summary"]["actor_seat"]
    binding = ("profile", "resources", "seed_audit_only", "selection_key_audit_only", "opponent_binding")
    if (left is None or right is None or seat != alternative["summary"]["actor_seat"]
            or played["policy_sha256"] != alternative["policy_sha256"]
            or any(k not in left or k not in right or left[k] != right[k] for k in binding)):
        raise ContractError("branch comparison requires the same frozen native scope")
    base_windows, other_windows = _played_windows(played), _played_windows(alternative)
    for before, after in zip(left["responses"], right["responses"]):
        if before != after:
            start = after["request_sha256"]
            if (before["player"] != seat or after["player"] != seat or before["request_sha256"] != start
                    or start not in base_windows or start not in other_windows):
                raise ContractError("branch comparison did not start at the same legal actor window")
            request, actual = base_windows[start]
            chosen = other_windows[start][1]
            if actual != before["action_id"] or chosen != after["action_id"] or actual == chosen:
                raise ContractError("native branch actions differ from their recorded seat actions")
            break
    else:
        raise ContractError("no differing legal actor action in the replay pair")
    if (request.context.versions != Versions.from_dict(task.environment["versions"]) or
            (compromise_task is not None and compromise_task.environment != task.environment)):
        raise ContractError("review task differs from the frozen replay rules")

    def reached(goal, trace, windows):
        steps = _replay_steps(windows)
        fork = next(index for index, _, identity in align_observations(trace, steps, seat) if identity == start)
        measured = evaluate_game(goal.to_dict(), trace, steps, seat)
        return any(row["goal_completion_event_index"] > fork and row["declared_effect_requirements_satisfied"]
                   for row in measured.get("goal_witnesses", ()))

    original = reached(task, right, other_windows) or reached(task, left, base_windows)
    compromise = (compromise_task is not None and reached(compromise_task, right, other_windows)
                  and not reached(compromise_task, left, base_windows))
    return {"kind": "seat-replay-branch-review-v1", "task_sha256": task.sha256, "decision_id": request.decision_id,
            "observation_sha256": start, "actual_action_id": actual, "alternative_action_id": chosen,
            "played_trajectory_sha256": played["summary"]["trajectory_sha256"],
            "alternative_trajectory_sha256": alternative["summary"]["trajectory_sha256"],
            "original_reachability": "reachable_in_replayed_scope" if original else "unknown",
            "endpoint_scope": "observed_declared_outcome", "budget_stop": budget_stop,
            "recommendation": {"kind": "compromise", "action_id": chosen, "task_sha256": compromise_task.sha256,
                               "recipient": "duel"} if compromise else None}
