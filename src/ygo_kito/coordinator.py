"""Role-scoped rule control and append-only forecast/result history.

Forecasts precede jobs; repeated observations use a frozen engineering policy.
No method clears warnings, erases results, or bypasses required reconstruction.
"""

from contextlib import closing
import json
import math
from pathlib import Path
import random
import sqlite3

from .agent_registry import identifier
from .build_contracts import BuildTask, DeckParts, digest
from .build_pipeline import verify_goal
from .coord_contracts import (CYCLE_ROUTES, CYCLE_UNITS, FeedbackPolicy, OUTCOMES, ROUTES, SOURCES,
                              evaluation_scope, probability, rule_route, sha256)
from .coordinator_work import WorkGoals, finish_evaluation
from .proof_visibility import without_private_selection_key
from .validation import ContractError, array, canonical_json, fields, integer, member, strings, text

APPLICATION_ID = 0x59474F43
READ = {"status", "history", "candidate.read", "forecast.read", "job.read", "result.read",
        "route.context", "usage.roles", "goal.read"}
PERMISSIONS = {"monitor": READ,
               "build_goal": READ | {"handoff.submit", "forecast.register"},
               "build_optimizer": READ | {"handoff.submit", "forecast.register"},
               "coordinator": READ | {"handoff.submit", "forecast.register", "job.schedule", "route", "rebuild.resolve",
                                      "usage.role.register", "goal.submit", "work.dispatch", "work.training.compare", "ranking.dataset"},
               "duel_worker": {"job.read", "job.claim", "results.append"}}


def versioned_proof(value):
    """Timing is measured in private run receipts, not candidate identity."""
    def without_timing(item):
        if isinstance(item, dict):
            return {k: without_timing(v) for k, v in item.items() if k != "elapsed_seconds"}
        if isinstance(item, list):
            return [without_timing(v) for v in item]
        return item
    return without_private_selection_key(without_timing(value))


class Coordinator:
    def __init__(self, path, policy, *, role="monitor", source="real_engine", assets=None, create=False,
                 candidate_verifier=None, work_index=None, work_ranker=None, release=None):
        member(role, "coordinator role", tuple(PERMISSIONS))
        member(source, "coordinator evidence source", SOURCES)
        if not isinstance(policy, FeedbackPolicy):
            raise ContractError("typed feedback policy required")
        if not policy.definitions_ready:raise ContractError('forecast policy definitions missing: '+','.join(policy.missing_definitions))
        requested = Path(path).absolute()
        if requested.is_symlink():
            raise ContractError("coordinator database symlinks unsupported")
        self.path, self.policy = requested.resolve(), policy
        self.role, self.source, self.assets = role, source, assets
        self.candidate_verifier = candidate_verifier  # Trusted host callback, never an RPC field.
        self.release = release
        self.work_index = work_index
        self.work_ranker, self.work_ranker_sha256 = work_ranker, None
        if work_ranker is not None:
            from .coordinator_task_ranker import CoordinatorTaskRanker, WORK_FEATURE_VERSION

            if (role != "coordinator" or not isinstance(work_ranker, CoordinatorTaskRanker)
                    or work_ranker.feature_version != WORK_FEATURE_VERSION or work_ranker.source != source):
                raise ContractError("work ranker must match the coordinator host role, scope and evidence source")
            self.work_ranker_sha256 = work_ranker.state()["model_sha256"]
        if not self.path.exists():
            if not create or role == "monitor":
                raise ContractError("coordinator ledger unavailable; no synthetic state created")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                    raise ContractError("refusing to initialize an existing foreign database")
                db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,payload TEXT NOT NULL)")
                db.execute("CREATE TABLE candidates(id TEXT PRIMARY KEY,root TEXT NOT NULL,parent TEXT,goal_key TEXT NOT NULL,deck_sha TEXT NOT NULL,env_sha TEXT NOT NULL,payload TEXT NOT NULL,UNIQUE(goal_key,deck_sha,env_sha))")
                db.execute("CREATE TABLE forecasts(id TEXT PRIMARY KEY,candidate_id TEXT NOT NULL REFERENCES candidates(id),scope_key TEXT UNIQUE NOT NULL,ordinal INTEGER UNIQUE NOT NULL,payload TEXT NOT NULL,n INTEGER NOT NULL DEFAULT 0,wins INTEGER NOT NULL DEFAULT 0,score_sum REAL NOT NULL DEFAULT 0,counts TEXT NOT NULL DEFAULT '{}')")
                db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY,forecast_id TEXT NOT NULL REFERENCES forecasts(id),payload TEXT NOT NULL,state TEXT NOT NULL,worker TEXT)")
                db.execute("CREATE TABLE results(id TEXT PRIMARY KEY,job_id TEXT UNIQUE NOT NULL REFERENCES jobs(id),forecast_id TEXT NOT NULL REFERENCES forecasts(id),payload TEXT NOT NULL)")
                db.execute("CREATE TABLE checks(forecast_id TEXT NOT NULL,n INTEGER NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(forecast_id,n))")
                db.execute("CREATE TABLE alerts(forecast_id TEXT NOT NULL,kind TEXT NOT NULL,n INTEGER NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(forecast_id,kind))")
                db.execute("CREATE TABLE decisions(seq INTEGER PRIMARY KEY,payload TEXT NOT NULL)")
                db.execute("INSERT INTO meta VALUES('binding',?)", (canonical_json({"schema_version": 1, "source": source, "policy": policy.to_dict()}),))
                db.execute(f"PRAGMA application_id={APPLICATION_ID}")
                db.execute("PRAGMA user_version=1")
        with self._db() as db:
            meta = json.loads(db.execute("SELECT payload FROM meta WHERE key='binding'").fetchone()[0])
            if meta != {"schema_version": 1, "source": source, "policy": policy.to_dict()}:
                raise ContractError("ledger source/policy immutable; inspect old strata rather than resetting")

    def _db(self):
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID or db.execute("PRAGMA user_version").fetchone()[0] != 1:
            db.close()
            raise ContractError("foreign/incompatible coordinator database")
        return closing(db)

    @staticmethod
    def _row(db, table, record_id):
        identifier(record_id)
        row = db.execute(f"SELECT * FROM {table} WHERE id=?", (record_id,)).fetchone()
        if row is None:
            raise ContractError("coordinator record not found")
        return row

    @staticmethod
    def _event(db, payload):
        return db.execute("INSERT INTO decisions(payload) VALUES(?)", (canonical_json(payload),)).lastrowid

    def _has_alert(self, db, candidate_id, kind):
        return bool(self._unresolved_forecasts(db, candidate_id, kind))

    def _unresolved_forecasts(self, db, candidate_id, kind):
        root = self._row(db, "candidates", candidate_id)["root"]
        resolved = (" AND NOT EXISTS(SELECT 1 FROM resolutions r WHERE r.forecast_id=a.forecast_id AND r.kind=a.kind)"
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='resolutions'").fetchone() else "")
        return [r[0] for r in db.execute("SELECT a.forecast_id FROM alerts a JOIN forecasts f ON f.id=a.forecast_id "
            "JOIN candidates c ON c.id=f.candidate_id WHERE c.root=? AND a.kind=?" + resolved + " ORDER BY a.forecast_id", (root, kind))]

    def _required(self, db, candidate_id):
        return self._has_alert(db, candidate_id, "mandatory_rebuild")

    def _own_pending_review(self, db, candidate_id):
        pending = set(self._unresolved_forecasts(db, candidate_id, "reevaluate"))
        return any(r[0] in pending for r in db.execute("SELECT id FROM forecasts WHERE candidate_id=?", (candidate_id,)))

    def _review_validation_eligible(self, db, candidate_id):
        payload = json.loads(self._row(db,"candidates",candidate_id)["payload"])
        reviews = self._unresolved_forecasts(db,candidate_id,"reevaluate")
        return bool(reviews) and payload.get("review_after_forecasts") == reviews and not self._own_pending_review(db,candidate_id)

    def _mandatory_forecasts(self, db, candidate_id):
        return self._unresolved_forecasts(db, candidate_id, "mandatory_rebuild")

    def _rebuild_validation_eligible(self, db, candidate_id):
        candidate = self._row(db, "candidates", candidate_id)
        payload = json.loads(candidate["payload"])
        if payload["parent_candidate_id"] is None:
            return False
        parent = self._row(db, "candidates", payload["parent_candidate_id"])
        if candidate["deck_sha"] == parent["deck_sha"]:
            return False  # Changing environment, driver or parent is not reconstruction.
        mandatory = self._mandatory_forecasts(db, candidate_id)
        failed_decks = {row[0] for row in db.execute(
            "SELECT c.deck_sha FROM alerts a JOIN forecasts f ON f.id=a.forecast_id "
            "JOIN candidates c ON c.id=f.candidate_id WHERE c.root=? AND a.kind='mandatory_rebuild'",
            (candidate["root"],))}
        # This host-owned anchor is fixed at first acceptance. Existing/legacy
        # candidates and handoff retries cannot become a new response to a
        # later mandatory alert. Historical warnings and counts stay intact.
        return (bool(mandatory) and payload.get("rebuild_after_forecasts") == mandatory
                and candidate["deck_sha"] not in failed_decks)

    def _published_manifest(self):
        if self.release is not None:
            return self.release.manifest
        from .published_construction import DEFAULT_RELEASE
        return json.loads(DEFAULT_RELEASE.read_text(encoding="utf-8"))

    def _candidate(self, params):
        d = fields(params, {"candidate_id", "parent_candidate_id", "task", "deck", "build_models"}, {"duel_execution_id"})
        identifier(d["candidate_id"])
        if d["parent_candidate_id"] is not None:
            identifier(d["parent_candidate_id"])
        fields(d["build_models"], {"build_goal", "build_optimizer"})
        for value in d["build_models"].values():
            sha256(value)
        task, deck = BuildTask.from_dict(d["task"]), DeckParts.from_dict(d["deck"])
        readiness = None
        if self.source == "real_engine":
            manifest = self._published_manifest()
            if (self.release is not None or task.sha256 == manifest["task_sha256"]
                    or d["build_models"] == manifest["build_models"] or "duel_execution_id" in d):
                if (d["build_models"] != manifest["build_models"] or task.sha256 != manifest["task_sha256"]
                        or "duel_execution_id" not in d):
                    raise ContractError("published task and models require a matching duel execution")
                execution_id = identifier(d["duel_execution_id"])
                with self._db() as db:
                    table = db.execute("SELECT 1 FROM sqlite_master WHERE name='work_executions'").fetchone()
                    row = db.execute("SELECT payload FROM work_executions WHERE execution_id=?",
                                     (execution_id,)).fetchone() if table else None
                receipt = json.loads(row[0]) if row else {}
                review = (receipt.get("result") or {}).get("duel_readiness") or {}
                if (receipt.get("status") != "completed" or receipt.get("task", {}).get("kind") != "route_check"
                        or review.get("status") != "ready" or review.get("task_sha256") != task.sha256
                        or review.get("deck_sha256") != digest(deck.to_dict())
                        or review.get("environment_sha256") != digest(task.environment)
                        or review.get("build_models") != d["build_models"] or not review.get("segments")
                        or review.get("release_id") != manifest["release_id"]
                        or review.get("handoff_sha256") != receipt["task"]["subject"]["input_sha256"]):
                    raise ContractError("matching completed duel readiness required for this candidate")
                readiness = {key: review[key] for key in ("candidate_version", "handoff_sha256", "release_id", "inference_sha256")}
        if readiness is None:
            deck = DeckParts(*(tuple(sorted(getattr(deck, zone))) for zone in ("main", "extra", "side")))
        goal_key = digest({"goal": task.goal, "requirements": task.requirements, "sizes": task.sizes})
        deck_hash, env_hash = digest(deck.to_dict()), digest(task.environment)
        submission = dict(d, deck=deck.to_dict())

        if readiness is not None:
            submission["duel_readiness"] = readiness

        def existing_receipt(row):
            saved = json.loads(row["payload"])
            # A retry identifies the submitted candidate, not a fresh private
            # verification trajectory. Keep the first accepted proof immutable.
            if (any(key not in saved for key in submission)
                    or canonical_json({key: saved[key] for key in submission}) != canonical_json(submission)
                    or saved.get("source") != self.source or saved.get("task_sha256") != task.sha256
                    or saved.get("deck_sha256") != deck_hash or saved.get("goal_key") != goal_key
                    or row["deck_sha"] != deck_hash or row["env_sha"] != env_hash or row["goal_key"] != goal_key):
                raise ContractError("candidate identity conflict; preserve lineage")
            if self.source == "real_engine":
                if self.assets is None:
                    raise ContractError("real handoff requires explicit locked assets")
                integrity = getattr(self.assets, "assert_integrity", None)
                if integrity is not None:
                    integrity()
                self.assets.check_task(task)
                self.assets.validate(task, deck)
            return saved

        with self._db() as db:
            old = db.execute("SELECT payload,deck_sha,env_sha,goal_key FROM candidates WHERE id=?", (d["candidate_id"],)).fetchone()
            if old:
                return existing_receipt(old)
        # Source is host configuration, never a request override.
        if self.source == "real_engine":
            if self.assets is None:
                raise ContractError("real handoff requires explicit locked assets")
            validation = (self.candidate_verifier(task, deck, self.assets) if self.candidate_verifier is not None
                          else verify_goal(task, deck, self.assets))
            from .build_semantics import accepted_status
            if validation["status"] != accepted_status(task):
                raise ContractError("handoff goal route not verified; not accepted as valid")
            validation = versioned_proof(validation)
        else:
            validation = {"status": "synthetic_contract_only", "card_list_legal": None, "core_executed": False}
        payload = dict(submission, source=self.source, task_sha256=task.sha256, goal_key=goal_key, deck_sha256=deck_hash,
                       validation=validation, candidate_quality_validated=False)
        with self._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT payload,deck_sha,env_sha,goal_key FROM candidates WHERE id=?", (d["candidate_id"],)).fetchone()
            if old:
                return existing_receipt(old)
            if d["parent_candidate_id"] is not None:
                parent = self._row(db, "candidates", d["parent_candidate_id"])
                if parent["goal_key"] != goal_key:
                    raise ContractError("reconstruction must preserve original hard goal")
                root = parent["root"]
            else:
                if db.execute("SELECT 1 FROM candidates WHERE goal_key=?", (goal_key,)).fetchone():
                    raise ContractError("new candidate version must retain its parent lineage")
                root = d["candidate_id"]
            if db.execute("SELECT 1 FROM candidates WHERE goal_key=? AND deck_sha=? AND env_sha=?", (goal_key, deck_hash, env_hash)).fetchone():
                raise ContractError("same deck cannot be renamed to reset feedback")
            payload["rebuild_after_forecasts"] = (self._mandatory_forecasts(db, d["parent_candidate_id"])
                                                    if d["parent_candidate_id"] is not None else [])
            payload["review_after_forecasts"] = (self._unresolved_forecasts(db, d["parent_candidate_id"], "reevaluate")
                                                  if d["parent_candidate_id"] is not None else [])
            db.execute("INSERT INTO candidates VALUES(?,?,?,?,?,?,?)", (d["candidate_id"], root, d["parent_candidate_id"], goal_key, deck_hash, env_hash, canonical_json(payload)))
            self._event(db, {"event": "handoff_accepted", "candidate_id": d["candidate_id"], "root": root, "source": self.source})
        return payload

    def _resolve_rebuild(self, params):
        d = fields(params, {"candidate_id", "validation_forecast_id"})
        with self._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            candidate = self._row(db, "candidates", d["candidate_id"])
            payload = json.loads(candidate["payload"])
            validation = self._row(db, "forecasts", d["validation_forecast_id"])
            if validation["candidate_id"] != d["candidate_id"] or validation["n"] < self.policy.minimum_matches:
                raise ContractError("reconstruction requires its own scoped validation window")
            mandatory = self._mandatory_forecasts(db, d["candidate_id"])
            reviews = self._unresolved_forecasts(db, d["candidate_id"], "reevaluate")
            if not mandatory and not reviews:
                return {"closed":[], "history_preserved":True}
            latest = db.execute("SELECT payload FROM checks WHERE forecast_id=? ORDER BY n DESC LIMIT 1", (validation["id"],)).fetchone()
            if latest is not None and json.loads(latest[0])["low"]:
                raise ContractError("underperforming reconstruction cannot close alerts")
            if self._own_pending_review(db,d["candidate_id"]):
                raise ContractError("new candidate has its own unresolved warning; reconstruct again")
            if mandatory and not self._rebuild_validation_eligible(db, d["candidate_id"]):
                raise ContractError("calling construction is not a newly verified reconstruction")
            if not mandatory and reviews:
                parent_id = payload["parent_candidate_id"]
                if (not parent_id or candidate["deck_sha"] == self._row(db, "candidates", parent_id)["deck_sha"] or
                        payload.get("review_after_forecasts") != reviews):
                    raise ContractError("reevaluation needs the changed candidate accepted after its alerts")
            db.execute("CREATE TABLE IF NOT EXISTS resolutions(forecast_id TEXT NOT NULL,kind TEXT NOT NULL,candidate_id TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(forecast_id,kind))")
            closed = []
            for kind, forecasts in (("mandatory_rebuild", mandatory), ("reevaluate", reviews)):
                for forecast_id in forecasts:
                    receipt = dict(d, forecast_id=forecast_id, kind=kind, validation_matches=validation["n"])
                    db.execute("INSERT INTO resolutions VALUES(?,?,?,?)", (forecast_id, kind, d["candidate_id"], canonical_json(receipt)))
                    closed.append(receipt)
            self._event(db, {"event": "reconstruction_validated", **d, "closed": closed})
            return {"closed": closed, "history_preserved": True}

    def record_construction_review(self, candidate_id, receipt):
        """Trusted host-only completion, deliberately absent from the RPC methods.

        A warning requests reassessment; it does not force a different deck.
        Mandatory reconstruction still requires its changed child/validation.
        """
        if self.role!='coordinator':raise ContractError('construction review is a host operation')
        fields(receipt,{'kind','cycle_id','task_sha256','deployed_deck_sha256','trace_sha256',
                        'roles','task_verified','construction_passed','basic_cb_inference_performed','reviewed_forecasts'})
        if (receipt['kind']!='completed_construction_review_v3' or receipt['task_verified'] is not True or
                receipt['basic_cb_inference_performed'] is not True or
                receipt.get('construction_passed') is not True or len(receipt['roles'])<2 or receipt['roles'][0]!='build_goal' or any(r!='build_optimizer' for r in receipt['roles'][1:])):
            raise ContractError('a passed construction and completed basic-CB review is required')
        for key in ('task_sha256','deployed_deck_sha256','trace_sha256'):sha256(receipt[key])
        identifier(receipt['cycle_id'])
        with self._db() as db,db:
            db.execute('BEGIN IMMEDIATE')
            candidate=self._row(db,'candidates',candidate_id);payload=json.loads(candidate['payload'])
            if payload['task_sha256']!=receipt['task_sha256'] or candidate['deck_sha']!=receipt['deployed_deck_sha256']:
                raise ContractError('review is not for the deployed task/deck')
            if self._required(db,candidate_id):raise ContractError('review cannot waive mandatory reconstruction')
            pending=self._unresolved_forecasts(db,candidate_id,'reevaluate')
            if receipt['reviewed_forecasts']!=pending:raise ContractError('review scope differs from the pending alerts')
            if not pending:return {'closed':[],'history_preserved':True}
            db.execute('CREATE TABLE IF NOT EXISTS resolutions(forecast_id TEXT NOT NULL,kind TEXT NOT NULL,candidate_id TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(forecast_id,kind))')
            for forecast_id in pending:
                db.execute('INSERT INTO resolutions VALUES(?,?,?,?)',(forecast_id,'reevaluate',candidate_id,canonical_json(receipt)))
            self._event(db,{'event':'construction_reassessed','candidate_id':candidate_id,'receipt':receipt})
            return {'closed':pending,'history_preserved':True}

    def _forecast(self, params):
        d = fields(params, {"forecast_id", "candidate_id", "probability", "origin_role", "model_sha256", "calibration", "scope"})
        identifier(d["forecast_id"])
        probability(d["probability"], "predicted rate")
        member(d["origin_role"], "prediction origin", ("build_goal", "build_optimizer", "coordinator"))
        if self.role != "coordinator" and self.role != d["origin_role"]:
            raise ContractError("builder cannot impersonate another prediction role")
        sha256(d["model_sha256"])
        if d["calibration"] != "pending":
            raise ContractError("prediction calibration not established by this prototype")
        with self._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            candidate = json.loads(self._row(db, "candidates", d["candidate_id"])["payload"])
            scope = evaluation_scope(d["scope"], candidate, self.policy)
            if d["origin_role"] != "coordinator" and d["model_sha256"] != candidate["build_models"][d["origin_role"]]:
                raise ContractError("prediction builder model differs from handoff")
            payload = dict(d, probability=float(d["probability"]), scope=scope, source=self.source, policy=self.policy.to_dict())
            encoded = canonical_json(payload)
            old = db.execute("SELECT payload FROM forecasts WHERE id=?", (d["forecast_id"],)).fetchone()
            if old:
                if old[0] != encoded:
                    raise ContractError("forecast immutable; cannot lower prediction/reset warning")
                return json.loads(old[0])
            scope_key = digest({"goal_key": candidate["goal_key"], "deck_sha256": candidate["deck_sha256"], "scope": scope, "source": self.source})
            if db.execute("SELECT 1 FROM forecasts WHERE scope_key=?", (scope_key,)).fetchone():
                raise ContractError("scope already has a prediction; new ID cannot reset its history")
            ordinal = db.execute("SELECT COUNT(*)+1 FROM forecasts").fetchone()[0]
            db.execute("INSERT INTO forecasts(id,candidate_id,scope_key,ordinal,payload) VALUES(?,?,?,?,?)", (d["forecast_id"], d["candidate_id"], scope_key, ordinal, encoded))
            self._event(db, {"event": "prediction_registered_before_games", "forecast_id": d["forecast_id"], "ordinal": ordinal, "scope_sha256": scope_key, "source": self.source})
        return payload

    def _schedule(self, params):
        with self._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._schedule_job(db, params)

    def _schedule_job(self, db, params):
        d = fields(params, {"job_id", "forecast_id", "seed", "purpose"}, {"cycle_decision_seq"})
        identifier(d["job_id"])
        integer(d["seed"], "controller seed", 0, 2**32 - 8)
        member(d["purpose"], "job purpose", ("engineering_validation", "evaluation", "rebuild_validation"))
        f = self._row(db, "forecasts", d["forecast_id"])
        candidate = json.loads(self._row(db, "candidates", f["candidate_id"])["payload"])
        if self.source == "real_engine":
            manifest = self._published_manifest()
            if (candidate["task_sha256"] == manifest["task_sha256"] or candidate["build_models"] == manifest["build_models"]):
                if not candidate.get("duel_readiness"):
                    raise ContractError("published candidate requires a current duel readiness receipt")
        required = self._required(db, f["candidate_id"])
        if required and d["purpose"] != "rebuild_validation":
            raise ContractError("mandatory reconstruction blocks further ordinary duel jobs")
        if required and not self._rebuild_validation_eligible(db, f["candidate_id"]):
            raise ContractError("mandatory reconstruction requires a changed child accepted after the current mandatory alerts")
        scope = json.loads(f["payload"])["scope"]
        rng = random.Random(d["seed"])
        opponent = rng.choices(scope["opponents"], [o["weight"] for o in scope["opponents"]])[0]
        seat = rng.choices((0, 1), scope["initiative_weights"])[0]
        payload = dict(d, candidate_id=f["candidate_id"], source=self.source, scope_sha256=f["scope_key"], scope=scope,
                       deck=candidate["deck"], task_sha256=candidate["task_sha256"], opponent=opponent, actor_seat=seat)
        if "duel_readiness" in candidate:
            payload.update(duel_execution_id=candidate["duel_execution_id"], duel_readiness=candidate["duel_readiness"])
        encoded = canonical_json(payload)
        old = db.execute("SELECT payload,state FROM jobs WHERE id=?", (d["job_id"],)).fetchone()
        if old:
            previous = json.loads(old["payload"])
            if old["payload"] == encoded:
                return previous
            if (old["state"] != "pending" or "cycle_decision_seq" not in d or
                    dict(previous, cycle_decision_seq=d["cycle_decision_seq"]) != payload):
                raise ContractError("job ID conflict")
        if "cycle_decision_seq" in d:
            seq = d["cycle_decision_seq"]
            plan = self._cycle_decision(db, seq)
            if (plan["action"] != "evaluate_duel" or plan["forecast_id"] != d["forecast_id"]
                    or d["purpose"] == "engineering_validation"):
                raise ContractError("evaluation job differs from its cycle decision")
            if (db.execute("SELECT 1 FROM sqlite_master WHERE name='cycle_receipts'").fetchone()
                    and db.execute("SELECT 1 FROM cycle_receipts WHERE decision_seq=?", (seq,)).fetchone()):
                raise ContractError("cycle already has an execution receipt")
            used = db.execute(
                "SELECT COUNT(*) FROM jobs WHERE forecast_id=? AND json_extract(payload,'$.cycle_decision_seq')=?",
                (d["forecast_id"], seq)).fetchone()[0]
            if used >= plan["budget_units"]:
                raise ContractError("cycle evaluation allocation exhausted")
            if old:
                db.execute("UPDATE jobs SET payload=? WHERE id=?", (encoded, d["job_id"]))
                self._event(db, {"event": "unclaimed_duel_job_rebound", "job_id": d["job_id"], "source": self.source,
                                 "previous_cycle_decision_seq": previous.get("cycle_decision_seq"),
                                 "cycle_decision_seq": seq})
                return payload
        if db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('pending','leased')").fetchone()[0] >= 1:
            raise ContractError("one outstanding job budget reached; collect or inspect it before scheduling")
        db.execute("INSERT INTO jobs VALUES(?,?,?,'pending',NULL)", (d["job_id"], d["forecast_id"], encoded))
        self._event(db, {"event": "duel_job_allocated", "job_id": d["job_id"], "forecast_id": d["forecast_id"], "source": self.source})
        return payload

    def _claim(self, params):
        d = fields(params, {"job_id", "worker_id"})
        identifier(d["worker_id"])
        with self._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = self._row(db, "jobs", d["job_id"])
            if job["state"] != "pending":
                raise ContractError("job already leased/completed; inspect before retrying")
            db.execute("UPDATE jobs SET state='leased',worker=? WHERE id=?", (d["worker_id"], d["job_id"]))
            return dict(json.loads(job["payload"]), worker_id=d["worker_id"], state="leased")

    def _results(self, params):
        fields(params, {"results"})
        rows = array(params["results"], "results")
        integer(len(rows), "result batch size", 1, 1000)
        affected = set()
        optional = {"game_reviews", "scenario_sha256"}
        if self.policy.terminal_matches_only:
            optional |= {"core_terminal_received", "termination_kind", "sample_completed",
                         "model_update_started", "model_update_completed"}
        with self._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            for result in rows:
                d = fields(result, {"result_id", "job_id", "worker_id", "forecast_id", "candidate_id", "scope_sha256",
                                    "source", "unit", "outcome", "audit_sha256", "diagnosis"}, optional)
                identifier(d["result_id"])
                member(d["outcome"], "duel outcome", OUTCOMES + (('compute_truncated',) if self.policy.terminal_matches_only else ()))
                member(d["diagnosis"], "duel diagnosis", ("none", "unknown", "operation_error", "system_error", "construction_unstable"))
                sha256(d["audit_sha256"])
                if "scenario_sha256" in d:
                    sha256(d["scenario_sha256"])
                if self.policy.terminal_matches_only:
                    if type(d.get('core_terminal_received')) is not bool:
                        raise ContractError('new policy results require an explicit native terminal boundary')
                    if d['outcome'] in ('win','loss','draw') and d['diagnosis']=='none' and d['core_terminal_received'] is not True:
                        raise ContractError('a completed match outcome requires a native terminal event')
                    if d['outcome']=='compute_truncated' and (d['core_terminal_received'] is not False or
                            d.get('termination_kind')!='compute_budget' or
                            any(d.get(flag) is not False for flag in ('sample_completed','model_update_started','model_update_completed'))):
                        raise ContractError('compute truncation requires an explicit nonterminal no-update boundary')
                encoded = canonical_json(d)
                old = db.execute("SELECT payload FROM results WHERE id=? OR job_id=?", (d["result_id"], d["job_id"])).fetchone()
                if old:
                    if old[0] != encoded:
                        raise ContractError("result ID/job conflict; cannot rewrite evidence")
                    affected.add(d["forecast_id"])
                    continue
                job = self._row(db, "jobs", d["job_id"])
                info = json.loads(job["payload"])
                if (job["state"] != "leased" or job["worker"] != d["worker_id"] or d["source"] != self.source or
                        any(d[k] != info[k] for k in ("forecast_id", "candidate_id", "scope_sha256")) or d["unit"] != info["scope"]["unit"]):
                    raise ContractError("result differs from leased source/version/seat/unit scope")
                if "game_reviews" in d:
                    numbers = set()
                    for item in array(d["game_reviews"], "attached small-game reviews"):
                        parts = fields(item, {"game_number", "review"})
                        number = integer(parts["game_number"], "reviewed small game", 1, 1 if d["unit"] == "BO1" else 3)
                        review = fields(parts["review"], {"kind", "trajectory_sha256", "policy_sha256", "actor_seat",
                            "outcome", "task_sha256", "decision_count", "original_reachability", "recommendation",
                            "decisions_for_review"}, {"declared_outcome", "opponent_negations", "cognition"})
                        if "cognition" in review:
                            cognition = fields(review["cognition"], {"release_id", "observer", "visible_opponent_cards", "analysis"})
                            if (cognition["observer"] != review["actor_seat"] or review["actor_seat"] != info["actor_seat"]
                                    or cognition["release_id"] != info.get("duel_readiness", {}).get("release_id")
                                    or review["policy_sha256"] != info["scope"]["actor_policy_sha256"]):
                                raise ContractError("cognition review differs from the dispatched seat, policy or release")
                        if (number in numbers or review["kind"] != "seat-game-review-v1"
                                or review["task_sha256"] != info["task_sha256"]):
                            raise ContractError("game review differs from the leased task or repeats a small game")
                        sha256(review["trajectory_sha256"])
                        sha256(review["policy_sha256"])
                        numbers.add(number)
                f = self._row(db, "forecasts", d["forecast_id"])
                counted=(not self.policy.terminal_matches_only or
                    (d['core_terminal_received'] is True and d['outcome'] in ('win','loss','draw') and d['diagnosis']=='none'))
                n, wins = f["n"] + int(counted), f["wins"] + int(counted and d["outcome"] == "win")
                score = (1. if d["outcome"] == "win" else self.policy.draw_score if d["outcome"] == "draw" else 0.) if counted else 0.
                total = f["score_sum"] + score
                counts = json.loads(f["counts"])
                counts[d["outcome"]] = counts.get(d["outcome"], 0) + 1
                db.execute("INSERT INTO results VALUES(?,?,?,?)", (d["result_id"], d["job_id"], d["forecast_id"], encoded))
                db.execute("UPDATE jobs SET state='completed' WHERE id=?", (d["job_id"],))
                db.execute("UPDATE forecasts SET n=?,wins=?,score_sum=?,counts=? WHERE id=?", (n, wins, total, canonical_json(counts), d["forecast_id"]))
                finish_evaluation(db, d)
                check = self.policy.assess(n, total, json.loads(f["payload"])["probability"], f["ordinal"]) if counted else None
                if check is not None:
                    db.execute("INSERT INTO checks VALUES(?,?,?)", (d["forecast_id"], n, canonical_json(check)))
                    for kind in self.policy.alert_kinds(check):
                        db.execute("INSERT OR IGNORE INTO alerts VALUES(?,?,?,?)", (d["forecast_id"], kind, n, canonical_json(dict(check, source=self.source))))
                affected.add(d["forecast_id"])
        return {fid: self.forecast_status(fid) for fid in sorted(affected)}

    def forecast_status(self, forecast_id):
        with self._db() as db:
            return self._forecast_status(db, forecast_id)

    def _forecast_status(self, db, forecast_id):
        f = self._row(db, "forecasts", forecast_id)
        alerts = [dict(row, payload=json.loads(row["payload"])) for row in db.execute("SELECT kind,n,payload FROM alerts WHERE forecast_id=? ORDER BY n,kind", (forecast_id,))]
        checks = [json.loads(r[0]) for r in db.execute("SELECT payload FROM checks WHERE forecast_id=? ORDER BY n", (forecast_id,))]
        return {"forecast": json.loads(f["payload"]), "scope_sha256": f["scope_key"], "forecast_ordinal": f["ordinal"],
                "matches": f["n"], "wins": f["wins"], "observed_win_rate": f["wins"] / f["n"] if f["n"] else None,
                "score_mean": f["score_sum"] / f["n"] if f["n"] else None, "outcome_counts": json.loads(f["counts"]),
                "alerts": alerts, "checks": checks, "mandatory_rebuild": self._required(db, f["candidate_id"]),
                "rebuild_validation_eligible": self._rebuild_validation_eligible(db, f["candidate_id"]),
                "pending_review": self._has_alert(db,f["candidate_id"],"reevaluate"),
                "pending_review_forecasts": self._unresolved_forecasts(db,f["candidate_id"],"reevaluate"),
                "own_pending_review": self._own_pending_review(db,f["candidate_id"]),
                "source": self.source, "calibration": "pending"}

    def _route_state(self, db, d):
        integer(d["remaining_tasks"], "remaining tasks", 0, 10000)
        candidate = json.loads(self._row(db, "candidates", d["candidate_id"])["payload"])
        status = self._forecast_status(db, d["forecast_id"]) if d["forecast_id"] is not None else None
        if status and status["forecast"]["candidate_id"] != d["candidate_id"]:
            raise ContractError("route forecast belongs to another candidate")
        context = {"goal_valid": candidate["validation"]["status"] in ("verified_success", "constraints_satisfied", "constraints_and_route_verified", "synthetic_contract_only"),
                   "card_list_valid": True, "has_forecast": status is not None,
                   "warning": self._has_alert(db, d["candidate_id"], "reevaluate"),
                   "rebuild_required": self._required(db, d["candidate_id"]),
                   "operation_error": bool(status and status["outcome_counts"].get("invalid_action")),
                   "system_error": bool(status and any(status["outcome_counts"].get(k) for k in ("timeout", "crash"))),
                   "remaining_tasks": d["remaining_tasks"], "completed_matches": status["matches"] if status else 0,
                   "score_mean": status["score_mean"] if status else None,
                   "forecast": status["forecast"]["probability"] if status else None}
        return context, candidate, status

    def _route_context(self, params):
        d = fields(params, {"candidate_id", "forecast_id", "remaining_tasks"})
        with self._db() as db, db:
            db.execute("BEGIN")
            context, _, _ = self._route_state(db, d)
            return {"context": context}

    def _usage_role_register(self, params):
        d = fields(params, {"review_id", "candidate_id", "card_id", "disposition", "function", "evidence_sha256"})
        identifier(d["review_id"])
        integer(d["card_id"], "reviewed card", 1, 2**32 - 1)
        member(d["disposition"], "card-use disposition", ("rare_counter", "policy_review", "optimizer_review"))
        if len(text(d["function"], "deployed card function")) > 320:
            raise ContractError("deployed card function exceeds its bound")
        sha256(d["evidence_sha256"])
        with self._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            candidate = json.loads(self._row(db, "candidates", d["candidate_id"])["payload"])
            if not any(d["card_id"] in zone for zone in candidate["deck"].values()):
                raise ContractError("reviewed card is absent from the versioned construction")
            payload = dict(d, task_sha256=candidate["task_sha256"], deck_sha256=candidate["deck_sha256"])
            encoded = canonical_json(payload)
            db.execute("CREATE TABLE IF NOT EXISTS usage_roles("
                       "seq INTEGER PRIMARY KEY, review_id TEXT UNIQUE NOT NULL, "
                       "candidate_id TEXT NOT NULL REFERENCES candidates(id), card_id INTEGER NOT NULL, payload TEXT NOT NULL)")
            old = db.execute("SELECT payload FROM usage_roles WHERE review_id=?", (d["review_id"],)).fetchone()
            if old is not None:
                if old[0] != encoded:
                    raise ContractError("usage review identity already bound")
            else:
                db.execute("INSERT INTO usage_roles(review_id,candidate_id,card_id,payload) VALUES(?,?,?,?)",
                           (d["review_id"], d["candidate_id"], d["card_id"], encoded))
        return payload

    def _usage_roles(self, params):
        d = fields(params, {"candidate_id"})
        with self._db() as db:
            self._row(db, "candidates", d["candidate_id"])
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='usage_roles'").fetchone() is None:
                return []
            rows = db.execute("SELECT payload FROM usage_roles WHERE candidate_id=? AND seq IN "
                              "(SELECT MAX(seq) FROM usage_roles WHERE candidate_id=? GROUP BY card_id) ORDER BY card_id",
                              (d["candidate_id"], d["candidate_id"]))
            return [json.loads(row[0]) for row in rows]

    def plan_cycle(self, params, selector, *, fixed_training=None):
        """Select with the trusted in-process model under the ledger's current guards."""
        if self.role != "coordinator":
            raise ContractError("only the coordinator host can select a cycle")
        return self._route(params, selector=selector, fixed_training=fixed_training)

    def _route(self, params, *, selector=None, fixed_training=None):
        d = fields(params, {"candidate_id", "forecast_id", "remaining_tasks", "advisory"}, {"allowed_routes", "max_units"})
        with self._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            event = self._route_decision(db, d, selector, fixed_training=fixed_training)
            seq = self._event(db, event)
            return dict(event, cycle_decision_seq=seq) if selector is not None else event

    def _route_decision(self, db, d, selector, *, fixed_training=None):
        from .coordinator_work import fixed_training_candidate, reserve_fixed_training

        context, candidate, status = self._route_state(db, d)
        required, warning = context["rebuild_required"], context["warning"]
        rebuild_eligible = bool(required and self._rebuild_validation_eligible(db, d["candidate_id"]))
        action, reason = rule_route(context)
        mode, units = "rule_authoritative", min(1, d["remaining_tasks"])
        advisory, cycle, training_candidate = d["advisory"], None, None
        learned = selector is not None or (isinstance(advisory, dict) and advisory.get("mode") == "learned_control")
        if learned:
            cap = integer(d.get("max_units", d["remaining_tasks"]), "host allocation cap", 0, d["remaining_tasks"])
            allowed = strings(d.get("allowed_routes", list(CYCLE_ROUTES)), "cycle route")
            if not allowed or any(r not in CYCLE_ROUTES for r in allowed):
                raise ContractError("invalid complete-cycle action mask")
            selectable = (cap and context["goal_valid"] and not required and not warning and
                          not context["operation_error"] and not context["system_error"] and status is not None)
            evaluation_left = self.policy.rebuild_horizon - context["completed_matches"]
            limits = {route: min(cap, max(0, evaluation_left)) if route == "evaluate_duel" else cap
                      for route in allowed if route != "stop" and selectable}
            limits = {route: limit for route, limit in limits.items() if limit > 0}
            if fixed_training is not None and "train_duel" in limits:
                training_candidate = fixed_training_candidate(db, fixed_training)
                if training_candidate is not None:
                    binding = training_candidate[2]
                    for key, expected in (("candidate_id", d["candidate_id"]), ("forecast_id", d["forecast_id"]),
                                          ("task_sha256", candidate["task_sha256"]), ("deck_sha256", candidate["deck_sha256"])):
                        if binding[key] != expected:
                            raise ContractError("fixed training differs from the current course scope")
                    allowed, cap, limits = ["train_duel"], 1, {"train_duel": 1}
        if selector is not None:
            advisory, cycle = selector(context, allowed, cap, limits)
        if advisory is not None:
            fields(advisory, {"route", "model_sha256", "calibration"}, {"mode", "budget_units", "features_sha256"})
            member(advisory["route"], "model advisory route", ROUTES)
            sha256(advisory["model_sha256"])
            if advisory["calibration"] != "pending":
                raise ContractError("advisory model calibration is pending")
            if learned:
                integer(advisory.get("budget_units"), "learned task allocation", 0, 10000)
                sha256(advisory.get("features_sha256"))
                # All mandatory conditions remain host decisions. A verified new
                # child may only validate, never resume ordinary training yet.
                healthy = context["goal_valid"] and not context["system_error"] and not context["operation_error"]
                room_to_evaluate = status is not None and evaluation_left > 0
                if not cap:
                    action, reason = "stop", "host_allocation_exhausted; required rebuild stays queued"
                elif (required and rebuild_eligible and healthy and room_to_evaluate and
                      not self._own_pending_review(db, d["candidate_id"])):
                    action, reason = "evaluate_duel", "new_reconstruction_requires_scoped_validation"
                elif (warning and not required and healthy and room_to_evaluate and
                      self._review_validation_eligible(db, d["candidate_id"])):
                    action, reason = "evaluate_duel", "new_reevaluation_candidate_requires_scoped_validation"
                elif selectable:
                    if advisory["route"] not in allowed:
                        raise ContractError("learned action outside host eligibility mask")
                    if advisory["mode"] == "learned_task_ranking":
                        if not 1 <= advisory["budget_units"] <= limits.get(advisory["route"], 0):
                            raise ContractError("ranked task outside the available budget")
                        action, reason, mode = advisory["route"], "ranked_cycle_candidate", "learned_task_ranking"
                    else:
                        action, reason, mode = advisory["route"], "learned_complete_cycle_choice", "learned_control"
                    if action == "evaluate_duel" and not room_to_evaluate:
                        action, reason, mode = "stop", "monitor_window_exhausted; choose a new complete-cycle action", "rule_authoritative"
                if cycle is not None and action == "evaluate_duel" and "evaluate_duel" not in allowed:
                    action, reason = "stop", "validation_not_admitted"
                units = 0 if action == "stop" or not cap else max(1, min(cap, advisory["budget_units"]))
                if cycle is not None and action == "evaluate_duel":
                    units = min(units, evaluation_left)
        event = {"event": "route_decision", "candidate_id": d["candidate_id"], "forecast_id": d["forecast_id"],
                 "source": self.source, "mode": mode, "budget_units": 0 if action == "stop" else units, "context": context,
                 "action": action, "reason": reason, "advisory": advisory, "rebuild_required": required,
                 "rebuild_validation_eligible": rebuild_eligible}
        if training_candidate is not None and action == "train_duel":
            assigned = reserve_fixed_training(db, training_candidate)
            event["fixed_training_work"] = {key: assigned[key] for key in ("execution_id", "goal_id", "revision", "binding")}
        if cycle is not None:
            event["cycle"] = dict(cycle, task_sha256=candidate["task_sha256"], deck_sha256=candidate["deck_sha256"],
                                  scope_sha256=status["scope_sha256"] if status else None,
                                  selected={"route": action, "units": event["budget_units"],
                                            "unit": CYCLE_UNITS.get(action)})
        return event

    @staticmethod
    def _cycle_decision(db, seq):
        integer(seq, "cycle decision sequence", 1)
        row = db.execute("SELECT payload FROM decisions WHERE seq=?", (seq,)).fetchone()
        decision = json.loads(row["payload"]) if row else {}
        if "cycle" not in decision:
            raise ContractError("cycle decision not found")
        return decision

    def finish_cycle(self, decision_seq, *, executed_units, elapsed_seconds, paused, reason=None, wait_seconds=None):
        if self.role != "coordinator":
            raise ContractError("only the coordinator host can record a cycle receipt")
        if (type(elapsed_seconds) not in (int, float) or not math.isfinite(elapsed_seconds)
                or elapsed_seconds < 0 or type(paused) is not bool):
            raise ContractError("invalid measured cycle receipt")
        if reason is not None:
            text(reason, "cycle pause reason")
        if wait_seconds is not None and (type(wait_seconds) not in (int, float) or not math.isfinite(wait_seconds) or wait_seconds < 0):
            raise ContractError("invalid measured cycle wait")
        with self._db() as db, db:
            db.execute("BEGIN IMMEDIATE")
            decision = self._cycle_decision(db, decision_seq)
            integer(executed_units, "executed cycle units", 0, decision["budget_units"])
            result_ids = None
            if decision["action"] == "evaluate_duel":
                jobs = db.execute(
                    "SELECT j.state, r.id AS result_id FROM jobs j LEFT JOIN results r ON r.job_id=j.id "
                    "WHERE j.forecast_id=? AND json_extract(j.payload,'$.cycle_decision_seq')=? ORDER BY r.id",
                    (decision["forecast_id"], decision_seq)).fetchall()
                if len(jobs) != executed_units or any(job["state"] != "completed" or job["result_id"] is None for job in jobs):
                    raise ContractError("cycle receipt differs from the collected evaluation results")
                result_ids = [job["result_id"] for job in jobs]
            payload = {"event": "cycle_receipt", "decision_seq": decision_seq, "source": self.source,
                       "executed_units": executed_units, "elapsed_seconds": float(elapsed_seconds),
                       "paused": paused, "reason": reason, "evaluation_result_ids": result_ids}
            if wait_seconds is not None:
                payload["wait_seconds"] = float(wait_seconds)
            encoded = canonical_json(payload)
            db.execute("CREATE TABLE IF NOT EXISTS cycle_receipts("
                       "decision_seq INTEGER PRIMARY KEY REFERENCES decisions(seq), payload TEXT NOT NULL)")
            existing = db.execute("SELECT payload FROM cycle_receipts WHERE decision_seq=?", (decision_seq,)).fetchone()
            if existing is None:
                db.execute("INSERT INTO cycle_receipts VALUES(?,?)", (decision_seq, encoded))
                self._event(db, payload)
            else:
                saved = json.loads(existing["payload"])
                comparable = saved if wait_seconds is not None else {key: value for key, value in saved.items() if key != "wait_seconds"}
                if comparable != payload:
                    raise ContractError("cycle receipt conflict")
                return saved
        return payload

    def _ranking_dataset(self, params):
        d = fields(params, {"comparisons"}, {"scope"})
        if member(d.get("scope", "course"), "ranking scope", ("course", "work")) == "work":
            return WorkGoals(self).ranking_dataset(d["comparisons"])
        rows = array(d["comparisons"], "adjudicated cycle comparisons")
        integer(len(rows), "adjudicated cycle pair count", 1, 4096)
        pairs, comparisons = [], set()
        with self._db() as db, db:
            db.execute("BEGIN")
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='cycle_receipts'").fetchone():
                raise ContractError("cycle execution receipts are unavailable")
            for value in rows:
                pair = fields(value, {"comparison_id", "preferred_seq", "other_seq", "budget_seconds", "evidence_sha256"},
                              {"resolved_problems"})
                ident = identifier(pair["comparison_id"])
                sha256(pair["evidence_sha256"])
                budget = pair["budget_seconds"]
                if type(budget) not in (int, float) or not math.isfinite(budget) or budget <= 0 or ident in comparisons:
                    raise ContractError("comparisons require a unique ID and a finite positive budget")
                left, right = (self._cycle_decision(db, pair[key]) for key in ("preferred_seq", "other_seq"))
                binding_keys = ("task_sha256", "deck_sha256", "scope_sha256", "feature_version", "scope_features",
                                "allowed_routes", "max_units", "limits")
                if left["context"] != right["context"] or any(left["cycle"][key] != right["cycle"][key] for key in binding_keys):
                    raise ContractError("comparable work must share the frozen goal and decision inputs")
                preferred, other = (row["cycle"]["selected"] for row in (left, right))
                if (preferred["unit"], preferred["units"]) == (other["unit"], other["units"]):
                    raise ContractError("comparison requires distinct work proposals")
                for decision in (left, right):
                    eligible = [{key: entry[key] for key in ("route", "units", "unit")}
                                for entry in decision["cycle"]["candidates"]]
                    if preferred not in eligible or other not in eligible:
                        raise ContractError("both work proposals must be eligible in each frozen decision")
                receipts = []
                for key, decision in zip(("preferred_seq", "other_seq"), (left, right), strict=True):
                    found = db.execute("SELECT payload FROM cycle_receipts WHERE decision_seq=?", (pair[key],)).fetchone()
                    receipt = json.loads(found[0]) if found else {}
                    if (decision["budget_units"] < 1 or receipt.get("paused", True)
                            or receipt.get("executed_units") != decision["budget_units"]
                            or not 0 < receipt["elapsed_seconds"] <= budget):
                        raise ContractError("both proposals require completed execution receipts under the shared budget")
                    receipts.append(receipt)
                evidence = {"comparison_id": ident, "preferred_result_id": "cycle-" + str(pair["preferred_seq"]),
                            "other_result_id": "cycle-" + str(pair["other_seq"]), "budget_seconds": budget,
                            "preferred_seconds": receipts[0]["elapsed_seconds"], "other_seconds": receipts[1]["elapsed_seconds"],
                            "evidence_sha256": pair["evidence_sha256"],
                            "cohort_sha256": self._row(db, "candidates", left["candidate_id"])["goal_key"]}
                if "resolved_problems" in pair:
                    resolved = fields(pair["resolved_problems"], {"preferred", "other"})
                    if any("wait_seconds" not in receipt for receipt in receipts):
                        raise ContractError("holdout evaluation needs a measured wait for both proposals")
                    evidence["observations"] = {
                        arm: {"resolved_problems": integer(resolved[arm], "number of resolved problems", 0, 10000),
                              "wait_seconds": receipt["wait_seconds"]}
                        for arm, receipt in zip(("preferred", "other"), receipts, strict=True)}
                pairs.append({"context": left["context"], "scope_features": left["cycle"]["scope_features"],
                              "preferred": preferred, "other": other, "evidence": evidence})
                comparisons.add(ident)
        return {"schema_version": 1, "source": self.source, "pairs": pairs}

    def history(self):
        with self._db() as db:
            return [dict(seq=r[0], **json.loads(r[1])) for r in db.execute("SELECT seq,payload FROM decisions ORDER BY seq")]

    def state_digest(self):
        with self._db() as db:
            rows = {table: [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY 1,2")]
                    for table in ("meta", "candidates", "forecasts", "jobs", "results", "checks", "alerts", "decisions")}
            for table in ("resolutions", "cycle_receipts", "usage_roles", "work_goals", "work_executions"):
                if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                    rows[table] = [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY 1,2")]
        return digest(rows)

    def dispatch(self, request):
        ident = None
        try:
            d = fields(request, {"schema_version", "id", "method", "params"})
            integer(d["schema_version"], "coordinator API schema", 1, 1)
            ident = identifier(d["id"])
            text(d["method"], "coordinator method")
            if d["method"] not in PERMISSIONS[self.role]:
                return {"schema_version": 1, "id": ident, "ok": False, "error": {"code": "PERMISSION_DENIED", "message": "method unavailable to fixed host role"}}
            method, params = d["method"], d["params"]
            if method in ("handoff.submit", "forecast.register", "job.schedule", "job.claim", "results.append", "route", "rebuild.resolve"):
                result = {"handoff.submit": self._candidate, "forecast.register": self._forecast, "job.schedule": self._schedule,
                          "job.claim": self._claim, "results.append": self._results, "route": self._route,
                          "rebuild.resolve": self._resolve_rebuild}[method](params)
            elif method == "forecast.read":
                fields(params, {"forecast_id"})
                result = self.forecast_status(params["forecast_id"])
            elif method == "route.context":
                result = self._route_context(params)
            elif method == "usage.role.register":
                result = self._usage_role_register(params)
            elif method == "usage.roles":
                result = self._usage_roles(params)
            elif method == "ranking.dataset":
                result = self._ranking_dataset(params)
            elif method in ("goal.submit", "goal.read", "work.dispatch", "work.training.compare"):
                work = WorkGoals(self)
                result = {"goal.submit": work.submit, "goal.read": work.read, "work.dispatch": work.dispatch,
                          "work.training.compare": work.compare_training}[method](params)
            elif method == "result.read":
                fields(params, {"result_id"})
                with self._db() as db:
                    result = json.loads(self._row(db, "results", params["result_id"])["payload"])
            elif method in ("candidate.read", "job.read"):
                key, table = ("candidate_id", "candidates") if method == "candidate.read" else ("job_id", "jobs")
                fields(params, {key}, {"with_result"} if table == "jobs" else set())
                with_result = params.get("with_result", False)
                if type(with_result) is not bool:
                    raise ContractError("with_result must be boolean")
                with self._db() as db, db:
                    if with_result:
                        db.execute("BEGIN")
                    row = self._row(db, table, params[key])
                    result = dict(json.loads(row["payload"]), **({"state": row["state"]} if table == "jobs" else {}))
                    if with_result:
                        completed = db.execute("SELECT payload FROM results WHERE job_id=?", (row["id"],)).fetchone()
                        result["result"] = json.loads(completed["payload"]) if completed else None
            elif method == "history":
                fields(params, set())
                result = self.history()
            else:
                fields(params, set())
                with self._db() as db:
                    result = {"source": self.source, "policy": self.policy.to_dict(), "role": self.role,
                              "counts": {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("candidates", "forecasts", "jobs", "results", "alerts")},
                              "mode": "rule_authoritative", "statistics_calibrated": False}
            return {"schema_version": 1, "id": ident, "ok": True, "result": json.loads(canonical_json(result))}
        except ContractError as error:
            return {"schema_version": 1, "id": ident, "ok": False, "error": {"code": "INVALID_INPUT", "message": str(error)}}
        except (sqlite3.Error, OSError):
            return {"schema_version": 1, "id": ident, "ok": False, "error": {"code": "STORAGE_ERROR", "message": "coordinator storage unavailable"}}
