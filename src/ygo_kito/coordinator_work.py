"""Versioned work goals backed by the coordinator's existing SQLite ledger."""

import json

from .agent_registry import identifier
from .build_contracts import digest
from .validation import ContractError, array, canonical_json, fields, integer, member, strings, text

KINDS = {"replay_review": "replay_reviews", "construction_interpret": "request_interpretations",
         "evaluate_duel": "evaluation_attempts"}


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
        else:
            fields(subject, {"text"})
            if len(text(subject["text"], "construction request")) > 4096:
                raise ContractError("construction request exceeds its bound")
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
                if encoded != old["payload"]:
                    raise ContractError("work goal revision is already bound")
            else:
                if goal["revision"] != (1 if row is None else row["revision"] + 1):
                    raise ContractError("work goal revisions must advance consecutively")
                if row and json.loads(row["payload"]).get("questions") and not (goal.get("questions") or goal.get("answers")):
                    raise ContractError("record answers or retain the open questions")
                db.execute("INSERT INTO work_goals VALUES(?,?,?)", (goal["goal_id"], goal["revision"], encoded))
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

    def dispatch(self, params):
        d = fields(params, {"execution_id"}, {"kinds"})
        execution_id = identifier(d["execution_id"])
        available = set(strings(d.get("kinds", list(KINDS)), "available work kind"))
        if not available or not available <= KINDS.keys():
            raise ContractError("unsupported work kinds")
        with self.host._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not _exists(db):
                return {"status": "idle"}
            old = db.execute("SELECT payload FROM work_executions WHERE execution_id=?", (execution_id,)).fetchone()
            if old is not None:
                return json.loads(old["payload"])
            if db.execute("SELECT 1 FROM jobs WHERE state IN ('pending','leased') LIMIT 1").fetchone():
                available.discard("evaluate_duel")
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
                    if (task["task_id"] in runs or task["kind"] not in available or not set(task["after"]) <= completed
                            or _spent(runs, resource) >= goal["budget"].get(resource, 0)):
                        continue
                    if task["kind"] == "evaluate_duel" and not self._evaluation_ready(db, task["subject"]):
                        continue
                    if task["kind"] == "replay_review" and "artifact_id" in task["subject"] and self.host.work_index is None:
                        continue
                    return self._execute(db, goal, task, runs, execution_id, resource)
        return {"status": "idle"}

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

    def _execute(self, db, goal, task, runs, execution_id, resource):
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
                report = review_game(envelope["payload"], decision_id=subject.get("decision_id"))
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
            from .construction_request_intent import interpret_construction_request

            payload = interpret_construction_request(subject["text"])
            if payload["unresolved"]:
                status = "waiting_evidence"
        receipt = {"execution_id": execution_id, "goal_id": goal["goal_id"], "revision": goal["revision"],
                   "task": task, "resource": resource, "units": units, "status": status, "job_id": job_id, "result": payload}
        db.execute("INSERT INTO work_executions(execution_id,goal_id,revision,task_id,resource,units,job_id,state,payload) "
                   "VALUES(?,?,?,?,?,?,?,?,?)", (execution_id, goal["goal_id"], goal["revision"], task["task_id"],
                                                 resource, units, job_id, status, canonical_json(receipt)))
        return receipt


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
        receipt.update(status=status, result=payload)
        db.execute("UPDATE work_executions SET state=?,payload=? WHERE job_id=?",
                   (status, canonical_json(receipt), result["job_id"]))
