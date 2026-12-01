"""Coordinator workflows exercised with bound synthetic results and seat observations."""

from copy import deepcopy
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests.test_coordinator_control import DECK, ROOT, TASK, scope
from tests.test_duel_planning import card, event, window
from local_course_forecast import CourseForecast
from ygo_kito.build_contracts import BuildTask, DeckParts, digest
from ygo_kito.construction_progress import finish_feedback, feedback_for_iteration, record_optimization_feedback
from ygo_kito.contracts import Versions
from ygo_kito.coord_contracts import FeedbackPolicy
from ygo_kito.coordinator import Coordinator
from ygo_kito.coordinator_review import compare_replay_branches, review_game
from ygo_kito.coordinator_task_ranker import CoordinatorTaskRanker, compare_heldout
from ygo_kito.coordinator_work import WorkGoals
from ygo_kito.coordinator_work_runner import check_route, construct
from ygo_kito.duel_usage import REASON_COST, REASON_MATERIAL, construction_card_use, game_card_use
from ygo_kito.model_group import call, route_with_model
from ygo_kito.normal_duel import request_digest
from ygo_kito.validation import ContractError


def _cli_env():
    existing = os.environ.get("PYTHONPATH", "")
    parts = [str(ROOT / "src"), str(ROOT)]
    if existing:
        parts.append(existing)
    return dict(os.environ, PYTHONPATH=os.pathsep.join(parts))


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
    def test_interpret_latest_in_loaded_period_with_bound_catalog(self):
        self.host.release = SimpleNamespace(assets=SimpleNamespace(
            period_context={"period_id":"2022-07", "release_cutoff":"2022-09-30"},
            rows={11:{"name":"Fixture"}}), analyze_request=lambda *_: {})
        job = task("interpret", "construction_interpret",
                   {"text":"Build a Plant deck for the latest OCG format. The end board must include Fixture."})
        call(self.host, "goal.submit", goal("latest-host", [job]))
        verdict = call(self.host, "work.dispatch", {"execution_id":"latest"})
        self.assertEqual(verdict["status"], "completed")
        parsed = verdict["result"]["formal_request"]
        self.assertEqual(parsed["period_id"], "2022-07")
        self.assertEqual(parsed["play_constraints"]["endboard"]["cards"][0]["card_id"], 11)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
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
                             cwd=ROOT, env=_cli_env(), check=True, capture_output=True, text=True, encoding="utf-8")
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

    def test_work_ranking_uses_observed_alternatives_and_restored_weights(self):
        archived = episode()
        decision_id = archived["steps"][0]["request"].decision_id
        self.host.work_index = SimpleNamespace(artifact=lambda _: {
            "family": "duel", "payload_sha256": "a" * 64, "payload": archived})

        def review_goal(key, artifact):
            subject = {"artifact_id": artifact}
            return goal(key, [task("full", "replay_review", subject),
                              task("focused", "replay_review", dict(subject, decision_id=decision_id))],
                        budget={"replay_reviews": 1})

        def comparison(key):
            for arm, index in (("other", 0), ("preferred", 1)):
                execution_id = key + "-" + arm
                call(self.host, "goal.submit", review_goal(execution_id, key))
                receipt = WorkGoals(self.host).dispatch({"execution_id": execution_id},
                                                       selector=lambda _context, _options: index)
                self.assertGreater(receipt["timing"]["elapsed_seconds"], 0)
                self.assertGreaterEqual(receipt["dispatch"]["wait_seconds"], 0)
            return {"comparison_id": key, "preferred_execution_id": key + "-preferred",
                    "other_execution_id": key + "-other", "budget_seconds": 5.,
                    "evidence_sha256": "b" * 64, "resolved_problems": {"preferred": 1, "other": 0}}

        training, heldout = (call(self.host, "ranking.dataset", {"scope": "work", "comparisons": [comparison(key)]})
                             for key in ("training", "holdout"))
        fitted, report = compare_heldout(training, heldout, fixed_order=[], steps=30)
        self.assertEqual(report["choices"][0], {"comparison_id": "holdout", "ranker": "preferred", "fixed": "other"})
        restored = CoordinatorTaskRanker.restore(fitted.state(), source=self.source)
        host = Coordinator(self.ledger, self.policy, role="coordinator", source=self.source,
                           work_index=self.host.work_index, work_ranker=restored)
        call(host, "goal.submit", review_goal("live", "holdout"))
        picked = call(host, "work.dispatch", {"execution_id": "learned"})
        self.assertEqual(picked["task"]["task_id"], "focused")
        self.assertEqual(picked["dispatch"]["model_sha256"], report["trained_model_sha256"])
        self.assertEqual(call(host, "work.dispatch", {"execution_id": "learned"}), picked)
        with self.assertRaises(ContractError):
            compare_heldout(training, training, fixed_order=[], steps=1)

    def test_heldout_uses_measured_arms_and_rejects_reused_cohorts(self):
        raw = TASK.to_dict()
        code = next(code for code in DECK.main if code != TASK.goal["card_id"])
        raw["goal"] = {"kind": "normal_summon", "card_id": code,
                       "starting_conditions": {"player": 0, "turn": 1, "requires_opening_hand": [code]}}
        raw["requirements"].append({"zone": "main", "card_id": code, "minimum": 1, "maximum": 3})
        call(self.host, "handoff.submit", {"candidate_id": "other-build", "parent_candidate_id": None,
             "task": BuildTask.from_dict(raw).to_dict(), "deck": DECK.to_dict(),
             "build_models": {"build_goal": "1" * 64, "build_optimizer": "2" * 64}})
        call(self.host, "forecast.register", {"forecast_id": "other-window", "candidate_id": "other-build", "probability": .8,
             "origin_role": "coordinator", "model_sha256": "a" * 64, "calibration": "pending", "scope": scope()})

        def comparison(candidate, forecast):
            sequences = []
            for units in (2, 1):
                model = SimpleNamespace(control=lambda *_args, **_kwargs: {
                    "route": "build_optimizer", "budget_units": units, "model_sha256": "a" * 64,
                    "calibration": "pending", "mode": "learned_control", "features_sha256": "b" * 64})
                plan, _ = route_with_model(self.host, model, candidate, forecast, 2,
                                          features=[0.] * 64, allowed_routes=["build_optimizer"])
                seq = plan["cycle_decision_seq"]
                self.host.finish_cycle(seq, executed_units=units, elapsed_seconds=2. * units, paused=False, wait_seconds=float(units))
                sequences.append(seq)
            specification = {"comparison_id": forecast, "preferred_seq": sequences[0], "other_seq": sequences[1],
                             "budget_seconds": 4., "evidence_sha256": "c" * 64, "resolved_problems": {"preferred": 2, "other": 0}}
            return specification, call(self.host, "ranking.dataset", {"comparisons": [specification]})

        train_spec, training = comparison("build", "window")
        test_spec, heldout = comparison("other-build", "other-window")
        order = ["build_goal", "build_optimizer", "train_duel", "evaluate_duel"]
        _, report = compare_heldout(training, heldout, fixed_order=order, steps=12)
        self.assertEqual(report["totals"]["ranker"]["problems_per_hour"], 1200.)
        self.assertEqual(report["totals"]["fixed"]["mean_wait_seconds"], 1.)
        self.assertEqual(report["totals"]["fixed"]["selection_quality"], 0.)
        with self.assertRaises(ContractError):
            compare_heldout(training, training, fixed_order=order, steps=12)
        manifest, policy = self.root / "comparisons.json", self.root / "policy.json"
        manifest.write_text(json.dumps({"training": [train_spec], "holdout": [test_spec], "fixed_order": order,
                                        "steps": 12}), encoding="utf-8")
        policy.write_text(json.dumps(self.policy.to_dict()), encoding="utf-8")
        cli = subprocess.run([sys.executable, "-B", "-m", "ygo_kito", "coordinator-rank-evaluate", str(manifest),
                              "--ledger", str(self.ledger), "--source", self.source, "--feedback-policy", str(policy)],
                             cwd=ROOT, env=_cli_env(), check=True, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(json.loads(cli.stdout), report)

    def test_host_route_checks_the_exact_ordered_deck_and_never_reuses_a_subject(self):
        source = {"task": TASK.to_dict(), "deck": DECK.to_dict(), "inference": {"status": "bounded_inference_unknown"}}
        route = task("route", "route_check", {"task_sha256": TASK.sha256,
          "deck_sha256": digest(DECK.to_dict()), "input_sha256": digest(source)})
        call(self.host, "goal.submit", goal("conditional", [route], budget={"route_checks": 1}))
        self.assertEqual(call(self.host, "work.dispatch", {"execution_id": "unconfigured"}), {"status": "idle"})
        assets = Mock()
        loader = Mock(return_value=assets)
        reordered = DeckParts(tuple(reversed(DECK.main)), DECK.extra, DECK.side)
        wrong = dict(source, deck=reordered.to_dict())
        self.assertEqual(check_route(self.host, "check", wrong, loader, resource_binding="root"), {"status": "idle"})
        loader.assert_not_called()
        with patch("ygo_kito.basic_cb_inference.infer_basic_cb") as live:
            receipt = check_route(self.host, "check", source, loader, resource_binding="root")
            self.assertEqual(receipt["status"], "waiting_evidence")
            self.assertEqual(check_route(self.host, "check", source, loader, resource_binding="root"), receipt)
            live.assert_not_called()
        assets.validate.assert_called_once_with(TASK, DECK)
        with self.assertRaises(ContractError):
            check_route(self.host, "check", wrong, loader, resource_binding="root")

    def test_construction_work_resumes_the_backend_session(self):
        from ygo_kito.construction_logic import LogicTag

        subject = {"request": "堆墓", "task": TASK.to_dict(), "required_tags": [asdict(LogicTag("effect", "送墓"))]}
        call(self.host, "goal.submit", goal("construct", [task("build", "construction_build", subject)],
                                          budget={"construction_sessions": 1}))
        backend = Mock()
        paused = {"session_id": "owned-session", "revision": 1, "task_sha256": TASK.sha256,
                  "active": False, "status": "paused", "stop_reason": "host_interrupted"}
        backend.start.return_value = paused
        old = construct(self.host, "construct-run", backend, {"state_root": "same"})
        self.assertEqual(old["construction_progress"], paused)
        backend.continue_session.return_value = dict(paused, active=True, status="running")
        backend.progress.return_value = dict(paused, revision=2, status="finished", construction_passed=True,
                                             candidate=DECK.to_dict())
        restored_host = Coordinator(self.ledger, self.policy, role="coordinator", source=self.source)
        receipt = construct(restored_host, "construct-run", backend, {"state_root": "same"}, resume=True)
        self.assertEqual((receipt["status"], receipt["result"]["session_id"]), ("completed", "owned-session"))
        self.assertEqual(construct(restored_host, "construct-run", backend, {"state_root": "same"}), receipt)
        backend.continue_session.assert_called_once()
        backend.progress.assert_called_once_with({"session_id": "owned-session"})
        with self.assertRaises(ContractError):
            construct(restored_host, "construct-run", backend, {"state_root": "different"})

    def test_construction_work_deadline_returns_a_saved_pause(self):
        from ygo_kito.construction_logic import LogicTag

        subject = {"request": "堆墓", "task": TASK.to_dict(), "required_tags": [asdict(LogicTag("effect", "送墓"))]}
        call(self.host, "goal.submit", goal("construct", [task("build", "construction_build", subject)],
                                          budget={"construction_sessions": 1}))
        backend = Mock()
        running = {"session_id": "owned-session", "revision": 1, "attempt": 2, "task_sha256": TASK.sha256,
                   "active": True, "status": "running"}
        backend.start.return_value = backend.cancel.return_value = running
        paused = dict(running, revision=2, active=False, status="paused", stop_reason="user_pause")
        backend.progress.return_value = paused
        with patch("ygo_kito.coordinator_work_runner.time.monotonic", side_effect=(0., 2.)):
            receipt = construct(self.host, "construct-run", backend, {"state_root": "same"}, work_seconds=1.)
        backend.cancel.assert_called_once_with({"session_id": "owned-session", "attempt": 2})
        self.assertEqual(receipt["construction_progress"], paused)
        self.assertEqual(call(self.host, "goal.read", {"goal_id": "construct"})["remaining"]["construction_sessions"], 0)

    def test_fixed_training_keeps_scope_across_reopen_and_completes_only_on_a_matched_pair(self):
        call(self.host, "goal.submit", goal("fixed", [task("train", "fixed_deck_training",
            {"candidate_id": "build", "forecast_id": "window", "course_id": "course"})], budget={"training_matches": 1}))
        binding = {"candidate_id": "build", "forecast_id": "window", "course_id": "course",
                   "match_id": "course-train-1", "task_sha256": TASK.sha256, "deck_sha256": digest(DECK.to_dict()),
                   "ordered_deck_sha256": digest(DECK.to_dict()), "duel_model_sha256": "3" * 64}

        def plan(host, allowed, selected, weights=binding):
            model = SimpleNamespace(control=lambda *_args, **kw: {
                "route": kw["allowed_routes"][0] if selected is None else selected, "budget_units": kw["max_units"],
                "model_sha256": "a" * 64, "calibration": "pending", "mode": "learned_control", "features_sha256": "b" * 64})
            return route_with_model(host, model, "build", "window", 3, features=[0.] * 64,
                                    allowed_routes=allowed, fixed_training=lambda: weights)[0]

        blocked = plan(self.host, ["build_optimizer", "stop"], "build_optimizer")
        self.assertNotIn("fixed_training_work", blocked)
        planned = plan(self.host, ["train_duel", "build_optimizer", "stop"], None)
        assigned = planned["fixed_training_work"]
        self.assertEqual((planned["action"], planned["budget_units"]), ("train_duel", 1))
        resumed = Coordinator(self.ledger, self.policy, role="coordinator", source=self.source)
        self.assertEqual(plan(resumed, ["train_duel"], None)["fixed_training_work"], assigned)
        with self.assertRaises(ContractError):
            plan(resumed, ["train_duel"], None, dict(binding, match_id="different"))

        controller = object.__new__(CourseForecast)
        controller.host, controller.policy, controller.save = resumed, self.policy, Mock()
        controller.value = {"pending_training": dict(binding, scope=scope(), fixed_training_work=assigned,
            comparison_before_forecast_id="window"), "active_forecast": "window", "trained_artifacts": ["actual-episode"]}
        controller.course = SimpleNamespace(deck=DECK, _task=lambda: TASK, bots={"fixture-opponent": {"deck": DECK}},
            models=SimpleNamespace(versions=lambda: {"duel": "7" * 64}),
            data_index=SimpleNamespace(artifact=lambda *_args, **_kwargs: {"payload_sha256": "8" * 64}),
            records=[{"match_id": binding["match_id"], "stage": "bots-bo1", "purpose": "train", "format": "bo1",
                      "complete": True, "receipts": [{"kind": "course-small-game-host-receipt", "status": "completed",
                      "model_update_completed": True, "sample_policy_sha256": "3" * 64,
                      "data": {"artifact_id": "actual-episode"}, "update": {"changed_parameter_elements": 2}}]}])
        controller._actor_identity = lambda: "4" * 64
        controller._public_features = lambda *_args: [0.] * 64
        controller._register_window = Mock(return_value="trained-window")
        self.assertEqual(controller.train_closed_outcomes(), "trained_waiting_comparison")
        self.assertIsNone(controller.value["pending_training"])
        self.assertEqual(call(resumed, "goal.read", {"goal_id": "fixed"})["executions"][0]["result"]["artifact_id"],
                         "actual-episode")
        call(resumed, "forecast.register", {"forecast_id": "trained-window", "candidate_id": "build", "probability": .8,
             "origin_role": "coordinator", "model_sha256": "a" * 64, "calibration": "pending", "scope": scope("4")})
        worker = Coordinator(self.ledger, self.policy, role="duel_worker", source=self.source)
        for fid, result_id, seed, result in (("window", "prior-loss", 9, "loss"),
              ("trained-window", "mismatched", 10, "win"), ("trained-window", "new-win", 9, "win")):
            call(resumed, "job.schedule", {"job_id": result_id + "-job", "forecast_id": fid, "seed": seed, "purpose": "evaluation"})
            assigned_job = call(worker, "job.claim", {"job_id": result_id + "-job", "worker_id": "fixture"})
            result = {"result_id": result_id, "job_id": assigned_job["job_id"], "worker_id": "fixture",
                "forecast_id": fid, "candidate_id": "build", "scope_sha256": assigned_job["scope_sha256"],
                "source": self.source, "unit": "BO1", "outcome": result, "diagnosis": "none", "core_terminal_received": True,
                "audit_sha256": "c" * 64, "scenario_sha256": "e" * 64}
            call(worker, "results.append", {"results": [result]})
        compare = {"execution_id": assigned["execution_id"], "pairs": [{"before_result_id": "prior-loss", "after_result_id": "mismatched"}]}
        with self.assertRaises(ContractError):
            call(resumed, "work.training.compare", compare)
        compare["pairs"][0]["after_result_id"] = "new-win"
        result = call(resumed, "work.training.compare", compare)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["comparison"]["wins_after"], 1)
        self.assertEqual(call(resumed, "work.training.compare", compare), result)

    def test_authorized_course_evaluator_collects_the_queued_job_and_records_its_actual_cycle(self):
        evaluate = task("evaluate", "evaluate_duel", {"forecast_id": "window", "seed": 0, "purpose": "evaluation"})
        call(self.host, "goal.submit", goal("one-evaluation", [evaluate]))
        started = call(self.host, "work.dispatch", {"execution_id": "eval-dispatch"})
        model = SimpleNamespace(control=lambda *_args, **_kwargs: {
            "route": "evaluate_duel", "budget_units": 1, "model_sha256": "a" * 64,
            "calibration": "pending", "mode": "learned_control", "features_sha256": "b" * 64})
        plan, _ = route_with_model(self.host, model, "build", "window", 1, features=[0.] * 64, allowed_routes=["evaluate_duel"])
        controller = object.__new__(CourseForecast)
        controller.host, controller.policy, controller.save, controller.stop = self.host, self.policy, Mock(), None
        controller.value = {"pending_evaluation": None, "monitor_cursor": 23}
        controller.course = SimpleNamespace(config={"evaluation_pairs": {"validation": [[3, 4]]}})
        controller._window_models = Mock()
        controller.require_formal_duel = Mock()
        controller._run_monitor_job = Mock(return_value={"outcome": "loss", "diagnosis": "none",
            "core_terminal_received": True, "audit_sha256": "d" * 64, "scenario_sha256": "c" * 64})
        seq = plan["cycle_decision_seq"]
        self.assertEqual(controller.evaluate(1, decision_seq=seq, work_job=started["job_id"]), 1)
        controller.require_formal_duel.assert_called_once_with("validation")
        self.assertEqual(controller._run_monitor_job.call_args.kwargs["scene"], 0)
        self.assertEqual(controller.value["monitor_cursor"], 23)
        self.assertIsNone(controller.value["pending_evaluation"])
        result = call(self.host, "goal.read", {"goal_id": "one-evaluation"})["executions"][0]["result"]
        cycle = self.host.finish_cycle(seq, executed_units=1, elapsed_seconds=.1, paused=False)
        self.assertEqual(cycle["evaluation_result_ids"], [result["result_id"]])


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
