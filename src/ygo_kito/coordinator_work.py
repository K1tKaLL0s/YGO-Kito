"""Versioned work goals backed by the coordinator's existing SQLite ledger."""

import json
from itertools import groupby
import math
import time

from .agent_registry import identifier
from .build_contracts import digest
from .coord_contracts import sha256
from .validation import ContractError, array, canonical_json, fields, integer, member, strings, text

KINDS = {"replay_review": "replay_reviews", "construction_interpret": "request_interpretations",
         "evaluate_duel": "evaluation_attempts", "construction_build": "construction_sessions",
         "route_check": "route_checks", "fixed_deck_training": "training_matches"}
HOST_KINDS = {"construction_build", "route_check"}
RPC_KINDS = tuple(kind for kind in KINDS if kind not in HOST_KINDS | {"fixed_deck_training"})


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='work_goals'").fetchone() is not None


def _initialize(db):
    db.execute("CREATE TABLE IF NOT EXISTS work_goals("
               "goal_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(goal_id,revision))")
    db.execute("CREATE TABLE IF NOT EXISTS work_executions("
               "seq INTEGER PRIMARY KEY, execution_id TEXT NOT NULL UNIQUE, goal_id TEXT NOT NULL, revision INTEGER NOT NULL, "
               "task_id TEXT NOT NULL, resource TEXT NOT NULL, units INTEGER NOT NULL, job_id TEXT UNIQUE REFERENCES jobs(id), "
               "state TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(goal_id,revision,task_id), "
               "FOREIGN KEY(goal_id,revision) REFERENCES work_goals(goal_id,revision))")


def _goal_request(value):
    d = fields(value, {"goal_id", "revision", "request", "success_condition", "priority", "budget", "tasks"},
               {"constraints", "preferences", "questions", "answers"})
    identifier(d["goal_id"])
    integer(d["revision"], "goal revision", 1)
    integer(d["priority"], "goal priority", 0, 100)
    for key in ("request", "success_condition"):
        if len(text(d[key], key)) > 4096:
            raise ContractError("work goal text exceeds its bound")
    budget = fields(d["budget"], set(), set(KINDS.values()))
    for resource, units in budget.items():
        integer(units, resource, 0, 10000)
    tasks = array(d["tasks"], "work tasks")
    integer(len(tasks), "work task count", 1, 128)
    known = {}
    for item in tasks:
        task = fields(item, {"task_id", "kind", "subject", "after"})
        task_id = identifier(task["task_id"])
        kind = member(task["kind"], "work kind", tuple(KINDS))
        if task_id in known or not set(strings(task["after"], "work dependency")) <= known.keys():
            raise ContractError("work dependencies must refer to earlier distinct task IDs")
        subject = task["subject"]
        if kind == "evaluate_duel":
            fields(subject, {"forecast_id", "seed", "purpose"})
            identifier(subject["forecast_id"])
            integer(subject["seed"], "evaluation seed", 0, 2**32 - 8)
            member(subject["purpose"], "evaluation purpose", ("engineering_validation", "evaluation", "rebuild_validation"))
        elif kind == "replay_review":
            fields(subject, set(), {"result_id", "from_task", "game_number", "artifact_id", "decision_id"})
            if sum(key in subject for key in ("result_id", "from_task", "artifact_id")) != 1:
                raise ContractError("replay review needs one result, evaluation dependency or indexed episode")
            if "result_id" in subject:
                identifier(subject["result_id"])
            if "from_task" in subject:
                dep = identifier(subject["from_task"])
                if dep not in task["after"] or known.get(dep) != "evaluate_duel":
                    raise ContractError("replay dependency must be an earlier evaluation task")
            if "artifact_id" in subject:
                identifier(subject["artifact_id"])
                if "game_number" in subject:
                    raise ContractError("an indexed episode already identifies one small game")
                if "decision_id" in subject:
                    identifier(subject["decision_id"])
            elif "decision_id" in subject:
                raise ContractError("focused decisions require an indexed episode")
            if "game_number" in subject:
                integer(subject["game_number"], "reviewed small game", 1, 3)
        elif kind == "construction_interpret":
            fields(subject, {"text"})
            if len(text(subject["text"], "construction request")) > 4096:
                raise ContractError("construction request exceeds its bound")
        elif kind == "construction_build":
            from .build_contracts import BuildTask, DeckParts
            from .construction_logic import LogicTag, ThemeScope

            fields(subject, {"request", "task"}, {"base", "scopes", "required_tags"})
            if len(text(subject["request"], "construction request")) > 4096:
                raise ContractError("construction request exceeds its bound")
            build_task = BuildTask.from_dict(subject["task"])
            tags = [LogicTag.from_dict(value) for value in array(subject.get("required_tags", []), "required logic tags")]
            from .published_construction import DEFAULT_RELEASE
            from .validation import read_json
            uses_published_tags = build_task.is_formal_construction and build_task.sha256 == read_json(DEFAULT_RELEASE)["task_sha256"]
            if (not tags and not uses_published_tags) or len(tags) > 8 or len(tags) != len(set(tags)):
                raise ContractError("construction requires one to eight distinct logic tags")
            if "base" in subject:
                DeckParts.from_dict(subject["base"])
            for scope in array(subject.get("scopes", []), "theme scopes"):
                ThemeScope.from_dict(scope)
        elif kind == "route_check":
            fields(subject, {"task_sha256", "deck_sha256", "input_sha256"})
            for value in subject.values():
                sha256(value)
        else:
            fields(subject, {"candidate_id", "forecast_id", "course_id"})
            for value in subject.values():
                identifier(value)
        known[task_id] = kind
    for key in ("constraints", "preferences", "questions", "answers"):
        strings(d.get(key, []), key)
    return d


def _executions(db, goal):
    return {row["task_id"]: row for row in db.execute(
        "SELECT * FROM work_executions WHERE goal_id=? AND revision=? ORDER BY seq",
        (goal["goal_id"], goal["revision"]))}


def _spent(rows, resource):
    return sum(row["units"] for row in rows.values() if row["resource"] == resource)


def _ready_tasks(db, available):
    rows = db.execute(
        "SELECT g.payload FROM work_goals g WHERE g.revision=(SELECT MAX(r.revision) FROM work_goals r WHERE r.goal_id=g.goal_id) "
        "ORDER BY json_extract(g.payload,'$.priority') DESC, "
        "COALESCE((SELECT MAX(e.seq) FROM work_executions e WHERE e.goal_id=g.goal_id),0), g.rowid")
    for row in rows:
        goal = json.loads(row[0])
        if goal.get("questions"):
            continue
        runs = _executions(db, goal)
        completed = {name for name, run in runs.items() if run["state"] == "completed"}
        for task in goal["tasks"]:
            resource = KINDS[task["kind"]]
            if (task["kind"] in available and task["task_id"] not in runs and set(task["after"]) <= completed
                    and _spent(runs, resource) < goal["budget"].get(resource, 0)):
                yield goal, task, runs


def _with_timing(receipt):
    if receipt["status"] == "running" or "dispatch" not in receipt:
        return receipt
    finished = time.time_ns()
    started = receipt["dispatch"]["started_ns"]
    if finished > started:
        receipt["timing"] = {"finished_ns": finished, "elapsed_seconds": (finished - started) / 1e9}
    return receipt


def _insert(db, goal, task, execution_id, *, status, units=1, job_id=None, result=None, binding=None, decision=None):
    resource = KINDS[task["kind"]]
    receipt = {"execution_id": execution_id, "goal_id": goal["goal_id"], "revision": goal["revision"],
               "task": task, "resource": resource, "units": units, "status": status, "job_id": job_id, "result": result}
    if binding is not None:
        receipt["binding"] = binding
    if decision is not None:
        receipt["dispatch"] = decision
        _with_timing(receipt)
    db.execute("INSERT INTO work_executions(execution_id,goal_id,revision,task_id,resource,units,job_id,state,payload) "
               "VALUES(?,?,?,?,?,?,?,?,?)", (execution_id, goal["goal_id"], goal["revision"], task["task_id"],
                                             resource, units, job_id, status, canonical_json(receipt)))
    return receipt


def _update(db, receipt, status, result):
    receipt = _with_timing(dict(receipt, status=status, result=result))
    db.execute("UPDATE work_executions SET state=?,payload=? WHERE execution_id=?",
               (status, canonical_json(receipt), receipt["execution_id"]))
    return receipt


def fixed_training_candidate(db, binding_factory):
    if not _exists(db):
        return None
    running = db.execute("SELECT payload FROM work_executions WHERE resource='training_matches' AND state='running'").fetchall()
    ready = list(_ready_tasks(db, {"fixed_deck_training"}))
    if not running and not ready:
        return None
    binding = binding_factory()
    if binding is None:
        return None
    subject = {key: binding[key] for key in ("candidate_id", "forecast_id", "course_id")}
    for row in running:
        receipt = json.loads(row[0])
        if receipt["binding"]["course_id"] != subject["course_id"]:
            continue
        if receipt["binding"] != binding:
            raise ContractError("reserved training needs its original course match and weights")
        return receipt, None, binding
    for goal, task, _ in ready:
        if task["subject"] == subject:
            return goal, task, binding
    return None


def reserve_fixed_training(db, candidate):
    goal, task, binding = candidate
    if task is None:
        return goal
    execution_id = "train-work-" + digest([goal["goal_id"], goal["revision"], task["task_id"]])[:40]
    return _insert(db, goal, task, execution_id, status="running", binding=binding)


class WorkGoals:
    def __init__(self, host):
        self.host = host

    def submit(self, params):
        goal = _goal_request(params)
        with self.host._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            _initialize(db)
            row = db.execute("SELECT payload, revision FROM work_goals WHERE goal_id=? ORDER BY revision DESC LIMIT 1",
                             (goal["goal_id"],)).fetchone()
            encoded = canonical_json(goal)
            old = db.execute("SELECT payload FROM work_goals WHERE goal_id=? AND revision=?",
                             (goal["goal_id"], goal["revision"])).fetchone()
            if old is not None:
                stored = json.loads(old["payload"])
                stored.pop("_submitted_ns", None)
                if encoded != canonical_json(stored):
                    raise ContractError("work goal revision is already bound")
            else:
                if goal["revision"] != (1 if row is None else row["revision"] + 1):
                    raise ContractError("work goal revisions must advance consecutively")
                if row and json.loads(row["payload"]).get("questions") and not (goal.get("questions") or goal.get("answers")):
                    raise ContractError("record answers or retain the open questions")
                db.execute("INSERT INTO work_goals VALUES(?,?,?)",
                           (goal["goal_id"], goal["revision"], canonical_json(dict(goal, _submitted_ns=time.time_ns()))))
        return self.read({key: goal[key] for key in ("goal_id", "revision")})

    def read(self, params):
        d = fields(params, {"goal_id"}, {"revision"})
        identifier(d["goal_id"])
        if "revision" in d:
            integer(d["revision"], "goal revision", 1)
        with self.host._db() as db, db:
            db.execute("BEGIN")
            if not _exists(db):
                raise ContractError("work goal not found")
            latest = db.execute("SELECT MAX(revision) FROM work_goals WHERE goal_id=?", (d["goal_id"],)).fetchone()[0]
            revision = d.get("revision", latest)
            row = db.execute("SELECT payload FROM work_goals WHERE goal_id=? AND revision=?",
                             (d["goal_id"], revision)).fetchone()
            if row is None:
                raise ContractError("work goal not found")
            goal = json.loads(row["payload"])
            goal.pop("_submitted_ns", None)
            runs = _executions(db, goal)
            states = {row["state"] for row in runs.values()}
            remaining = {resource: cap - _spent(runs, resource) for resource, cap in goal["budget"].items()}
            if revision != latest:
                status = "superseded"
            elif goal.get("questions"):
                status = "waiting_for_user"
            elif "running" in states:
                status = "running"
            elif "needs_inspection" in states:
                status = "needs_inspection"
            elif "trained_waiting_comparison" in states:
                status = "trained_waiting_comparison"
            elif "waiting_evidence" in states:
                status = "waiting_evidence"
            elif len(runs) == len(goal["tasks"]):
                status = "completed"
            elif all(remaining.get(KINDS[t["kind"]], 0) <= 0 for t in goal["tasks"] if t["task_id"] not in runs):
                status = "budget_exhausted"
            else:
                status = "queued"
            return {"goal": goal, "status": status, "remaining": remaining,
                    "executions": [json.loads(row["payload"]) for row in runs.values()]}

    def _choose(self, ready, selector=None):
        for _, group in groupby(ready, key=lambda entry: (entry[0]["goal_id"], entry[0]["revision"])):
            choices = list(group)
            goal, _, runs = choices[0]
            positions = {task["task_id"]: i for i, task in enumerate(goal["tasks"])}
            context = {"priority": goal["priority"], "completed": sum(r["state"] == "completed" for r in runs.values()),
                       "total": len(positions),
                       "remaining": {resource: cap - _spent(runs, resource) for resource, cap in goal["budget"].items()}}
            candidates = []
            for _, task, _ in choices:
                kind = task["kind"]
                candidates.append({"route": kind, "unit": KINDS[kind], "units": 1, "ordinal": positions[task["task_id"]],
                                   "focused": "decision_id" in task["subject"]})
            ranker = self.host.work_ranker
            scores = None
            selected, mode = 0, "fixed"
            if selector is not None:
                selected = integer(selector(context, tuple(candidates)), "work comparison selection", 0, len(choices) - 1)
                mode = "comparison"
            elif ranker is not None:
                scores = ranker.score(context, None, candidates)
                selected, mode = max(range(len(choices)), key=scores.__getitem__), "learned"
            _, task, _ = choices[selected]
            started = time.time_ns()
            ready_marks = [goal.get("_submitted_ns")]
            ready_marks.extend(json.loads(runs[dep]["payload"]).get("timing", {}).get("finished_ns") for dep in task["after"])
            ready_at = max(ready_marks) if all(mark is not None for mark in ready_marks) else None
            scope = {key: value for key, value in goal.items() if key not in {"goal_id", "revision", "_submitted_ns"}}
            cohort = {key: value for key, value in scope.items() if key in {"request", "success_condition", "constraints", "tasks"}}
            wait = (started - ready_at) / 1e9 if ready_at is not None and ready_at <= started else None
            return goal, task, runs, {
                "scope_sha256": digest(scope), "cohort_sha256": digest(cohort), "context": context,
                "candidates": candidates, "selected": candidates[selected], "scores": scores,
                "mode": mode, "model_sha256": self.host.work_ranker_sha256 if mode == "learned" else None,
                "started_ns": started, "wait_seconds": wait}
        return None

    def dispatch(self, params, *, selector=None):
        d = fields(params, {"execution_id"}, {"kinds"})
        execution_id = identifier(d["execution_id"])
        available = set(strings(d.get("kinds", list(RPC_KINDS)), "available work kind"))
        if not available or not available <= set(RPC_KINDS):
            raise ContractError("requested work kind requires its configured host executor")
        with self.host._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not _exists(db):
                return {"status": "idle"}
            old = db.execute("SELECT payload FROM work_executions WHERE execution_id=?", (execution_id,)).fetchone()
            if old is not None:
                return json.loads(old["payload"])
            if db.execute("SELECT 1 FROM jobs WHERE state IN ('pending','leased') LIMIT 1").fetchone():
                available.discard("evaluate_duel")
            def eligible():
                for goal, task, runs in _ready_tasks(db, available):
                    if task["kind"] == "evaluate_duel" and not self._evaluation_ready(db, task["subject"]):
                        continue
                    if task["kind"] == "replay_review" and "artifact_id" in task["subject"] and self.host.work_index is None:
                        continue
                    yield goal, task, runs

            selected = self._choose(eligible(), selector)
            if selected is not None:
                goal, task, runs, decision = selected
                return self._execute(db, goal, task, runs, execution_id, decision)
        return {"status": "idle"}

    def reserve_host(self, execution_id, kind, binding):
        if self.host.role != "coordinator" or kind not in HOST_KINDS:
            raise ContractError("host work requires the coordinator executor")
        identifier(execution_id)
        with self.host._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not _exists(db):
                return {"status": "idle"}, False
            old = db.execute("SELECT payload FROM work_executions WHERE execution_id=?", (execution_id,)).fetchone()
            if old:
                receipt = json.loads(old[0])
                if receipt["task"]["kind"] != kind or receipt.get("binding") != binding:
                    raise ContractError("execution ID already belongs to another work binding")
                return receipt, False
            if db.execute("SELECT 1 FROM work_executions WHERE resource=? AND state='running'",
                          (KINDS[kind],)).fetchone():
                return {"status": "busy"}, False
            ready = ((goal, task, runs) for goal, task, runs in _ready_tasks(db, {kind})
                     if kind != "route_check" or task["subject"] == binding["subject"])
            selected = self._choose(ready)
            if selected is not None:
                goal, task, _, decision = selected
                return _insert(db, goal, task, execution_id, status="running", binding=binding, decision=decision), True
        return {"status": "idle"}, False

    def finish_host(self, execution_id, status, result):
        if self.host.role != "coordinator" or status not in ("completed", "waiting_evidence", "needs_inspection"):
            raise ContractError("invalid host work completion")
        with self.host._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM work_executions WHERE execution_id=?", (execution_id,)).fetchone()
            receipt = json.loads(row[0]) if row else {}
            if not receipt or receipt["task"]["kind"] not in HOST_KINDS:
                raise ContractError("host work was not reserved")
            if receipt["status"] == "running":
                return _update(db, receipt, status, result)
            if (receipt["status"], receipt["result"]) != (status, result):
                raise ContractError("host work completion conflict")
            return receipt

    def finish_fixed_training(self, execution_id, binding, status, result):
        if self.host.role != "coordinator" or status not in ("trained_waiting_comparison", "waiting_evidence", "needs_inspection"):
            raise ContractError("fixed deck training completion requires the course host")
        with self.host._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM work_executions WHERE execution_id=?", (execution_id,)).fetchone()
            receipt = json.loads(row[0]) if row else {}
            if (not receipt or receipt["task"]["kind"] != "fixed_deck_training" or receipt["binding"] != binding):
                raise ContractError("training result differs from the reserved match, deck or weights")
            if receipt["status"] == "running":
                return _update(db, receipt, status, result)
            if (receipt["status"] == "completed" and status == "trained_waiting_comparison"
                    and dict(receipt["result"], comparison=None) == result):
                return receipt
            if (receipt["status"], receipt["result"]) != (status, result):
                raise ContractError("fixed deck training completion conflict")
            return receipt

    def pending_evaluation(self, candidate_id, forecast_ids):
        with self.host._db() as db, db:
            db.execute("BEGIN")
            if not _exists(db):
                return None
            row = db.execute("SELECT j.payload FROM jobs j JOIN work_executions w ON w.job_id=j.id "
                             "WHERE j.state='pending' AND w.state='running'").fetchone()
            job = json.loads(row[0]) if row else None
            if (job and job["candidate_id"] == candidate_id and job["forecast_id"] in forecast_ids
                    and job["purpose"] == "evaluation" and job["scope"]["unit"] == "BO1"):
                return job
        return None

    def compare_training(self, params):
        d = fields(params, {"execution_id", "pairs"})
        execution_id = identifier(d["execution_id"])
        pairs = array(d["pairs"], "held-out training comparisons")
        integer(len(pairs), "held-out training comparison count", 1, 200)
        with self.host._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = (db.execute("SELECT payload FROM work_executions WHERE execution_id=?", (execution_id,)).fetchone()
                   if _exists(db) else None)
            receipt = json.loads(row[0]) if row else {}
            if (not receipt or receipt["task"]["kind"] != "fixed_deck_training"
                    or receipt["status"] not in ("trained_waiting_comparison", "completed")):
                raise ContractError("an actual completed fixed-deck update is required")
            training = receipt["result"]
            results, seen = [], set()
            for value in pairs:
                pair = fields(value, {"before_result_id", "after_result_id"})
                before, after = (json.loads(self.host._row(db, "results", pair[key])["payload"])
                                 for key in ("before_result_id", "after_result_id"))
                jobs = [json.loads(self.host._row(db, "jobs", result["job_id"])["payload"])
                        for result in (before, after)]
                scopes = [{key: item for key, item in job["scope"].items() if key != "actor_policy_sha256"}
                          for job in jobs]
                scenario = before.get("scenario_sha256")
                if (scenario is None or after.get("scenario_sha256") != scenario or scenario in seen
                        or (before["forecast_id"], after["forecast_id"]) !=
                        (training["comparison_before_forecast_id"], training["comparison_after_forecast_id"])
                        or tuple(job["scope"]["actor_policy_sha256"] for job in jobs) !=
                        (training["actor_policy_before_sha256"], training["actor_policy_after_sha256"])
                        or scopes[0] != scopes[1]
                        or any(before[key] != after[key] for key in ("candidate_id", "unit"))
                        or any(jobs[0][key] != jobs[1][key] for key in ("seed", "opponent", "actor_seat", "task_sha256", "deck"))
                        or before["candidate_id"] != receipt["binding"]["candidate_id"]
                        or any(result["outcome"] not in ("win", "loss", "draw") or result["diagnosis"] != "none"
                               or result.get("core_terminal_received") is not True for result in (before, after))):
                    raise ContractError("training comparison requires distinct paired terminal results from the exact frozen policies and scenarios")
                seen.add(scenario)
                results.append(dict(pair, scenario_sha256=scenario, before=before["outcome"], after=after["outcome"]))
            results.sort(key=lambda row: row["scenario_sha256"])
            comparison = {"pairs": results, "wins_before": sum(row["before"] == "win" for row in results),
                          "wins_after": sum(row["after"] == "win" for row in results)}
            if training["comparison"] is None:
                return _update(db, receipt, "completed", dict(training, comparison=comparison))
            if training["comparison"] != comparison:
                raise ContractError("completed training comparison is immutable")
            return receipt

    def _evaluation_ready(self, db, subject):
        forecast = db.execute("SELECT candidate_id, n FROM forecasts WHERE id=?", (subject["forecast_id"],)).fetchone()
        if forecast is None or forecast["n"] >= self.host.policy.rebuild_horizon:
            return False
        candidate = forecast["candidate_id"]
        if self.host._own_pending_review(db, candidate):
            return False
        if self.host._required(db, candidate):
            return subject["purpose"] == "rebuild_validation" and self.host._rebuild_validation_eligible(db, candidate)
        return not self.host._has_alert(db, candidate, "reevaluate") or self.host._review_validation_eligible(db, candidate)

    def _execute(self, db, goal, task, runs, execution_id, decision):
        kind, subject = task["kind"], task["subject"]
        status, job_id, payload = "completed", None, None
        units = 1
        if kind == "evaluate_duel":
            prior = db.execute(
                "SELECT r.payload FROM jobs j JOIN results r ON r.job_id=j.id WHERE j.forecast_id=? "
                "AND json_extract(j.payload,'$.seed')=? ORDER BY r.rowid LIMIT 1",
                (subject["forecast_id"], subject["seed"])).fetchone()
            if prior:
                status, payload = _evaluation_receipt(json.loads(prior[0]))
                units = 0
            else:
                job_id = "work-" + digest([goal["goal_id"], goal["revision"], task["task_id"]])[:40]
                self.host._schedule_job(db, dict(subject, job_id=job_id))
                status = "running"
        elif kind == "replay_review" and "artifact_id" in subject:
            from .coordinator_review import review_game

            try:
                envelope = self.host.work_index.artifact(subject["artifact_id"])
                if envelope["family"] != "duel":
                    raise ContractError("replay review requires an indexed duel episode")
                report = review_game(envelope["payload"], decision_id=subject.get("decision_id"), release=self.host.release)
            except (ValueError, KeyError):
                status = "waiting_evidence"
                payload = dict(subject, reason="indexed_duel_evidence_unavailable")
            else:
                payload = dict(subject, episode_sha256=envelope["payload_sha256"], review=report)
        elif kind == "replay_review":
            result_id = subject.get("result_id")
            if "from_task" in subject:
                result_id = json.loads(runs[subject["from_task"]]["payload"])["result"]["result_id"]
            found = db.execute("SELECT payload FROM results WHERE id=?", (result_id,)).fetchone()
            result = json.loads(found[0]) if found else {}
            wanted = subject.get("game_number")
            numbers = [item["game_number"] for item in result.get("game_reviews", [])
                       if wanted is None or wanted == item["game_number"]]
            payload = {"result_id": result_id, "game_numbers": numbers}
            if not numbers:
                status = "waiting_evidence"
        else:
            from .construction_request_intent import catalog_card_aliases, interpret_construction_request

            assets = getattr(self.host.release, "assets", None)
            payload = interpret_construction_request(subject["text"],
                latest_environment=getattr(assets, "period_context", None),
                card_aliases=catalog_card_aliases(assets.rows) if assets is not None else None)
            if self.host.release is not None:
                payload["cognition"] = self.host.release.analyze_request(subject["text"], payload)
            if payload["unresolved"] or payload["unsupported_for_construction"]:
                status = "waiting_evidence"
        return _insert(db, goal, task, execution_id, status=status, units=units, job_id=job_id,
                       result=payload, decision=decision)

    def ranking_dataset(self, comparisons):
        rows = array(comparisons, "adjudicated work comparisons")
        integer(len(rows), "adjudicated work pair count", 1, 4096)
        pairs, used_ids = [], set()
        with self.host._db() as db, db:
            db.execute("BEGIN")
            if not _exists(db):
                raise ContractError("work execution receipts are unavailable")
            for entry in rows:
                fields(entry, {"comparison_id", "preferred_execution_id", "other_execution_id",
                               "budget_seconds", "evidence_sha256", "resolved_problems"})
                comparison_id = identifier(entry["comparison_id"])
                evidence_sha = sha256(entry["evidence_sha256"])
                budget = entry["budget_seconds"]
                if comparison_id in used_ids or type(budget) not in (int, float) or not math.isfinite(budget) or budget <= 0:
                    raise ContractError("work comparisons require a unique ID and positive time budget")
                resolved = fields(entry["resolved_problems"], {"preferred", "other"})
                receipts = []
                for arm in ("preferred", "other"):
                    execution_id = identifier(entry[arm + "_execution_id"])
                    row = db.execute("SELECT payload FROM work_executions WHERE execution_id=?", (execution_id,)).fetchone()
                    receipt = json.loads(row[0]) if row else {}
                    elapsed = receipt.get("timing", {}).get("elapsed_seconds")
                    wait = receipt.get("dispatch", {}).get("wait_seconds")
                    if (receipt.get("status") != "completed" or receipt.get("units", 0) < 1
                            or elapsed is None or wait is None or not 0 < elapsed <= budget):
                        raise ContractError("both proposals require executed work and observed timing under the same budget")
                    receipts.append(receipt)
                left, right = (r["dispatch"] for r in receipts)
                if (any(left[key] != right[key] for key in ("scope_sha256", "context", "candidates"))
                        or left["selected"] == right["selected"]):
                    raise ContractError("work comparisons require distinct proposals under the same frozen goal")
                evidence = {"comparison_id": comparison_id, "budget_seconds": budget,
                            "evidence_sha256": evidence_sha, "cohort_sha256": left["cohort_sha256"], "observations": {}}
                for arm, receipt in zip(("preferred", "other"), receipts, strict=True):
                    evidence[arm + "_result_id"] = receipt["execution_id"]
                    evidence[arm + "_seconds"] = receipt["timing"]["elapsed_seconds"]
                    evidence["observations"][arm] = {"resolved_problems": integer(resolved[arm], "resolved problems", 0, 10000),
                                                     "wait_seconds": receipt["dispatch"]["wait_seconds"]}
                pairs.append({"context": left["context"], "scope_features": None,
                              "preferred": left["selected"], "other": right["selected"], "evidence": evidence})
                used_ids.add(comparison_id)
        return {"schema_version": 2, "source": self.host.source, "pairs": pairs}


def _evaluation_receipt(result):
    status = "completed" if result["outcome"] in ("win", "loss", "draw") and result["diagnosis"] == "none" else "needs_inspection"
    return status, {key: result[key] for key in ("result_id", "scope_sha256", "outcome", "diagnosis")}


def finish_evaluation(db, result):
    if not _exists(db):
        return
    row = db.execute("SELECT payload FROM work_executions WHERE job_id=?", (result["job_id"],)).fetchone()
    if row is not None:
        receipt = json.loads(row["payload"])
        status, payload = _evaluation_receipt(result)
        _update(db, receipt, status, payload)
