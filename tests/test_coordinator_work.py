"""Coordinator workflows exercised with bound synthetic results and seat observations."""

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from tests.test_coordinator_control import DECK, ROOT, TASK, scope
from tests.test_duel_planning import card, event, window
from local_course_forecast import CourseForecast
from ygo_kito.build_contracts import BuildTask, DeckParts, digest
from ygo_kito.construction_progress import finish_feedback, feedback_for_iteration, record_optimization_feedback
from ygo_kito.contracts import Versions
from ygo_kito.coord_contracts import FeedbackPolicy
from ygo_kito.coordinator import Coordinator
from ygo_kito.coordinator_review import compare_replay_branches, review_game
from ygo_kito.duel_usage import REASON_COST, REASON_MATERIAL, construction_card_use, game_card_use
from ygo_kito.model_group import call, route_with_model
from ygo_kito.normal_duel import request_digest
from ygo_kito.validation import ContractError


def goal(key, tasks, *, priority=5, revision=1, **changes):
    return {"goal_id": key, "revision": revision, "priority": priority, "request": "Complete the assigned work.",
            "success_condition": "Return the documented result of every task.", "tasks": tasks,
            "budget": {"evaluation_attempts": 1, "replay_reviews": 1, "request_interpretations": 1}, **changes}


def task(key, kind, subject, *, after=()):
    return {"task_id": key, "kind": kind, "subject": subject, "after": list(after)}


def episode(choice=0, summoned=None):
    req = window(message=11)
    req = replace(req, context=replace(req.context, versions=Versions.from_dict(TASK.environment["versions"])))
    responses = [{"player": 0, "request_sha256": request_digest(req), "action_id": req.actions[choice].action_id}]
    events = [{"kind": 40, "player": 0}, {"kind": 11, "player": 0}]
    final = json.loads(json.dumps(req.to_dict()["observation"]))
    if summoned is not None:
        events += [{"kind": 60, "player": 0, "public_summoning_card": summoned}, {"kind": 61}]
        final = dict(final, cards=[card(summoned, "monster", visibility="public")])
    events.append({"kind": 5})
    outcome = {"winner": 1, "reason": 1}
    trace = {"responses": responses, "outcome": outcome, "events": events, "profile": {"fixture": True},
             "seed_audit_only": 7, "selection_key_audit_only": 11, "resources": {"fixture": True},
             "opponent_binding": {"fixture": True}, "final_observations": [final, None]}
    return {"source": "live-core-actor-seat", "policy_sha256": "1" * 64,
            "summary": {"trajectory_sha256": digest(responses), "native_trace_sha256": digest(trace),
                        "actor_seat": 0, "outcome": outcome},
            "steps": [{"request": req, "action_index": choice}], "_private_audit": trace}


class CoordinatorWorkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT.parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ledger = self.root / "work.sqlite3"
        self.policy = FeedbackPolicy.responsive_twenty_fifty()
        self.source = "synthetic_contract_test"
        self.host = Coordinator(self.ledger, self.policy, role="coordinator", source=self.source, create=True)
        call(self.host, "handoff.submit", {"candidate_id": "build", "parent_candidate_id": None,
             "task": TASK.to_dict(), "deck": DECK.to_dict(), "build_models": {"build_goal": "1" * 64, "build_optimizer": "2" * 64}})
        call(self.host, "forecast.register", {"forecast_id": "window", "candidate_id": "build", "probability": .8,
             "origin_role": "coordinator", "model_sha256": "a" * 64, "calibration": "pending", "scope": scope()})

    def collect(self, started):
        worker = Coordinator(self.ledger, self.policy, role="duel_worker", source=self.source)
        assigned = call(worker, "job.claim", {"job_id": started["job_id"], "worker_id": "fixture-duel"})
        report = review_game(episode(), task=TASK)
        report["recommendation"] = {"kind": "compromise", "action_id": "short", "recipient": "duel"}
        receipt = {"result_id": started["execution_id"] + "-result", "job_id": assigned["job_id"],
                   "worker_id": "fixture-duel", "forecast_id": "window", "candidate_id": "build",
                   "scope_sha256": assigned["scope_sha256"], "source": self.source, "unit": "BO1", "outcome": "loss",
                   "diagnosis": "none", "core_terminal_received": True, "audit_sha256": "b" * 64,
                   "game_reviews": [{"game_number": 1, "review": report}]}
        for _ in range(2):
            call(worker, "results.append", {"results": [receipt]})
        return receipt

    def test_priority_dependency_late_result_and_frozen_scope_reuse(self):
        match = task("match", "evaluate_duel", {"forecast_id": "window", "seed": 5, "purpose": "evaluation"})
        review = task("replay", "replay_review", {"from_task": "match"}, after=("match",))
        interpret = task("interpret", "construction_interpret", {"text": "给我一套2207珠泪竞技构筑。"})
        call(self.host, "goal.submit", goal("play-and-review", [match, review]))
        call(self.host, "goal.submit", goal("independent", [interpret]))
        waiting = call(self.host, "goal.submit", goal("awaiting", [interpret], priority=100, questions=["Which period?"]))
        self.assertEqual(waiting["status"], "waiting_for_user")
        with self.assertRaises(ContractError):
            call(self.host, "goal.submit", goal("awaiting", [interpret], revision=2))

        first = call(self.host, "work.dispatch", {"execution_id": "first"})
        self.assertEqual((first["goal_id"], first["status"]), ("play-and-review", "running"))
        self.assertEqual(call(self.host, "work.dispatch", {"execution_id": "first"}), first)
        second = call(self.host, "work.dispatch", {"execution_id": "second"})
        self.assertEqual((second["goal_id"], second["status"]), ("independent", "completed"))
        self.assertEqual(call(self.host, "work.dispatch", {"execution_id": "too-early"}), {"status": "idle"})

        call(self.host, "goal.submit", goal("play-and-review", [match, review], revision=2))
        actual = self.collect(first)
        self.assertEqual(self.host.forecast_status("window")["matches"], 1)
        self.assertEqual(self.host.forecast_status("window")["wins"], 0)
        new_host = Coordinator(self.ledger, self.policy, role="coordinator", source=self.source)
        old = call(new_host, "goal.read", {"goal_id": "play-and-review", "revision": 1})
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["executions"][0]["result"]["result_id"], actual["result_id"])
        self.assertEqual(call(new_host, "goal.read", {"goal_id": "play-and-review"})["executions"], [])

        reused = call(new_host, "work.dispatch", {"execution_id": "reuse"})
        self.assertEqual((reused["units"], reused["result"]["result_id"]), (0, actual["result_id"]))
        delivered = call(new_host, "work.dispatch", {"execution_id": "review"})
        self.assertEqual(delivered["result"], {"result_id": actual["result_id"], "game_numbers": [1]})
        self.assertEqual(call(new_host, "goal.read", {"goal_id": "play-and-review"})["status"], "completed")

        payload = self.root / "read.json"
        payload.write_text(json.dumps({"schema_version": 1, "id": "review", "method": "result.read",
                                      "params": {"result_id": actual["result_id"]}}), encoding="utf-8")
        policy_path = self.root / "policy.json"
        policy_path.write_text(json.dumps(self.policy.to_dict()), encoding="utf-8")
        cli = subprocess.run([sys.executable, "-B", "-m", "ygo_kito", "coordinator-call", str(payload),
                              "--ledger", str(self.ledger), "--source", self.source, "--feedback-policy", str(policy_path)],
                             cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8")
        retrieved = json.loads(cli.stdout)["result"]
        self.assertEqual(retrieved["outcome"], "loss")
        self.assertEqual(retrieved["game_reviews"][0]["review"]["recommendation"]["kind"], "compromise")
        with new_host._db() as db, db:
            db.execute("INSERT INTO alerts VALUES(?,?,?,?)", ("window", "reevaluate", 20, "{}"))
        blocked = dict(match, subject=dict(match["subject"], seed=6))
        call(new_host, "goal.submit", goal("blocked-window", [blocked]))
        self.assertEqual(call(new_host, "work.dispatch", {"execution_id": "deferred"}), {"status": "idle"})

    def test_scoped_card_roles_drive_optimizer_receipt_and_policy_work(self):
        required = {row["card_id"] for row in TASK.requirements if row["minimum"]}
        counter, ordinary, policy_card, unknown = sorted(set(DECK.main) - required)[:4]
        for code, disposition in ((counter, "rare_counter"), (ordinary, "optimizer_review"),
                                  (policy_card, "policy_review")):
            call(self.host, "usage.role.register", {"candidate_id": "build", "review_id": "role-" + str(code),
                 "card_id": code, "disposition": disposition, "function": "A contextual reviewed function.",
                 "evidence_sha256": "c" * 64})
        listed = [counter, ordinary, policy_card, unknown]
        rows = [dict(match_id=f"trial-{i}", game_number=1, status="completed", data={"artifact_id": f"episode-{i}"},
                     card_use={"construction_sha256": digest(DECK.to_dict()), "task_sha256": TASK.sha256,
                               "listed": listed, "used": {}, "opportunities": {str(code): "window-1" for code in listed}})
                for i in range(20)]
        controller = object.__new__(CourseForecast)
        controller.host = self.host
        controller.value = {"active_candidate": "build"}
        controller.course = SimpleNamespace(_task=lambda: TASK, deck=DECK, stage=lambda: "bots-bo1",
            records=[{"stage": "bots-bo1", "purpose": "train", "receipts": rows}])
        review = controller._review_card_use()
        dispositions = {row["card_id"]: row for row in review["dispositions"]}
        self.assertEqual(dispositions[counter]["disposition"], "rare_counter")
        self.assertEqual(dispositions[unknown]["disposition"], "role_evidence_needed")
        self.assertEqual(dispositions[policy_card]["disposition"], "policy_review")
        self.assertEqual(len(review["optimization_feedback"]), 1)

        session = SimpleNamespace(task=TASK, optimization_feedback=[])
        record_optimization_feedback(session, review["optimization_feedback"][0])
        messages, _, receipts = feedback_for_iteration(session, DECK, 1)
        self.assertIn(f"Review slot {ordinary}", messages[0]["message"])
        finish_feedback(receipts, DECK)
        self.assertEqual(receipts[0]["status"], "reviewed_unverified")
        indexed = episode()
        indexed.pop("_private_audit")
        self.host.work_index = SimpleNamespace(artifact=lambda ident: {"family": "duel", "payload": indexed,
            "payload_sha256": "e" * 64})
        dispatched = call(self.host, "work.dispatch", {"execution_id": "policy-review"})
        self.assertEqual(dispatched["goal_id"], dispositions[policy_card]["policy_review_goal_id"])
        self.assertEqual(dispatched["result"]["review"]["decisions_for_review"][0]["decision_id"], "window-1")

    def test_ranking_dataset_requires_both_observed_receipts_with_shared_budget(self):
        def decision(units):
            model = SimpleNamespace(control=lambda *_args, **_kwargs: {
                "route": "build_optimizer", "budget_units": units, "model_sha256": "a" * 64,
                "calibration": "pending", "mode": "learned_control", "features_sha256": "b" * 64})
            plan, _ = route_with_model(self.host, model, "build", "window", 3,
                                      features=[0.] * 64, allowed_routes=["build_optimizer"])
            return plan["cycle_decision_seq"]

        preferred, other = decision(2), decision(1)
        pair = {"comparison_id": "reviewed-pair", "preferred_seq": preferred, "other_seq": other,
                "budget_seconds": 10., "evidence_sha256": "c" * 64}
        self.host.finish_cycle(preferred, executed_units=2, elapsed_seconds=8., paused=False)
        with self.assertRaises(ContractError):
            call(self.host, "ranking.dataset", {"comparisons": [pair]})
        self.host.finish_cycle(other, executed_units=1, elapsed_seconds=4., paused=False)
        dataset = call(self.host, "ranking.dataset", {"comparisons": [pair]})
        self.assertEqual(dataset["source"], self.source)
        self.assertEqual(dataset["pairs"][0]["evidence"]["preferred_seconds"], 8.)
        self.assertEqual(dataset["pairs"][0]["evidence"]["other_seconds"], 4.)
        with self.assertRaises(ContractError):
            call(self.host, "ranking.dataset", {"comparisons": [dict(pair, budget_seconds=7.)]})


class CoordinatorReviewTests(unittest.TestCase):
    def test_card_use_keeps_native_use_and_sideboard_deduplicated(self):
        own = {"controller": 0, "zone": "monster", "sequence": 1}
        grave = {"controller": 0, "zone": "graveyard", "sequence": 0}
        history = [event("material", "move", 50, (1,), locations=[own, grave], reason=REASON_MATERIAL),
                   event("cost", "move", 50, (3,), locations=[own, grave], reason=REASON_COST)]
        observation = window(history=history).observation
        original, sided = DeckParts((1,), side=(3,)), DeckParts((3,), side=(1,))
        version = digest(original.to_dict())
        rows = [{"match_id": "sample", "game_number": number, "status": "completed",
                 "card_use": dict(game_card_use(deck, observation, ()), construction_sha256=version)}
                for number, deck in enumerate((original, sided), 1)]
        observed = construction_card_use(rows + [rows[-1]], version)
        self.assertEqual(observed["completed_games"], 2)
        self.assertEqual([(r["card_id"], r["listed_games"], r["used_games"]) for r in observed["cards"]],
                         [(1, 1, 1), (3, 1, 1)])

    def test_replayed_compromise_is_usable_with_unknown_original_reachability(self):
        code = next(code for code in DECK.main if code not in {r["card_id"] for r in TASK.requirements})
        raw = TASK.to_dict()
        raw["goal"] = {"kind": "normal_summon", "card_id": code,
                       "starting_conditions": {"player": 0, "turn": 1, "requires_opening_hand": [code]}}
        raw["requirements"].append({"zone": "main", "card_id": code, "minimum": 1, "maximum": 3})
        compromise = BuildTask.from_dict(raw)
        played, alternative = episode(), episode(1, summoned=code)
        result = compare_replay_branches(TASK, played, alternative, compromise_task=compromise, budget_stop="limit")
        self.assertEqual(result["original_reachability"], "unknown")
        self.assertEqual(result["budget_stop"], "limit")
        self.assertEqual(result["recommendation"]["action_id"], "short")
        self.assertEqual(result["actual_action_id"], "long")
        wrong = deepcopy(alternative)
        wrong["_private_audit"]["seed_audit_only"] = 19
        with self.assertRaises(ContractError):
            compare_replay_branches(TASK, played, wrong, compromise_task=compromise)
